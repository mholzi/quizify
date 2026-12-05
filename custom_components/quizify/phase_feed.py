"""One place that turns game state callbacks into phase transitions (#1347).

Lights, narration, lobby music and the HA event emitter all react to the game
changing phase. Each used to register its own state callback and keep its own
``_last_phase`` to work out ``prev -> new``. :class:`PhaseFeed` does that once
per game and hands every subscriber the same ``(prev, new)``.

A subscriber that cannot act on a transition (switched off, nothing
configured) calls :meth:`PhaseSubscription.resync`: its next delivery is then
``(None, phase)`` even if the phase has not moved, which is what a consumer
with a freshly reset ``_last_phase`` used to see.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from .game.state import GamePhase

if TYPE_CHECKING:
    from .game.state import QuizifyGameState

_LOGGER = logging.getLogger(__name__)

PhaseListener = Callable[["GamePhase | None", GamePhase], None]


class PhaseSubscription:
    """One subscriber's handle: ``resync()`` and ``close()``."""

    def __init__(self, feed: PhaseFeed, listener: PhaseListener) -> None:
        self._feed = feed
        self.listener = listener
        self.stale = False

    def resync(self) -> None:
        """Deliver ``(None, phase)`` on the next state change."""
        self.stale = True

    def close(self) -> None:
        self._feed._remove(self)


class PhaseFeed:
    """Fan the phase transitions of one game out to its subscribers."""

    def __init__(self, game: QuizifyGameState) -> None:
        self._game = game
        self._prev: GamePhase | None = None
        self._subs: list[PhaseSubscription] = []

    def subscribe(self, listener: PhaseListener) -> PhaseSubscription:
        """Add a listener (idempotent per listener); the first one hooks the game."""
        for sub in self._subs:
            if sub.listener == listener:
                return sub
        sub = PhaseSubscription(self, listener)
        if not self._subs:
            self._game.register_state_callback(self.notify)
        self._subs.append(sub)
        return sub

    def _remove(self, sub: PhaseSubscription) -> None:
        if sub in self._subs:
            self._subs.remove(sub)
            if not self._subs:
                self._game.unregister_state_callback(self.notify)
                self._prev = None

    def notify(self, ensure: PhaseListener | None = None) -> None:
        """A state callback fired: deliver the transition, if there is one.

        ``ensure`` subscribes that listener first, for a consumer asked to
        re-read the phase before it was attached (the standalone paths and the
        reload that re-evaluates a fresh instance).
        """
        if ensure is not None:
            self.subscribe(ensure)
        phase = self._game.phase
        prev = self._prev
        changed = phase != prev
        self._prev = phase
        for sub in list(self._subs):
            if sub.stale:
                sub.stale = False
                self._deliver(sub, None, phase)
            elif changed:
                self._deliver(sub, prev, phase)

    @staticmethod
    def _deliver(
        sub: PhaseSubscription, prev: GamePhase | None, phase: GamePhase
    ) -> None:
        # One broken consumer must not starve the others of the transition.
        try:
            sub.listener(prev, phase)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Phase listener raised")
