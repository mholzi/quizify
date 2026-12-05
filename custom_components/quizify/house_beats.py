"""The house-beat hub: the one place a game moment fans out to the house (#1347).

Nine game moments the house reacts to. Each is ONE method here, and each
method is the whole fan-out: which consumers hear this beat and what they are
asked to do about it. This used to live on the websocket handler, which made
the transport class the hub for narration and the HA bus as well; the handler
now owns one :class:`HouseBeats` and the mode drivers, the answer path and the
join path report to it directly.

Six of the nine are the beats of an ordinary round. Three are the openings of
the detour modes (#708) — and only the openings, because every other moment
inside a detour is one of the six: the chair answers a question and gets a
reveal, so it reports ``question_shown`` and ``reveal`` rather than a
mode-shaped copy of them.

The six moments in :class:`~custom_components.quizify.game.drivers.protocols.
MilestoneSink` are the contract a mode driver holds; the other three
(``streak_milestone``, ``player_joined``, ``game_ended``) are beats no driver
reports.

The narrator is deliberately NOT wired up as a subscriber of
:class:`~custom_components.quizify.game_events.QuizifyEventEmitter`, which is
the shape the lights and the SFX use. The emitter's fires are gated on the
house master (``CONF_HOUSE_EVENTS_ENABLED``, off out of the box), while
narration has its own independent master in the TTS panel — routing speech
through the bus would silence the quizmaster on every install that has
narration on and house events off.

Part of #1347: the phase-driven consumers (lights, TTS, lobby music, emitter)
still derive their transitions from ``register_state_callback``; moving those
onto this hub is a follow-up.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .game.questions import Question
    from .game.state import QuizifyGameState, RoundSummary
    from .game_events import QuizifyEventEmitter
    from .tts import QuizifyTTSAnnouncer

_LOGGER = logging.getLogger(__name__)


class HouseBeats:
    """Fan one game beat out to the narrator and the HA event emitter.

    Both consumers are optional: ``None`` is the standalone dev server and an
    HA install with no TTS entity, and stays a silent no-op. They are re-wired
    through :attr:`tts_announcer` / :attr:`event_emitter` at setup and on
    options reloads.
    """

    def __init__(self) -> None:
        self.tts_announcer: QuizifyTTSAnnouncer | None = None
        self.event_emitter: QuizifyEventEmitter | None = None
        # Streak milestones scored this round, held until the reveal (#1185).
        # The server scores an answer the moment it is tapped, but a milestone
        # said out loud then tells the room the answer was right while the
        # others are still thinking. Each entry is (round, name, streak, bonus);
        # :meth:`reveal` drains the current round, :meth:`question_shown` drops
        # anything left over from an earlier one.
        self._held_milestones: list[tuple[int, str, int, int]] = []

    def _fire(self, consumer: object | None, method: str, *args: object) -> None:
        """Deliver one beat to one consumer, or do nothing (#886).

        Both guards are load-bearing. ``None`` must stay a silent no-op rather
        than an Optional threaded through every dispatch point; and a broken
        TTS entity is not a reason to stall a game loop, which is why the
        exception is logged and swallowed here — the ``MilestoneSink`` contract
        says these never raise.
        """
        if consumer is None:
            return
        try:
            getattr(consumer, method)(*args)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("House beat %s raised", method)

    # -- MilestoneSink (game/drivers/protocols.py) ----------------------

    def question_shown(
        self,
        question: Question,
        round_no: int,
        total_rounds: int,
        options: list[str] | None = None,
    ) -> None:
        """A question just went out to the room (#789).

        The announcer gets the shuffled option texts, so the spoken letters
        match the TV grid; the bus event deliberately gets only the round and
        the question type, never the text or the answers, which would leak the
        question to automations before the players see it.
        """
        # A new question: whatever a previous round held is stale (#1185).
        self._held_milestones = [
            m for m in self._held_milestones if m[0] == round_no
        ]
        self._fire(
            self.tts_announcer,
            "announce_question",
            question,
            round_no,
            total_rounds,
            options,
        )
        self._fire(
            self.event_emitter,
            "notify_question_shown",
            question,
            round_no,
            total_rounds,
        )

    def time_running_out(self, seconds_remaining: float) -> None:
        """The answer window is running down (#789).

        Called on every timer tick. Each consumer keeps its own once-per-round
        guard and its own threshold — the spoken warning at 10s, the light
        pulse at 5s — so this stays a plain fan-out.
        """
        self._fire(self.tts_announcer, "announce_countdown", seconds_remaining)
        self._fire(
            self.event_emitter, "notify_time_running_out", seconds_remaining
        )

    def reveal(
        self, game_state: QuizifyGameState, summary: RoundSummary | None = None
    ) -> None:
        """The answer is out and the round has been scored (#789).

        ``summary`` overrides the game's round summary — the Hot Seat passes
        its chair's question, which is not the round summary (#1092).
        """
        milestones = self._drain_milestones(game_state)
        self._fire(
            self.tts_announcer,
            "announce_reveal",
            game_state,
            summary,
            [(name, streak) for name, streak, _bonus in milestones],
        )
        self._fire(
            self.event_emitter, "notify_answer_revealed", game_state, summary
        )
        # The streak goes out WITH the reveal, never before it (#1185): the
        # bus event used to fire on the tap, and the lights and the speaker
        # riding on it told the room the answer was right while a question was
        # still live. Same payload, later moment — after the reveal event, so
        # an automation always sees the answer first.
        for name, streak, bonus in milestones:
            self._fire(
                self.event_emitter,
                "notify_streak_milestone",
                name,
                streak,
                bonus,
            )

    def _drain_milestones(
        self, game_state: QuizifyGameState
    ) -> list[tuple[str, int, int]]:
        """Hand over this round's held milestones and forget them (#1185).

        A milestone from an older round is dropped rather than announced: its
        reveal has passed, and saying it now would be about a different
        question.
        """
        held = self._held_milestones
        self._held_milestones = []
        round_no = getattr(game_state, "round", None)
        return [
            (name, streak, bonus)
            for rnd, name, streak, bonus in held
            if round_no is None or rnd in (round_no, -1)
        ]

    # -- MilestoneSink, the detours (#708) ------------------------------
    #
    # One beat per mode, for the one moment each mode has that an ordinary
    # round does not. Everything else a detour does already arrives above:
    # the chair's question through :meth:`question_shown`, its clock through
    # :meth:`time_running_out`, its settlement through :meth:`reveal`.

    def hot_seat_started(self, hot_seat: Any) -> None:
        """The chair has been sold (#616/#708).

        The narrator gets the person and the points — the sealed bid becomes
        public at this exact moment, so this line is the room's first word on
        it. The bus event carries the percentage and the field size as well,
        which speech would only clutter.
        """
        self._fire(
            self.tts_announcer,
            "announce_hot_seat_started",
            getattr(hot_seat, "seat_holder", "") or "",
            getattr(hot_seat, "winning_stake", 0),
        )
        self._fire(self.event_emitter, "notify_hot_seat_started", hot_seat)

    def wager_open(self, game_state: QuizifyGameState, seconds: float) -> None:
        """The betting window is open (#656/#708).

        The spoken line takes no arguments: it doubles as the "final round"
        call, and reading the deadline out would be narrating a countdown the
        players already have on screen. The bus event gets the deadline,
        because an automation has no screen.
        """
        self._fire(self.tts_announcer, "announce_wager_open")
        self._fire(
            self.event_emitter, "notify_wager_open", game_state, seconds
        )

    def lightning_started(
        self, game_state: QuizifyGameState, lightning: Any
    ) -> None:
        """The fast round is starting (#42/#708)."""
        self._fire(self.tts_announcer, "announce_lightning_started")
        self._fire(
            self.event_emitter,
            "notify_lightning_started",
            game_state,
            lightning,
        )

    # -- Beats no driver reports ----------------------------------------

    def streak_milestone(
        self,
        player_name: str,
        streak: int,
        bonus: int,
        round_no: int | None = None,
    ) -> None:
        """A player hit a streak milestone (#789) — held until the reveal.

        Not on the sink because a milestone is scored by the answer path, not
        by a mode's control loop; a driver has no occasion to report one.

        Nothing goes out here (#1185). The answer is scored on the tap, so a
        milestone announced from this point — spoken, flashed, rung or fired on
        the bus — told the room the answer was right while the question was
        still live. It is queued for :meth:`reveal`, which bundles it into the
        reveal sentence and fires the bus event after the answer.
        """
        self._held_milestones.append(
            (round_no if round_no is not None else -1, player_name, streak, bonus)
        )

    def player_joined(self, player_name: str, is_admin: bool) -> None:
        """Somebody walked into the lobby (#281).

        Narration only: there is no ``quizify_player_joined`` bus event, and
        the host's own admin-as-player tab is skipped inside the announcer so
        the room never hears the host announce themselves.
        """
        self._fire(self.tts_announcer, "announce_join", player_name, is_admin)

    def game_ended(self, game_state: QuizifyGameState) -> None:
        """The finale is on screen (#366).

        Bus only: the announcer says its piece in :meth:`reveal` for the final
        round, and the finale itself has no spoken line.
        """
        self._fire(self.event_emitter, "notify_game_ended", game_state)
