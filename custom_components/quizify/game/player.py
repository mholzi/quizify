"""Player session management for Quizify."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

# The palette lives in palette.py, generated from design/tokens.json (#1178).
# Re-exported here because player_registry and the tests import it from this
# module.
from .palette import PLAYER_COLORS as PLAYER_COLORS


@dataclass
class PlayerSession:
    """Represents a connected player."""

    name: str
    # Opaque handle for the transport this player is currently attached to.
    # The game layer never dereferences it: the id -> socket map lives in
    # ``server.connection.ConnectionManager`` alone (#882). ``None`` means
    # "no transport bound", which is the normal state for a player built by
    # a test or restored from a snapshot.
    connection_id: str | None = None
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    score: int = 0
    streak: int = 0
    connected: bool = True
    # Away when "Next game" opened the lobby; the lobby timer keeps it (#1421).
    kept_away: bool = False
    is_admin: bool = False
    color: str = ""  # assigned on join from PLAYER_COLORS palette
    # True only while a question this player walked in on is still
    # unevaluated (join during QUESTION_ACTIVE / PAUSED — see
    # MID_QUESTION_PHASES). NOT "joined after the lobby": a join between
    # rounds leaves this False so the next round waits for them (#727).
    joined_late: bool = False
    joined_at: float = field(default_factory=time.time)
    submitted: bool = False
    current_answer: int | None = None
    # Estimate-question guess (#275). Holds the player's clamped numeric guess
    # for the current estimate round, or None for MC rounds / no guess.
    current_guess: float | None = None
    submission_time: float | None = None
    # cached at submit_answer time, read in _do_evaluate_round
    last_answer_correct: bool = False
    # Elapsed seconds between round start and this player's submission.
    # Captured in submit_answer so per-question stats can record honest
    # times without re-deriving from speed_bonus arithmetic.
    last_elapsed: float = 0.0
    round_score: int = 0
    # speed_bonus, streak_bonus, diff_mult
    round_score_breakdown: dict = field(default_factory=dict)
    round_history: list[str] = field(default_factory=list)
    # Parallel to round_history: did the round score as a hit (#1084)?
    round_hits: list[bool] = field(default_factory=list)

    # Superlative tracking
    # elapsed per correct answer
    answer_times: list[float] = field(default_factory=list)
    round_scores: list[int] = field(default_factory=list)  # score per round
    max_streak: int = 0
    freezes_used: int = 0
    powerups_used: int = 0  # any type — shown on finale "POWER-UPS GENUTZT"
    hard_score: int = 0

    # Rounds the player actually participated in (incremented in _do_evaluate_round).
    # Used by get_average_score() to exclude players who haven't played a round yet,
    # so a late joiner doesn't inherit a 0 average inflated by other late joiners.
    rounds_played: int = 0

    # Normal rounds this player missed while disconnected, since they were
    # last connected (#1150). The host's "Out of scoring" button appears once
    # this reaches one: a locked phone between two rounds is normal, a round
    # that went by without them is the first sign they have left.
    rounds_missed: int = 0

    # Wager-round bookkeeping (gameplay idea #3, Jeopardy-style final round).
    # Holds the player's wager as a PERCENT of their current score (0-100).
    # None = no wager submitted yet; on the final round, the wager overrides
    # normal scoring (+wager% if correct, -wager% if wrong). Reset at the
    # start of every round so the value can't leak across rounds.
    wager: int | None = None

    # Reaction-bonus bookkeeping (gameplay idea #11). Set of round numbers
    # in which this player has already granted a +1 reaction bonus —
    # enforces "one bonus per reactor per round" so spam-clicking emojis
    # can't farm points for everyone.
    reaction_bonuses_given: set[int] = field(default_factory=set)

    # Inbound side of the same mechanic: round_number -> count of +1 bonuses
    # this player has RECEIVED that round, capped per round. Previously stashed
    # as a dynamic attribute by the reaction handler; promoted to a real field
    # so reset_for_new_game() clears it. Without the reset it persisted across
    # games and — because round numbers restart at 1 each game — a player who
    # hit the cap in round N of the old game was wrongly blocked from receiving
    # bonuses in round N of the new game (#167).
    _reaction_bonuses_received: dict[int, int] = field(default_factory=dict)

    # Streak milestone bookkeeping. Cumulative bonus this game + count of
    # discrete milestone hits (3, 5, 10, ...). Surfaced on the finale stats
    # panel and rolled into all-time stats; reset in reset_for_new_game.
    streak_milestone_bonus_total: int = 0
    streak_milestones_hit: int = 0
    # This round's milestone, remembered at the tap so the settlement results
    # built at the reveal can carry it to the TV chip (#1335). Cleared per round.
    round_milestone_bonus: int = 0
    round_milestone_streak: int = 0

    # ---- Participant shape (#1107) ------------------------------------
    # A solo player is ranked next to teams, so it answers to the two
    # attributes that tell a row's identity apart — explicitly, instead of
    # every caller probing ``getattr(p, "team_id", None)`` and
    # ``getattr(p, "members", ...)``. Properties, not fields: they are derived,
    # and stay out of the dataclass constructor and any field iteration.

    @property
    def team_id(self) -> str | None:
        """Always ``None``: a player is not a team (see ``Participant``)."""
        return None

    @property
    def members(self) -> list[str]:
        """The people behind this row: the player alone (#969).

        A fresh list on every read, so appending to it changes nothing.
        """
        return [self.name]

    @property
    def is_active(self) -> bool:
        """True while this player counts as present in the room.

        Since #882 this is simply ``connected``. The flag used to be
        double-checked against ``ws.closed`` because a dropped socket whose
        ``_handle_disconnect`` had not run yet left a stale ``connected =
        True`` ghost — and a ghost counted as an active participant blocks
        all-submitted early reveal for the whole room. That check needed the
        transport inside the game model. The server layer now reaps such
        ghosts (``QuizifyWebSocketHandler._reap_closed_connections``) before
        the two decisions that ever cared, so the flag is the single source
        of truth and ``game/`` no longer imports aiohttp.
        """
        return self.connected

    def submit_answer(self, answer_index: int, timestamp: float) -> None:
        """Record an answer submission."""
        self.submitted = True
        self.current_answer = answer_index
        self.submission_time = timestamp

    def reset_round(self) -> None:
        """Reset round-specific state for new round."""
        self.submitted = False
        self.current_answer = None
        self.current_guess = None
        self.submission_time = None
        self.last_answer_correct = False
        self.round_score = 0
        self.round_score_breakdown = {}
        self.round_milestone_bonus = 0
        self.round_milestone_streak = 0
        # Wager is per-round — clear so the previous round's wager doesn't
        # accidentally apply on the next final-round attempt (replays etc.).
        self.wager = None

    def record_round_result(self, result: str, *, scored_hit: bool = False) -> None:
        """Record the result of a round ('correct', 'wrong', or 'timeout').

        ``scored_hit`` marks a round whose ``result`` is not ``correct`` but
        which still earned points: an estimate guess that landed close enough
        to score (#1084). It only feeds the finale share card, so the card's
        "Correct" tally agrees with the points. Reveal, highlights and streaks
        keep reading ``result`` unchanged.
        """
        self.round_history.append(result)
        self.round_hits.append(result == "correct" or scored_hit)

    def add_reaction_bonus(self, round_num: int, cap: int) -> bool:
        """Award a +1 reaction bonus for ``round_num``, respecting ``cap``.

        Encapsulates the inbound reaction-bonus bookkeeping so the WS layer
        no longer pokes ``_reaction_bonuses_received`` directly. Each player
        may receive at most ``cap`` bonuses per round; once at the cap the
        call is a no-op. Returns ``True`` when a bonus was actually granted
        (score/round_score incremented), ``False`` when the cap blocked it.
        """
        received = self._reaction_bonuses_received.get(round_num, 0)
        if received >= cap:
            return False
        self._reaction_bonuses_received[round_num] = received + 1
        self.score += 1
        self.round_score += 1
        return True

    def reset_for_new_game(self) -> None:
        """Reset all game-level stats for a new game."""
        self.joined_late = False
        self.kept_away = False
        self.score = 0
        self.streak = 0
        self.round_history = []
        self.round_hits = []
        self.answer_times = []
        self.round_scores = []
        self.max_streak = 0
        self.freezes_used = 0
        self.powerups_used = 0
        self.hard_score = 0
        self.rounds_played = 0
        self.rounds_missed = 0
        self.streak_milestone_bonus_total = 0
        self.streak_milestones_hit = 0
        self.wager = None
        self.reaction_bonuses_given = set()
        self._reaction_bonuses_received = {}
        self.reset_round()
