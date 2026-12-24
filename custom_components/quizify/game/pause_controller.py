"""PauseController — pausing wherever a clock runs for the players (#1558).

Before #1558 only a live question could be paused. A doorbell during the final
round's betting window, the Hot Seat or the Lightning Round let the game run on
without whoever went to the door. Now every phase in ``PAUSABLE_PHASES`` can be.

The clocks live in three places, so this is the one place that knows all three:

* the per-player question timers and the betting window — ``PhaseController``
  freezes and shifts those itself;
* the Hot Seat's auction and answer window — ``HotSeatRound.shift_clock``;
* the current Lightning question — ``LightningRound.shift_clock``.

``QuizifyGameState.pause``, ``resume`` and ``paused_from`` stay as thin
delegates, so callers are unchanged; the instance is ``game.pause_rules``.
The loops that drive the detours are stopped and restarted by the socket layer
(``game_commands.admin_action_pause`` / ``admin_action_resume``).
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

from .phase_controller import PAUSABLE_PHASES, GamePhase
from .phase_transition import announce_phase

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import QuizifyGameState

_HOT_SEAT_PHASES = (GamePhase.HOT_SEAT_AUCTION, GamePhase.HOT_SEAT)


class PauseController:
    """Pause and resume the game, whichever clock is running."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game."""
        self._game = game

    def can_pause(self) -> bool:
        """Whether a clock is running for the players right now.

        The Lightning Round's intro splash is part of the LIGHTNING phase but
        has no clock yet, so it is refused; so is a detour phase whose round
        object is gone.
        """
        g = self._game
        if g.phase == GamePhase.LIGHTNING:
            return g.lightning is not None and not g.lightning_splash_pending
        if g.phase in _HOT_SEAT_PHASES:
            return g.hot_seat is not None
        return g.phase in PAUSABLE_PHASES

    def running_clock(self) -> float | None:
        """Seconds left on the clock the players are racing right now."""
        g = self._game
        if g.phase == GamePhase.QUESTION_ACTIVE:
            return g.question_time_remaining_for_snapshot()
        if g.phase == GamePhase.WAGER_ACTIVE:
            return g.wager_window_remaining()
        if g.phase in _HOT_SEAT_PHASES and g.hot_seat is not None:
            return g.hot_seat.time_remaining()
        if g.phase == GamePhase.LIGHTNING and g.lightning is not None:
            return g.lightning.time_remaining()
        return None

    def pause(self, reason: str) -> bool:
        """Pause the game. Returns True if pause happened, False if no-op."""
        g = self._game
        if not self.can_pause():
            return False
        clock = self.running_clock()
        if not g._phase_controller.pause(reason, clock=clock):
            return False
        announce_phase(g)
        return True

    def resume(self) -> bool:
        """Resume a paused game. Returns True if resume happened."""
        g = self._game
        pc = g._phase_controller
        paused_at = pc.paused_at
        paused_from = pc.paused_from
        if not pc.resume():
            return False
        if paused_at is not None:
            delta = time.monotonic() - paused_at
            if paused_from in (None, GamePhase.QUESTION_ACTIVE):
                # The round clock just moved forward by the pause length; the
                # teams' standing answer stamps must follow so the speed bonus
                # reads real elapsed time (#1336).
                for team in g._team_registry.all_teams():
                    team.shift_response_times(delta)
            elif paused_from in _HOT_SEAT_PHASES and g.hot_seat is not None:
                g.hot_seat.shift_clock(delta)
            elif paused_from == GamePhase.LIGHTNING and g.lightning is not None:
                g.lightning.shift_clock(delta)
        announce_phase(g)
        return True

    def paused_from(self) -> GamePhase | None:
        """The phase a paused game resumes into, None when not paused."""
        g = self._game
        if g.phase != GamePhase.PAUSED:
            return None
        return g._phase_controller.paused_from

    def join_phase(self) -> GamePhase:
        """The phase a joiner is judged by: where a paused game stopped.

        A game paused in the betting window or a detour is not a question in
        flight, so a guest joining during that pause is not ``joined_late``.
        """
        g = self._game
        return self.paused_from() or g.phase

    def where(self) -> dict[str, Any] | None:
        """Where the paused game stands, for the pause screen.

        ``phase`` is the phase it resumes into, ``clock`` the whole seconds
        left on the clock that stopped (None when none was counting).
        ``round``/``total_rounds`` let the screen say "Question 7 of 10";
        ``lightning_index`` (0-based) and ``lightning_total`` the same inside
        the Lightning Round.
        """
        g = self._game
        paused_from = self.paused_from()
        if paused_from is None:
            return None
        clock = g._phase_controller.paused_clock
        where: dict[str, Any] = {
            "phase": paused_from.value,
            "clock": None if clock is None else math.ceil(max(0.0, clock)),
            "round": g.round,
            "total_rounds": g.total_rounds,
        }
        if paused_from == GamePhase.LIGHTNING and g.lightning is not None:
            where["lightning_index"] = g.lightning.index
            where["lightning_total"] = g.lightning.num_questions
        return where
