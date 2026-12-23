"""QuestionVoidController — the host strikes a wrong question (#1560).

A question that turns out to be wrong (the pack says "Rhein", the room knows
it is the Danube) used to be resolved only with scoring: everyone who tapped
the pack's answer kept the points. The host can now strike it from the
reveal. Struck means "as if it had never been scored":

* points, streaks and power-ups go back to where they stood when the question
  was dealt — the Steal in both directions, a used Joker or Double back in the
  hand, the final-round wager neither won nor lost;
* the Hot Seat chair's stake and every spectator bet are refunded;
* the question counter keeps counting it — "question 8 of 10" stays.

The snapshot is taken when a question is dealt, after the round's power-up is
handed out, so the one thing that could move a player's numbers before the
reveal — their answer, a power-up, a steal, a bet — is what gets undone.

Lightning questions are not strikable (Markus, 2026-12-23): their answers
only appear in the recap at the end. A detour (Lightning, Hot Seat) throws
the snapshot away, so the normal reveal before it can no longer be struck
once points have moved on top of it.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .phase_controller import GamePhase

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import QuizifyGameState

_LOGGER = logging.getLogger(__name__)

#: The per-player fields a scored question can move. ``submitted`` and the
#: answer itself are left alone: the struck reveal still shows who tapped
#: what, only the points are gone.
PLAYER_FIELDS: tuple[str, ...] = (
    "score",
    "streak",
    "max_streak",
    "round_history",
    "round_hits",
    "answer_times",
    "round_scores",
    "freezes_used",
    "powerups_used",
    "hard_score",
    "rounds_played",
    "streak_milestones_hit",
    "round_score",
    "round_score_breakdown",
    "round_milestone_bonus",
    "round_milestone_streak",
    "wager",
    "_reaction_bonuses_received",
)

#: The same for a team (#365), which scores once per round in place of its
#: members.
TEAM_FIELDS: tuple[str, ...] = (
    "score",
    "streak",
    "max_streak",
    "round_history",
    "round_scores",
    "answer_times",
    "hard_score",
    "freezes_used",
    "rounds_played",
    "streak_milestones_hit",
    "powerups_used",
    "round_score",
    "round_score_breakdown",
    "wager",
    "_reaction_bonuses_received",
)

#: Error codes for a refused strike. Plain strings so the socket layer can
#: hand them on unchanged.
VOID_NOT_POSSIBLE = "void_not_possible"


@dataclass
class _Snapshot:
    """What every participant held when the question was dealt."""

    game_id: str | None
    round: int
    players: dict[str, dict[str, Any]] = field(default_factory=dict)
    teams: dict[str, dict[str, Any]] = field(default_factory=dict)
    powerups: dict[str, Any] = field(default_factory=dict)


def _take(obj: Any, names: tuple[str, ...]) -> dict[str, Any]:
    return {name: copy.deepcopy(getattr(obj, name)) for name in names}


def _put(obj: Any, values: dict[str, Any]) -> None:
    for name, value in values.items():
        setattr(obj, name, copy.deepcopy(value))


class QuestionVoidController:
    """Owns the pre-question snapshot and the strike itself."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game. Nothing captured yet."""
        self._game = game
        self._snapshot: _Snapshot | None = None

    # ------------------------------------------------------------------
    # Snapshot lifecycle
    # ------------------------------------------------------------------

    def capture(self) -> None:
        """Remember every participant's numbers for the question just dealt."""
        g = self._game
        pm = g._powerup_manager
        self._snapshot = _Snapshot(
            game_id=g.game_id,
            round=g.round,
            players={
                p.name: _take(p, PLAYER_FIELDS)
                for p in g._player_registry.players.values()
            },
            teams={
                t.team_id: _take(t, TEAM_FIELDS)
                for t in g._team_registry.all_teams()
            },
            powerups={
                "_inventory": copy.deepcopy(pm._inventory),
                "_double_points_active": copy.deepcopy(pm._double_points_active),
                "_granted_this_game": copy.deepcopy(pm._granted_this_game),
            },
        )

    def invalidate(self) -> None:
        """Forget the snapshot: a detour or a new game moved the scores on."""
        self._snapshot = None

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def can_void(self) -> bool:
        """True while the reveal on screen may still be struck."""
        g = self._game
        if g.phase == GamePhase.ANSWER_REVEAL:
            summary = g._round_summary
            snap = self._snapshot
            return (
                summary is not None
                and not summary.voided
                and snap is not None
                and snap.round == g.round
                and snap.game_id == g.game_id
                and not g.in_lightning_detour
                and not g.in_hot_seat_detour
            )
        if g.phase == GamePhase.HOT_SEAT_REVEAL:
            hs = g.hot_seat
            return (
                hs is not None
                and hs.settled is not None
                and not hs.voided
                and hs.question is not None
            )
        return False

    def question_id(self) -> str | None:
        """The id of the question a strike would hit, or None."""
        g = self._game
        if g.phase == GamePhase.HOT_SEAT_REVEAL:
            hs = g.hot_seat
            return hs.question.id if hs is not None and hs.question else None
        summary = g._round_summary
        return summary.question.id if summary is not None else None

    # ------------------------------------------------------------------
    # The strike
    # ------------------------------------------------------------------

    def void(self) -> str | None:
        """Strike the question on screen. None on success, else an error code."""
        if not self.can_void():
            return VOID_NOT_POSSIBLE
        g = self._game
        if g.phase == GamePhase.HOT_SEAT_REVEAL:
            self._void_hot_seat()
        else:
            self._void_round()
        return None

    def _void_round(self) -> None:
        g = self._game
        snap = self._snapshot
        summary = g._round_summary
        assert snap is not None and summary is not None  # can_void checked

        for name, values in snap.players.items():
            player = g._player_registry.players.get(name)
            if player is not None:
                _put(player, values)
        # A player who joined after the question was dealt was never scored
        # on it, except for a reaction bonus. Their round is zeroed so the
        # reveal does not print a number that no longer exists.
        for name, player in g._player_registry.players.items():
            if name not in snap.players:
                player.score -= player.round_score
                player.score = max(0, player.score)
                player.round_score = 0
                player.round_score_breakdown = {}
        for team_id, values in snap.teams.items():
            team = g._team_registry.get(team_id)
            if team is not None:
                _put(team, values)

        pm = g._powerup_manager
        pm._inventory = copy.deepcopy(snap.powerups["_inventory"])
        pm._double_points_active = copy.deepcopy(
            snap.powerups["_double_points_active"]
        )
        pm._granted_this_game = copy.deepcopy(snap.powerups["_granted_this_game"])

        # The reveal shows the same question with the new verdict: every row
        # earned nothing, the standings are the ones from before it.
        for result in summary.results:
            row = g._player_registry.players.get(result.player_id)
            result.points_earned = 0
            result.speed_bonus = 0
            result.streak_bonus = 0
            result.difficulty_bonus = 0
            result.double_bonus = 0
            result.milestone_bonus = 0
            result.milestone_streak = 0
            if row is not None:
                result.new_streak = row.streak
                result.new_total = row.score
        if summary.estimate is not None:
            estimate = copy.deepcopy(summary.estimate)
            for guess in estimate.get("guesses") or []:
                if isinstance(guess, dict) and "points" in guess:
                    guess["points"] = 0
            summary.estimate = estimate
        summary.leaderboard = g.get_standings()
        summary.voided = True
        # The memoized reveal message (#414) describes the scored round.
        g.invalidate_round_summary_msg()
        _LOGGER.info("Round %d voided by the host", g.round)

    def _void_hot_seat(self) -> None:
        g = self._game
        hs = g.hot_seat
        assert hs is not None and hs.settled is not None  # can_void checked
        # The settlement never takes more than a score holds (-min(stake,
        # score)), so the delta applied is exactly the delta settled and
        # taking it back restores the score to the point.
        for entrant, delta in hs.settled.items():
            participant = g._participant_by_entrant(entrant)
            if participant is None:
                continue
            participant.score = max(0, participant.score - delta)
        hs.settled = dict.fromkeys(hs.settled, 0)
        hs.voided = True
        _LOGGER.info("Hot Seat question voided by the host")
