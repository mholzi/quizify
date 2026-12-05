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

Every beat is a typed event (:class:`QuestionShown`, :class:`Reveal`, ...)
published to the subscribers, in a fixed order: the narrator, then the HA
event emitter, then anything added with :meth:`HouseBeats.subscribe`. The two
built-in subscribers translate an event into the consumer's own method, so the
consumers keep their API and the hub no longer names their methods.

The phase-driven consumers (lights, TTS, lobby music, emitter) get their
``(prev, new)`` transitions from :class:`~custom_components.quizify.phase_feed.
PhaseFeed`, which is the other half of #1347.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Union

if TYPE_CHECKING:
    from .game.questions import Question
    from .game.state import QuizifyGameState, RoundSummary
    from .game_events import QuizifyEventEmitter
    from .tts import QuizifyTTSAnnouncer

_LOGGER = logging.getLogger(__name__)


# -- Typed beats --------------------------------------------------------


@dataclass(frozen=True)
class QuestionShown:
    """A question just went out to the room."""

    question: Question
    round_no: int
    total_rounds: int
    options: list[str] | None = None


@dataclass(frozen=True)
class TimeRunningOut:
    """The answer window is running down (every timer tick)."""

    seconds_remaining: float


@dataclass(frozen=True)
class Reveal:
    """The answer is out and the round has been scored.

    ``milestones`` are the streak milestones held for this round as
    ``(name, streak, bonus)``; they ride the reveal sentence (#1185).
    """

    game_state: QuizifyGameState
    summary: RoundSummary | None
    milestones: tuple[tuple[str, int, int], ...] = ()


@dataclass(frozen=True)
class StreakMilestone:
    """A held streak milestone, published right after its :class:`Reveal`."""

    player_name: str
    streak: int
    bonus: int


@dataclass(frozen=True)
class HotSeatStarted:
    """The chair has been sold."""

    hot_seat: Any


@dataclass(frozen=True)
class WagerOpen:
    """The betting window is open."""

    game_state: QuizifyGameState
    seconds: float


@dataclass(frozen=True)
class LightningStarted:
    """The fast round is starting."""

    game_state: QuizifyGameState
    lightning: Any


@dataclass(frozen=True)
class PlayerJoined:
    """Somebody walked into the lobby."""

    player_name: str
    is_admin: bool


@dataclass(frozen=True)
class GameEnded:
    """The finale is on screen."""

    game_state: QuizifyGameState


HouseBeat = Union[  # noqa: UP007 - evaluated at runtime, keep it plain
    QuestionShown,
    TimeRunningOut,
    Reveal,
    StreakMilestone,
    HotSeatStarted,
    WagerOpen,
    LightningStarted,
    PlayerJoined,
    GameEnded,
]

BeatSubscriber = Callable[[HouseBeat], None]


def _narrator(announcer: QuizifyTTSAnnouncer) -> BeatSubscriber:
    """The narrator's side of each beat: which line it is asked to say."""

    def on_beat(beat: HouseBeat) -> None:
        if isinstance(beat, QuestionShown):
            announcer.announce_question(
                beat.question, beat.round_no, beat.total_rounds, beat.options
            )
        elif isinstance(beat, TimeRunningOut):
            announcer.announce_countdown(beat.seconds_remaining)
        elif isinstance(beat, Reveal):
            announcer.announce_reveal(
                beat.game_state,
                beat.summary,
                [(name, streak) for name, streak, _bonus in beat.milestones],
            )
        elif isinstance(beat, HotSeatStarted):
            announcer.announce_hot_seat_started(
                getattr(beat.hot_seat, "seat_holder", "") or "",
                getattr(beat.hot_seat, "winning_stake", 0),
            )
        elif isinstance(beat, WagerOpen):
            announcer.announce_wager_open()
        elif isinstance(beat, LightningStarted):
            announcer.announce_lightning_started()
        elif isinstance(beat, PlayerJoined):
            announcer.announce_join(beat.player_name, beat.is_admin)
        # StreakMilestone and GameEnded: spoken inside the reveal / not at all.

    return on_beat


def _emitter(emitter: QuizifyEventEmitter) -> BeatSubscriber:
    """The HA bus's side of each beat."""

    def on_beat(beat: HouseBeat) -> None:
        if isinstance(beat, QuestionShown):
            emitter.notify_question_shown(
                beat.question, beat.round_no, beat.total_rounds
            )
        elif isinstance(beat, TimeRunningOut):
            emitter.notify_time_running_out(beat.seconds_remaining)
        elif isinstance(beat, Reveal):
            emitter.notify_answer_revealed(beat.game_state, beat.summary)
        elif isinstance(beat, StreakMilestone):
            emitter.notify_streak_milestone(
                beat.player_name, beat.streak, beat.bonus
            )
        elif isinstance(beat, HotSeatStarted):
            emitter.notify_hot_seat_started(beat.hot_seat)
        elif isinstance(beat, WagerOpen):
            emitter.notify_wager_open(beat.game_state, beat.seconds)
        elif isinstance(beat, LightningStarted):
            emitter.notify_lightning_started(beat.game_state, beat.lightning)
        elif isinstance(beat, GameEnded):
            emitter.notify_game_ended(beat.game_state)
        # PlayerJoined: narration only, there is no bus event for it.

    return on_beat



class HouseBeats:
    """Publish one game beat as a typed event to the narrator and the emitter.

    Both built-in subscribers are optional: ``None`` is the standalone dev
    server and an HA install with no TTS entity, and stays a silent no-op. They
    are re-wired through :attr:`tts_announcer` / :attr:`event_emitter` at setup
    and on options reloads.
    """

    def __init__(self) -> None:
        self._tts_announcer: QuizifyTTSAnnouncer | None = None
        self._event_emitter: QuizifyEventEmitter | None = None
        self._narrator_sub: BeatSubscriber | None = None
        self._emitter_sub: BeatSubscriber | None = None
        self._extra_subs: list[BeatSubscriber] = []
        # Streak milestones scored this round, held until the reveal (#1185).
        # The server scores an answer the moment it is tapped, but a milestone
        # said out loud then tells the room the answer was right while the
        # others are still thinking. Each entry is (round, name, streak, bonus);
        # :meth:`reveal` drains the current round, :meth:`question_shown` drops
        # anything left over from an earlier one.
        self._held_milestones: list[tuple[int, str, int, int]] = []

    @property
    def tts_announcer(self) -> QuizifyTTSAnnouncer | None:
        return self._tts_announcer

    @tts_announcer.setter
    def tts_announcer(self, announcer: QuizifyTTSAnnouncer | None) -> None:
        self._tts_announcer = announcer
        self._narrator_sub = None if announcer is None else _narrator(announcer)

    @property
    def event_emitter(self) -> QuizifyEventEmitter | None:
        return self._event_emitter

    @event_emitter.setter
    def event_emitter(self, emitter: QuizifyEventEmitter | None) -> None:
        self._event_emitter = emitter
        self._emitter_sub = None if emitter is None else _emitter(emitter)

    def subscribe(self, subscriber: BeatSubscriber) -> Callable[[], None]:
        """Add a subscriber after the narrator and emitter; returns its unsubscribe."""
        self._extra_subs.append(subscriber)

        def _unsubscribe() -> None:
            if subscriber in self._extra_subs:
                self._extra_subs.remove(subscriber)

        return _unsubscribe

    def publish(self, beat: HouseBeat) -> None:
        """Deliver one beat to every subscriber, in a fixed order (#886).

        The order is the narrator, the emitter, then the extras. A subscriber
        that is not wired is skipped, and one that raises is logged and
        swallowed — a broken TTS entity is not a reason to stall a game loop,
        and the ``MilestoneSink`` contract says these never raise.
        """
        subscribers = (self._narrator_sub, self._emitter_sub, *self._extra_subs)
        for subscriber in subscribers:
            if subscriber is None:
                continue
            try:
                subscriber(beat)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("House beat %s raised", type(beat).__name__)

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
        self.publish(QuestionShown(question, round_no, total_rounds, options))

    def time_running_out(self, seconds_remaining: float) -> None:
        """The answer window is running down (#789).

        Called on every timer tick. Each consumer keeps its own once-per-round
        guard and its own threshold — the spoken warning at 10s, the light
        pulse at 5s — so this stays a plain fan-out.
        """
        self.publish(TimeRunningOut(seconds_remaining))

    def reveal(
        self, game_state: QuizifyGameState, summary: RoundSummary | None = None
    ) -> None:
        """The answer is out and the round has been scored (#789).

        ``summary`` overrides the game's round summary — the Hot Seat passes
        its chair's question, which is not the round summary (#1092).
        """
        milestones = self._drain_milestones(game_state)
        self.publish(Reveal(game_state, summary, tuple(milestones)))
        # The streak goes out WITH the reveal, never before it (#1185): the
        # bus event used to fire on the tap, and the lights and the speaker
        # riding on it told the room the answer was right while a question was
        # still live. Same payload, later moment — after the reveal event, so
        # an automation always sees the answer first.
        for name, streak, bonus in milestones:
            self.publish(StreakMilestone(name, streak, bonus))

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
        self.publish(HotSeatStarted(hot_seat))

    def wager_open(self, game_state: QuizifyGameState, seconds: float) -> None:
        """The betting window is open (#656/#708).

        The spoken line takes no arguments: it doubles as the "final round"
        call, and reading the deadline out would be narrating a countdown the
        players already have on screen. The bus event gets the deadline,
        because an automation has no screen.
        """
        self.publish(WagerOpen(game_state, seconds))

    def lightning_started(
        self, game_state: QuizifyGameState, lightning: Any
    ) -> None:
        """The fast round is starting (#42/#708)."""
        self.publish(LightningStarted(game_state, lightning))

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
        self.publish(PlayerJoined(player_name, is_admin))

    def game_ended(self, game_state: QuizifyGameState) -> None:
        """The finale is on screen (#366).

        Bus only: the announcer says its piece in :meth:`reveal` for the final
        round, and the finale itself has no spoken line.
        """
        self.publish(GameEnded(game_state))
