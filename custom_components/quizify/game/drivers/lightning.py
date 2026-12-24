"""The Lightning Round's control loop (#42/#201/#285), lifted out of the
transport handler by #788.

Five questions, a fixed window each, no reveal in between; the window is cut
short the moment every connected player has answered. All of that is a *rule*,
which is why it lives here now and not next to the socket sends. The scoring
and the question queue stay in :mod:`custom_components.quizify.game.lightning`;
this only decides when things happen and asks the broadcaster to fan them out.

It reports exactly ONE house beat, and deliberately not the normal round's
(#708): ``announce_question`` reads a question aloud, and five of those inside
seventy-five seconds would talk over the mode they are meant to accompany, so
there is no per-question milestone here. The mode announces itself once as it
opens — its own phrase, its own bus event — and the phase-driven light recipe
holds the room for the rest of it.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import TYPE_CHECKING, Any

from ...runtime import spawn_background_task
from ..state import GamePhase
from .protocols import LightningBroadcaster, MilestoneSink, fire_milestone

if TYPE_CHECKING:
    from ...runtime import Runtime
    from ..lightning import LightningRound
    from ..state import QuizifyGameState

_LOGGER = logging.getLogger(__name__)

__all__ = ["LightningDriver"]


class LightningDriver:
    """Drive splash → question → advance → recap for the fast mode."""

    #: How often the wait polls for "everybody answered". The display shows
    #: whole seconds, so ticks are emitted on the ceil() change, not per poll.
    POLL_INTERVAL = 0.25

    #: How often the stall watchdog re-checks (upper bound).
    WATCHDOG_INTERVAL = 1.0

    def __init__(
        self,
        broadcaster: LightningBroadcaster,
        *,
        milestones: MilestoneSink | None = None,
        splash_grace: float = 1.0,
        splash_hold: float = 3.0,
        runtime: Runtime | None = None,
    ) -> None:
        self._runtime = runtime
        self._out = broadcaster
        self._milestones = milestones
        self._splash_grace = splash_grace
        self._splash_hold = splash_hold
        # Stall watchdog: when a question or tick last went out, and whether
        # the watchdog has taken the round over (so the cancel it issues is
        # not reported as a mystery cancellation).
        self._last_progress = time.monotonic()
        self._watchdog_fired = False

    async def run(
        self,
        game_state: QuizifyGameState,
        *,
        auto_dismiss_splash: bool = False,
        resumed: bool = False,
    ) -> None:
        """Run the whole mode to its recap.

        With ``auto_dismiss_splash`` (the #285 auto flow) the loop first holds
        the intro splash for ``splash_hold`` seconds and dismisses it itself —
        there is no host "Start" tap any more.

        With ``resumed`` (#1558) the host paused mid-question and resumed: the
        loop picks the current question up where its clock stopped. The resume
        snapshot already put it back on every screen, so it is not sent again.
        """
        self._touch()
        main = asyncio.current_task()
        watchdog = (
            spawn_background_task(
                self._runtime,
                self._watchdog(game_state, main),
                "quizify_lightning_watchdog",
            )
            if main is not None
            else None
        )
        try:
            await self._run(
                game_state, auto_dismiss_splash=auto_dismiss_splash, resumed=resumed
            )
        except asyncio.CancelledError:
            lr = game_state.lightning
            if game_state.phase == GamePhase.LIGHTNING and not self._watchdog_fired:
                # An unexplained freeze (v1.26.0-RC5 live test) ended in a
                # silent cancel with the phase still LIGHTNING: say so.
                _LOGGER.warning(
                    "Lightning loop cancelled while the round is still running "
                    "(question index %s)",
                    lr.index if lr is not None else None,
                )
            else:
                _LOGGER.debug("Lightning loop cancelled")
        except Exception:  # noqa: BLE001
            # #307: an unexpected exception here used to kill the lightning
            # task silently, hanging the round on the current question with a
            # frozen clock. Log it so the failure surfaces.
            _LOGGER.exception("Lightning loop crashed")
        finally:
            # A watchdog that has taken over is mid-recap; let it finish.
            if watchdog is not None and not self._watchdog_fired:
                watchdog.cancel()

    def _touch(self) -> None:
        self._last_progress = time.monotonic()

    async def _watchdog(
        self, game_state: QuizifyGameState, main: asyncio.Task | None
    ) -> None:
        """Finish a round whose loop has gone quiet for 2 x the question window.

        Ticks go out about once a second, so a gap this long means the loop is
        stuck, not slow. Idempotent: only acts while the phase is LIGHTNING,
        and finishing the round changes it.
        """
        try:
            while game_state.phase == GamePhase.LIGHTNING:
                lr = game_state.lightning
                if lr is None:
                    return
                limit = 2 * lr.seconds_per_question
                idle = time.monotonic() - self._last_progress
                if idle > limit:
                    _LOGGER.warning(
                        "Lightning round stalled on question index %s for %.0f s "
                        "(limit %.0f s); finishing it",
                        lr.index,
                        idle,
                        limit,
                    )
                    self._watchdog_fired = True
                    game_state.finish_lightning_round()
                    if main is not None:
                        main.cancel()
                    await self._out.send_lightning_recap(game_state)
                    return
                await asyncio.sleep(
                    min(self.WATCHDOG_INTERVAL, max(limit - idle, 0.01))
                )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Lightning watchdog crashed")

    async def _run(
        self,
        game_state: QuizifyGameState,
        *,
        auto_dismiss_splash: bool,
        resumed: bool = False,
    ) -> None:
        if not resumed:
            await self._open(game_state, auto_dismiss_splash=auto_dismiss_splash)

        # #1558: after a pause the question on screen is still the current one.
        send = not resumed
        while game_state.phase == GamePhase.LIGHTNING:
            lr = game_state.lightning
            if lr is None:
                return
            if send:
                await self._out.send_lightning_question(game_state, lr)
                self._touch()
                # Re-arm the question clock now (after the broadcast) so the
                # countdown the players see matches the server window.
                lr.restart_clock()
            send = True
            if not await self._wait_out_question(game_state, lr):
                return
            # #746, the re-check the hot-seat loop got in #671 and this one did
            # not: the wait only tests the phase AFTER a sleep, so the
            # all-answered ``break`` leaves it untested. An end_game landing in
            # that gap was still followed by ``lr.advance()`` — a lightning
            # question scored, and a recap frame broadcast, after the finale.
            if game_state.phase != GamePhase.LIGHTNING:
                return
            # No reveal — score silently and arm the next question.
            if not lr.advance():
                game_state.finish_lightning_round()
                await self._out.send_lightning_recap(game_state)
                return

    async def _open(
        self, game_state: QuizifyGameState, *, auto_dismiss_splash: bool
    ) -> None:
        """The intro splash and its beat, before the first question."""
        # #708: the mode's one beat, on the splash rather than on the first
        # question — the splash IS the announcement, and the narrator should be
        # talking over it and not over the clock. Reported whichever way the
        # splash is dismissed, so the #285 auto flow and a host's tap sound the
        # same.
        self._milestone("lightning_started", game_state, game_state.lightning)
        if auto_dismiss_splash:
            # Hold the intro splash on its own, then advance out of it.
            await asyncio.sleep(self._splash_hold)
            if game_state.phase != GamePhase.LIGHTNING:
                return
            game_state.begin_lightning_questions()
        # Brief grace so clients swap from the intro splash (#201) to the
        # question view before the first clock starts ticking.
        await asyncio.sleep(self._splash_grace)

    async def _wait_out_question(
        self, game_state: QuizifyGameState, lr: LightningRound
    ) -> bool:
        """Wait for the fixed window or for everyone to answer.

        Returns False when the phase left LIGHTNING mid-wait, i.e. the caller
        must not settle anything.
        """
        step = self.POLL_INTERVAL
        # The display shows whole seconds (1 Hz), so only push a tick when the
        # ceil(remaining) actually changes — no point broadcasting at the 4 Hz
        # poll cadence (#258).
        last_shown = None
        # #1424: the window is the round's own monotonic clock (the countdown
        # the players see), not the sum of poll sleeps, so a slow tick send
        # cannot stretch it.
        while not lr.is_expired():
            shown = math.ceil(lr.time_remaining())
            if shown != last_shown:
                await self._out.send_lightning_tick(game_state, lr)
                self._touch()
                last_shown = shown
            connected = [p.name for p in game_state.get_players() if p.connected]
            if lr.all_connected_answered(connected):
                return True
            await asyncio.sleep(step)
            if game_state.phase != GamePhase.LIGHTNING:
                return False
        return True

    def _milestone(self, name: str, *args: Any) -> None:
        """Fire one house beat, if a sink is wired."""
        fire_milestone(self._milestones, name, *args)
