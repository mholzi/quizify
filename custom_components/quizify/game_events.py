"""Home Assistant event backbone for Quizify — "The House Plays Along" (#366).

Fires ``hass.bus`` events at every game milestone so the host can drive their
own automations off the quiz (dim the lights on a reveal, flash a lamp on a
streak, play a fanfare when the winner is decided, …). This is the clean event
layer the later light/SFX phases of #494 hook into instead of poking the game
loop directly.

The emitter mirrors :class:`~custom_components.quizify.lights.QuizifyPartyLights`:
it subscribes to ``QuizifyGameState`` state callbacks for the phase-driven
milestones (game start / finale / winner) and is called from the WebSocket
dispatch points for the richer per-event milestones (question shown, reveal,
streak, game ended) where the full round data is already assembled — the
handler's house beats (``question_shown``, ``reveal``, …) fan out to the
narrator and to this emitter from one place each.

Everything no-ops cleanly when there is no Home Assistant instance (the
standalone dev server has no event bus), matching
:func:`~custom_components.quizify.ha_service.fire_and_forget_service`.

Event catalog
-------------
All events live in the ``quizify_*`` namespace. Payloads are JSON-serializable
and PII-minimal — player *display* names are included (they are already
broadcast to every client), but nothing else identifying. These names +
payload shapes are the stable contract the #366 automation blueprints build on,
so treat them as an API: additive changes only.

``quizify_game_started``      — {game_id, player_count, round_count}
``quizify_question_shown``    — {round, total_rounds, question_type}
``quizify_time_running_out``  — {seconds_remaining}
``quizify_answer_revealed``   — {round, correct_option_index, correct_option_text,
                                 correct_count, total_players}
``quizify_streak_milestone``  — {player_name, streak, bonus}
                                 Fired at the REVEAL, right after
                                 ``quizify_answer_revealed`` — not on the
                                 answer (changed in #1185; the payload is
                                 unchanged, the moment moved).
``quizify_finale_started``    — {}
``quizify_winner_decided``    — {winner_name, score}
``quizify_game_ended``        — {leaderboard: [{name, score}, ...]}

The three detour modes report their own opening beat (#708). Everything that
happens *inside* a detour is an ordinary milestone — the chair's question is a
``quizify_question_shown``, its settlement a ``quizify_answer_revealed`` — so
only the moment a mode has no equivalent for gets a name of its own:

``quizify_hot_seat_started``  — {player_name, entrant_name, bid_pct, stake,
                                 bidder_count}
``quizify_wager_open``        — {round, total_rounds, seconds}
``quizify_lightning_started`` — {question_count, seconds_per_question,
                                 player_count}
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from .game.state import GamePhase, QuizifyGameState, RoundSummary
from .house_settings import HouseSettings
from .phase_feed import PhaseFeed, PhaseSubscription

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# --- Event catalog (stable names — see module docstring for payload schemas) --
EVENT_GAME_STARTED = "quizify_game_started"
EVENT_QUESTION_SHOWN = "quizify_question_shown"
EVENT_TIME_RUNNING_OUT = "quizify_time_running_out"
EVENT_ANSWER_REVEALED = "quizify_answer_revealed"
EVENT_STREAK_MILESTONE = "quizify_streak_milestone"
EVENT_FINALE_STARTED = "quizify_finale_started"
EVENT_WINNER_DECIDED = "quizify_winner_decided"
EVENT_GAME_ENDED = "quizify_game_ended"
# The detour modes (#708). One event per mode, fired at the moment the mode
# genuinely begins — everything after that reuses the ordinary beats above.
EVENT_HOT_SEAT_STARTED = "quizify_hot_seat_started"
EVENT_WAGER_OPEN = "quizify_wager_open"
EVENT_LIGHTNING_STARTED = "quizify_lightning_started"

# Seconds-remaining threshold for the ``quizify_time_running_out`` event. Fires
# once per round when the round timer first drops to/below this — the final
# stretch that drives the faster "breathing" light pulse. Deliberately tighter
# than the TTS spoken warning (10s, see tts.COUNTDOWN_THRESHOLD_SECONDS) so the
# accent reads as the truly-final urgency, not the same moment as the narration.
TIME_RUNNING_OUT_THRESHOLD_SECONDS = 5.0


class QuizifyEventEmitter:
    """Fires ``hass.bus`` events at game milestones (#366).

    Constructed per config entry; attaches a state callback for the phase-driven
    milestones and exposes ``notify_*`` forwarders the WS handler's house
    beats call alongside the narrator. A no-op everywhere when there is no HA
    instance (standalone dev server).
    """

    def __init__(
        self,
        hass: HomeAssistant | None,
        game_state: QuizifyGameState,
        enabled: bool = True,
        settings: HouseSettings | None = None,
        phases: PhaseFeed | None = None,
    ) -> None:
        """Build the event backbone.

        ``settings`` is the shared :class:`HouseSettings` (#789) — the master
        toggle for the whole backbone lives there in two layers: the
        config-entry value (``CONF_HOUSE_EVENTS_ENABLED``, default off, so the
        integration stays silent on the bus until the host opts in) and the
        admin panel's tri-state runtime override. ``enabled`` is the standalone
        form used by the dev server and the unit tests; it seeds a private
        settings object that behaves identically.
        """
        self._hass = hass
        self._game = game_state
        self._settings = settings or HouseSettings(house_enabled=bool(enabled))
        # Phase transitions arrive as (prev, new) from the shared feed (#1347),
        # so phase-driven events fire only on transitions, not on every
        # state_callback flap. Survives an options reload because the reload no
        # longer rebuilds this object (#789).
        self._phases = phases if phases is not None else PhaseFeed(game_state)
        self._phase_sub: PhaseSubscription | None = None
        # One-shot guard so the "time running out" event fires at most once per
        # round. Reset at every question start (see ``notify_question_shown``),
        # mirroring the TTS announcer's ``_countdown_announced`` pattern.
        self._time_running_out_fired: bool = False

    @property
    def is_configured(self) -> bool:
        # Configured == the master toggle is on AND we have a bus to fire on.
        # Unlike lights/TTS there is no per-entry entity to gate on, but the
        # host must still opt in via CONF_HOUSE_EVENTS_ENABLED (default off) —
        # or via the admin panel's runtime master (#494 P4).
        return self._settings.master_enabled and self._hass is not None

    def attach(self) -> None:
        """Subscribe to game-state phase transitions. Idempotent."""
        self._phase_sub = self._phases.subscribe(self._on_phase)

    def detach(self) -> None:
        if self._phase_sub is not None:
            self._phase_sub.close()
            self._phase_sub = None

    # ------------------------------------------------------------------
    # Per-game configuration (#494 Phase 4 — the "House Plays Along" panel)
    # ------------------------------------------------------------------

    def configure(self, enabled: bool) -> None:
        """Override the config-entry master toggle at runtime (#494 P4).

        The admin panel's master switch decides whether the house reacts at all;
        this is how it reaches the event backbone without an options-flow round
        trip.

        There are deliberately NO per-event toggles here. The bus events are the
        integration's public automation API (#366) — a host's own blueprints ride
        them, and those must keep firing even when Quizify's OWN light/SFX
        consumers are switched off. That asymmetry IS the panel's "events only"
        preset: master on, every light/SFX toggle off → the bus stays live, the
        house stays quiet.
        """
        # The master is the one panel value shared with the party lights and the
        # SFX player, so it is written to the shared settings (#789).
        self._settings.enabled_override = bool(enabled)

    # There is deliberately no export/restore_runtime_state pair any more
    # (#789). It carried ``_last_phase`` and the panel's master across the
    # rebuild an options reload used to perform, so that a reload landing on
    # round 1 could not re-fire ``quizify_game_started`` and could not discard
    # the panel's master mid-game. Both now hold by construction: the emitter
    # itself outlives the reload, and only the config-entry defaults it reads
    # through :class:`HouseSettings` are refreshed.

    # ------------------------------------------------------------------
    # Phase-driven milestones (state-callback path)
    # ------------------------------------------------------------------

    def _on_state_changed(self) -> None:
        """Re-read the game's phase (a state callback fired)."""
        self._phases.notify(self._on_phase)

    def _on_phase(self, prev: GamePhase | None, phase: GamePhase) -> None:
        """React to phase transitions: game start, finale, winner.

        The richer per-event milestones (question / reveal / streak / game end)
        are pushed from the house-beat hub instead — this path only sees the
        phase.
        """
        if not self.is_configured:
            if self._phase_sub is not None:
                self._phase_sub.resync()
            return

        # LOBBY → first QUESTION_ACTIVE at round 1 means "game starting".
        # Mirrors the TTS "Quizify starting" detection so the two agree on what
        # a game start is.
        if (
            prev in (None, GamePhase.LOBBY)
            and phase == GamePhase.QUESTION_ACTIVE
            and self._game.round == 1
        ):
            self._fire(
                EVENT_GAME_STARTED,
                {
                    "game_id": self._game.game_id,
                    "player_count": len(self._game.get_players()),
                    "round_count": self._game.total_rounds,
                },
            )
            return

        # Any phase → FINALE means the game is over: announce the finale and,
        # when there is a clear leader, who won. Two thin events so a blueprint
        # can react to "the game ended" and "we have a winner" independently.
        if phase == GamePhase.FINALE:
            self._fire(EVENT_FINALE_STARTED, {})
            leader = self._game.leader
            if leader is not None:
                self._fire(
                    EVENT_WINNER_DECIDED,
                    {"winner_name": leader.name, "score": leader.score},
                )

    # ------------------------------------------------------------------
    # Per-event milestones (WS-dispatch path) — thin forwarders the WS
    # handler's house beats call alongside the narrator's announce_* hooks.
    # ------------------------------------------------------------------

    def notify_question_shown(
        self, question: Any, round_no: int, total_rounds: int
    ) -> None:
        """Fire ``quizify_question_shown`` at round start.

        Reuses the ``question`` already assembled at the fan-out point; only the
        type (multiple_choice / estimate) is exposed — not the text/answers,
        which would leak the question to automations before players see it.

        Resets the per-round "time running out" one-shot guard unconditionally
        (round start is the lifecycle point the TTS announcer resets its own
        ``_countdown_announced`` guard) so the countdown event can fire once
        more this round.
        """
        self._time_running_out_fired = False
        self._fire(
            EVENT_QUESTION_SHOWN,
            {
                "round": round_no,
                "total_rounds": total_rounds,
                "question_type": getattr(question, "type", None),
            },
        )

    def notify_time_running_out(self, seconds_remaining: float) -> None:
        """Fire ``quizify_time_running_out`` in the final seconds of a round.

        Driven from the timer-tick loop, which calls this every tick with the
        room's minimum remaining time — mirroring the spoken countdown warning
        (:meth:`~custom_components.quizify.tts.QuizifyTTSAnnouncer.announce_countdown`).
        Fires the first time that crosses to/below
        ``TIME_RUNNING_OUT_THRESHOLD_SECONDS`` and then no-ops for the rest of
        the round via the ``_time_running_out_fired`` one-shot guard (reset at
        every question start), so a blueprint sees a single "hurry up" pulse in
        the final stretch rather than a stream of ticks.
        """
        if self._time_running_out_fired:
            return
        if not 0 < seconds_remaining <= TIME_RUNNING_OUT_THRESHOLD_SECONDS:
            return
        self._time_running_out_fired = True
        self._fire(
            EVENT_TIME_RUNNING_OUT,
            {"seconds_remaining": seconds_remaining},
        )

    def notify_answer_revealed(
        self, game_state: QuizifyGameState, summary: RoundSummary | None = None
    ) -> None:
        """Fire ``quizify_answer_revealed`` from the reveal dispatch point.

        Pulls everything from the round summary the reveal broadcast already
        built. ``correct_option_index`` is the index of the correct answer in
        the question's canonical ``answers`` list (``None`` for estimate rounds,
        which have no option list). ``summary`` overrides the round summary —
        the Hot Seat passes its chair's question (#1092).
        """
        if summary is None:
            summary = game_state.get_round_summary()
        if summary is None:
            return
        correct_text = ""
        if summary.correct_answer is not None:
            correct_text = summary.correct_answer.text or ""
        # Index of the correct option in the canonical answers list. Estimate
        # rounds carry no options → leave it None.
        correct_index: int | None = None
        answers = getattr(summary.question, "answers", None) or []
        for i, ans in enumerate(answers):
            if getattr(ans, "correct", False):
                correct_index = i
                break
        correct_count = sum(1 for r in summary.results if r.correct)
        self._fire(
            EVENT_ANSWER_REVEALED,
            {
                "round": game_state.round,
                "correct_option_index": correct_index,
                "correct_option_text": correct_text,
                "correct_count": correct_count,
                "total_players": len(summary.results),
            },
        )

    def notify_streak_milestone(
        self, player_name: str, streak: int, bonus: int
    ) -> None:
        """Fire ``quizify_streak_milestone`` for a streak level reached.

        Fired at the reveal, once per milestone and after
        ``quizify_answer_revealed`` (#1185). It used to fire on the answer,
        while the question was still live, which told the room the answer was
        right before anyone else had locked in. The payload (#366) is
        unchanged; automations listening for it now run a few seconds later.
        """
        self._fire(
            EVENT_STREAK_MILESTONE,
            {
                "player_name": player_name,
                "streak": streak,
                "bonus": bonus,
            },
        )

    # -- The detour modes (#708) ---------------------------------------
    #
    # A mode's *opening* is the only moment that needs an event of its own.
    # Once a detour is running, what happens inside it is an ordinary
    # milestone: the chair's question fires ``quizify_question_shown`` and its
    # settlement ``quizify_answer_revealed``, because they ARE a question and a
    # reveal. Only "the chair has been sold", "bets are open" and "the fast
    # round is on" have no equivalent in the normal round, so only those three
    # are new names.

    def notify_hot_seat_started(self, hot_seat: Any) -> None:
        """Fire ``quizify_hot_seat_started`` once the chair has been sold.

        Fired at the award and not when the auction opens, for the reason the
        driver treats a bidless auction as a round that never happened (#616):
        an auction nobody wanted is not a Hot Seat, and a blueprint that dimmed
        the room for one would be left holding a mode that does not exist.

        The payload names the person in the chair (already broadcast to every
        client) and what the seat cost, so an automation can react to a
        reckless bid differently from a cautious one. ``entrant_name`` is the
        team in team mode and the same person otherwise (#804).
        """
        self._fire(
            EVENT_HOT_SEAT_STARTED,
            {
                "player_name": getattr(hot_seat, "seat_holder", None),
                "entrant_name": getattr(hot_seat, "winner_name", "") or "",
                "bid_pct": getattr(hot_seat, "winning_pct", 0),
                "stake": getattr(hot_seat, "winning_stake", 0),
                "bidder_count": len(getattr(hot_seat, "bids", ()) or ()),
            },
        )

    def notify_wager_open(
        self, game_state: QuizifyGameState, seconds: float
    ) -> None:
        """Fire ``quizify_wager_open`` when the betting window opens (#656).

        The question is loaded but deliberately unsent — the players are
        betting on the category alone — so the payload carries the round and
        the deadline and nothing about the question, the same withholding the
        wire format applies.
        """
        self._fire(
            EVENT_WAGER_OPEN,
            {
                "round": game_state.round,
                "total_rounds": game_state.total_rounds,
                "seconds": seconds,
            },
        )

    def notify_lightning_started(
        self, game_state: QuizifyGameState, lightning: Any
    ) -> None:
        """Fire ``quizify_lightning_started`` as the fast round opens (#42).

        There is no per-question event inside Lightning on purpose: five
        questions inside seventy-five seconds would be a stream, not a
        milestone, and the phase-driven light recipe already holds the room for
        the whole mode.
        """
        self._fire(
            EVENT_LIGHTNING_STARTED,
            {
                "question_count": getattr(lightning, "num_questions", 0),
                "seconds_per_question": getattr(
                    lightning, "seconds_per_question", 0
                ),
                "player_count": len(game_state.get_players()),
            },
        )

    def notify_game_ended(self, game_state: QuizifyGameState) -> None:
        """Fire ``quizify_game_ended`` with the final leaderboard.

        Emitted from the ``game_ended`` dispatch point (richer than the FINALE
        phase transition, which only knows the single leader). The leaderboard
        is trimmed to ``{name, score}`` per entry — the stable, PII-minimal
        subset a blueprint needs — not the full wire contract. Built from the
        standings (domain objects) rather than the client rows since #747, so
        the bus payload no longer depends on the WebSocket wire format.
        """
        leaderboard = [
            {"name": participant.name, "score": participant.score}
            for participant in game_state.get_standings()
        ]
        self._fire(EVENT_GAME_ENDED, {"leaderboard": leaderboard})

    # ------------------------------------------------------------------
    # Internal — dev-safe bus wrapper
    # ------------------------------------------------------------------

    def _fire(self, event_type: str, data: dict[str, Any]) -> None:
        """Fire ``event_type`` on the HA event bus.

        No-ops when there is no HA instance (standalone dev server has no bus).
        Any exception is caught and logged at WARNING so a bad fire can never
        escape onto the game loop — the same posture as
        :func:`~custom_components.quizify.ha_service.fire_and_forget_service`.
        """
        # Single choke point for every path (phase-callback + notify_* WS
        # forwarders): the master toggle is enforced here, so an off emitter
        # fires nothing regardless of which milestone triggered it. Reads the
        # EFFECTIVE master so the admin panel's runtime override lands (#494 P4).
        if not self._settings.master_enabled:
            return
        hass = self._hass
        if hass is None:
            return
        try:
            hass.bus.async_fire(event_type, data)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Quizify event %s failed: %s", event_type, err)
