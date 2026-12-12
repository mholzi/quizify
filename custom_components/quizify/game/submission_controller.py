"""SubmissionController — taking and scoring a player's answer (#1449).

Extracted from ``QuizifyGameState`` (issue #1449, god-object split). The
submit path for multiple-choice taps and estimate guesses — the guard, the
team-answer diversion, the arithmetic hand-off to ``ScoringEngine`` and the
booking onto the player — used to live in the game state.

``QuizifyGameState.submit_answer`` and ``submit_guess`` stay as thin
delegates, so callers and tests are unchanged. Method bodies are moved
verbatim, with ``self`` of the game spelled ``g``.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from ..const import (
    ERR_ALREADY_SUBMITTED,
    ERR_FROZEN,
    ERR_GAME_NOT_STARTED,
    ERR_INVALID_ACTION,
    ERR_NOT_IN_GAME,
    ERR_ROUND_EXPIRED,
    ERR_TEAM_LOCKED,
)
from .phase_controller import GamePhase
from .team import ANSWER_CHANGE_LOCK_SECONDS
from .types import Difficulty

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .player import PlayerSession
    from .questions import Question
    from .scoring_engine import ScoreComputation
    from .state import AnswerResult, QuizifyGameState, TeamAnswerAck
    from .timer import QuestionTimer

# Same logger name as before the move, so a host's ``logger:`` filter for
# ``game.state`` still shows the submit lines.
_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".state")


def keeps_own_score(game: QuizifyGameState, player_name: str) -> bool:
    """Whether this player's points land in a row of their own (#923).

    The inverse question of ``get_ranked_participants``: True for everybody in
    solo mode and for the guest who joined no team; False for a team member,
    whose points belong to the team.
    """
    if not game.team_mode:
        return True
    return game.team_registry.get_by_member(player_name) is None


class SubmissionController:
    """Owns the answer/guess submit path."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game."""
        self._game = game

    def submit_answer(
        self,
        player_id: str,
        answer_index: int,
        *,
        elapsed_override: float | None = None,
        _settling_team: bool = False,
        _team_wager: int | None = None,
        _team_bank: int | None = None,
    ) -> AnswerResult | TeamAnswerAck | str:
        """Submit a player's answer for the current round.

        Returns AnswerResult on success, or an error code string.

        ``_settling_team`` is the one internal caller (#365): when a round
        closes, the team's standing answer is scored through this same path on
        behalf of the member who set it, with ``elapsed_override`` carrying the
        time of that member's *last* tap. The round clock has expired by then,
        so the phase, expiry and freeze guards below are skipped for that call
        — they exist to police live taps, and this is the settlement.

        ``_team_wager`` / ``_team_bank`` ride along for the same reason
        ``player.streak`` is lent below (#804): on the final round the bet
        belongs to the team and is staked against the team's score, not
        against the carrier's shadow total. Passing them in keeps
        ``ScoringEngine`` ignorant of teams — it is handed the bet and the
        bank, and never asks whose they are.

        The work is split into steps (#1108): ``_guard_submission`` refuses
        taps that may not count (``_set_team_answer`` diverts a team member's
        tap), ``_score_submission`` judges the answer and runs the arithmetic,
        and ``_apply_submission`` books the result onto the player.
        """
        g = self._game
        guarded = self._guard_submission(player_id, _settling_team)
        if isinstance(guarded, str):
            return guarded
        player, timer = guarded

        if not _settling_team:
            team_ack = self._set_team_answer(player, answer_index)
            if team_ack is not None:
                return team_ack

        # Record submission
        elapsed = (
            elapsed_override
            if elapsed_override is not None
            else (timer.get_elapsed() if timer else 0.0)
        )
        player.submit_answer(answer_index, time.time())
        player.last_elapsed = elapsed

        # Score immediately
        question = g.get_current_question()
        if question is None:
            return ERR_GAME_NOT_STARTED

        correct, diff_enum, computation = self._score_submission(
            player_id,
            player,
            question,
            answer_index,
            elapsed,
            settling_team=_settling_team,
            team_wager=_team_wager,
            team_bank=_team_bank,
        )
        result = self._apply_submission(
            player_id, player, correct, diff_enum, computation
        )

        # Check if all players have submitted → auto-evaluate.
        # Route through the guarded `evaluate_round()` (not directly to
        # `_do_evaluate_round`) so the `_round_summary is not None` check
        # closes the race with the timer-expiry path. (#143 in code review.)
        #
        # NOT during team settlement (#601). `_settle_team_answers` calls this
        # method once per team while the round is already being evaluated, and
        # `_round_summary` is not set until that evaluation finishes — so the
        # guard inside `evaluate_round()` is still open and the round would
        # re-enter `_do_evaluate_round` from the middle of its own settlement
        # loop. Measured consequence: a team scored twice for one round and
        # its history grew three entries. The settlement caller evaluates the
        # round itself; it never needs this path.
        if not _settling_team and g.player_registry.all_submitted():
            g.evaluate_round()

        return result

    def _guard_submission(
        self, player_id: str, settling_team: bool
    ) -> tuple[PlayerSession, QuestionTimer | None] | str:
        """Refuse a tap that may not count; return the player and their timer.

        Returns an error code string when the submission is refused. The
        phase, expiry and freeze checks police live taps only — the team
        settlement (``settling_team``) runs after the clock has stopped.
        """
        g = self._game
        if not settling_team and g.phase != GamePhase.QUESTION_ACTIVE:
            return ERR_GAME_NOT_STARTED

        player = g.player_registry.get_player(player_id)
        if player is None:
            return ERR_NOT_IN_GAME

        if player.submitted:
            return ERR_ALREADY_SUBMITTED

        timer = g.get_player_timer(player_id)
        if not settling_team and timer and timer.is_expired():
            return ERR_ROUND_EXPIRED

        # Freeze lockout (#300): a frozen target cannot submit until the freeze
        # window expires. The round clock keeps running underneath (the freeze
        # does NOT pause get_remaining), so the lockout costs the target real
        # answer time. Reject the submission while still frozen; once the window
        # passes the player may submit normally (if the timer hasn't expired).
        if not settling_team and timer and timer.is_frozen():
            _LOGGER.debug(
                "Rejecting submit from frozen player %s (%.1fs of freeze left)",
                player_id,
                timer.frozen_remaining(),
            )
            return ERR_FROZEN
        return player, timer

    def _set_team_answer(
        self, player: PlayerSession, answer_index: int
    ) -> TeamAnswerAck | str | None:
        """Set the tapping member's team answer; None when they are solo.

        Team mode (#365): the tap sets the *team's* answer instead of the
        player's. Nobody is marked submitted here — every member may keep
        changing it until the clock stops, and the answer that stands then is
        the one that scores, exactly once, in _do_evaluate_round.
        """
        from .state import (  # noqa: PLC0415 - state imports this module
            TeamAnswerAck,
        )

        g = self._game
        team = g.team_registry.get_by_member(player.name)
        if team is None:
            return None
        if not team.set_answer(answer_index, player.name):
            return ERR_TEAM_LOCKED
        g.notify_state_changed()
        return TeamAnswerAck(
            team_id=team.team_id,
            answer_index=answer_index,
            set_by=player.name,
            lock_seconds=ANSWER_CHANGE_LOCK_SECONDS,
        )

    def _double_points_for(
        self, player_id: str, player: PlayerSession, settling_team: bool
    ) -> bool:
        """Whether DOUBLE_POINTS applies to this submission."""
        g = self._game
        double_active = g.powerup_manager.is_double_points_active(player_id)
        if settling_team and not double_active:
            # Team mode (#704): the carrier is whoever's tap stands at the
            # buzzer, which is rarely the member who spent DOUBLE_POINTS. The
            # activator's power-up was consumed and nothing doubled — no badge,
            # no effect. The team answers as one, so it scores as one: the
            # multiplier applies when ANY member of the carrier's team has it
            # active this round.
            carrier_team = g.team_registry.get_by_member(player.name)
            if carrier_team is not None:
                double_active = any(
                    g.powerup_manager.is_double_points_active(member)
                    for member in carrier_team.members
                )
        return double_active

    def _score_submission(
        self,
        player_id: str,
        player: PlayerSession,
        question: Question,
        answer_index: int,
        elapsed: float,
        *,
        settling_team: bool,
        team_wager: int | None,
        team_bank: int | None,
    ) -> tuple[bool, Difficulty, ScoreComputation]:
        """Judge the answer, advance the streak and compute the points."""
        g = self._game
        correct = g.question_bank.validate_answer(question, answer_index)
        # Cache the result so _do_evaluate_round doesn't need to re-validate
        # (#145 in code-review issues — also closes the `current_answer or -1`
        # bug that misclassified players who picked answer index 0).
        player.last_answer_correct = correct

        try:
            diff_enum = Difficulty(question.difficulty)
        except ValueError:
            diff_enum = Difficulty.MEDIUM

        double_active = self._double_points_for(player_id, player, settling_team)

        if correct:
            player.streak += 1
            player.answer_times.append(elapsed)
        else:
            player.streak = 0

        if player.streak > player.max_streak:
            player.max_streak = player.streak

        # Delegate the pure arithmetic (base/speed/difficulty/streak scoring,
        # the final-round wager override, and the streak-milestone spike) to
        # the stateless ScoringEngine (#184). It mutates nothing; this method
        # keeps ownership of applying the result to the player. `player.streak`
        # was already updated above, and `player.score` is still the pre-round
        # total here — exactly the inputs the wager bets against.
        computation = g.scoring_engine.score_submission(
            correct=correct,
            elapsed=elapsed,
            round_duration=g.round_duration,
            difficulty=diff_enum,
            streak=player.streak,
            double_points_active=double_active,
            is_final_round=g.round == g.total_rounds,
            wager=team_wager if settling_team else player.wager,
            score_before_wager=(
                team_bank
                if settling_team and team_bank is not None
                else player.score
            ),
        )
        return correct, diff_enum, computation

    def _apply_submission(
        self,
        player_id: str,
        player: PlayerSession,
        correct: bool,
        diff_enum: Difficulty,
        computation: ScoreComputation,
    ) -> AnswerResult:
        """Book a scored submission onto the player and build its result."""
        from .state import AnswerResult  # noqa: PLC0415 - state imports this module

        g = self._game
        points = computation.points
        milestone_bonus = computation.milestone_bonus

        # Tally the milestone hit (engine already folded the bonus into points).
        if milestone_bonus:
            player.round_milestone_bonus = milestone_bonus
            player.round_milestone_streak = player.streak
            player.streak_milestones_hit += 1

        # #450: accumulate, don't assign. A STEAL (or reaction bonus) can land
        # BEFORE the source submits, adding to round_score while round_score was
        # zeroed by reset_round at round start. A plain `= points` here wiped
        # those pre-submit deltas from round_score even though `score` kept
        # them, so the reveal breakdown, round_scores history, the Top Score
        # superlative, and a later STEAL against this player (which halves
        # round_score) all under-counted. `+= points` folds this round's earned
        # points on top of any pre-submit steal/bonus delta. Submit is guarded
        # by the `player.submitted` early-return above, so this runs exactly
        # once per round — no double-count. (The estimate path can't hit this:
        # STEAL is rejected on estimate rounds, #406.)
        player.round_score += points
        player.round_score_breakdown = computation.breakdown
        # The running total is the *participant's* (#923). A team member's
        # points are booked onto the team by ``_credit_team_round`` a few
        # frames later; adding them here as well kept a second, per-person
        # ledger that no screen shows and that reads 0 for every member except
        # whoever carried this round. Analytics, the ``leader`` sensor and
        # ``quizify_winner_decided`` all used to read that ledger and so
        # contradicted the podium beside them. ``round_score`` above is a
        # different thing and stays: it is what the carrier hands back to
        # ``_credit_team_round``, and the reveal reports it as this round's
        # points. Solo mode and the player who joined no team are unaffected —
        # they are their own participant.
        if keeps_own_score(g, player.name):
            player.score += points
            if player.score < 0:
                player.score = 0

        # Track hard question score
        if correct and diff_enum == Difficulty.HARD:
            player.hard_score += points

        return AnswerResult(
            player_id=player_id,
            correct=correct,
            points_earned=points,
            new_streak=player.streak,
            new_total=player.score,
            speed_bonus=computation.speed_bonus,
            # #1075: the figure the phone prints, milestone included — the
            # reveal copies this over its own row (player-core.js), so it has
            # to match the breakdown dict.
            streak_bonus=computation.shown_streak_bonus,
            difficulty_multiplier=computation.difficulty_multiplier,
            difficulty_bonus=computation.difficulty_bonus,
            double_bonus=computation.double_bonus,
            milestone_bonus=milestone_bonus,
            milestone_streak=player.streak if milestone_bonus else 0,
        )

    def submit_guess(self, player_id: str, guess: float) -> str | None:
        """Submit a player's numeric guess for an estimate round (#275).

        Parallel to ``submit_answer`` but for ``type == "estimate"`` questions:
        there is no per-answer correctness or immediate scoring — closeness is
        ranked across all players at round evaluation. The guess is clamped to
        the question's [min, max] range, recorded on the player, and the player
        is marked submitted. Returns an error-code string on failure, or None on
        success. The round auto-evaluates once everyone has submitted, same as
        the MC path.
        """
        g = self._game
        if g.phase != GamePhase.QUESTION_ACTIVE:
            return ERR_GAME_NOT_STARTED

        player = g.player_registry.get_player(player_id)
        if player is None:
            return ERR_NOT_IN_GAME

        if player.submitted:
            return ERR_ALREADY_SUBMITTED

        timer = g.get_player_timer(player_id)
        if timer and timer.is_expired():
            return ERR_ROUND_EXPIRED
        if timer and timer.is_frozen():
            return ERR_FROZEN

        question = g.get_current_question()
        if question is None:
            return ERR_GAME_NOT_STARTED
        if not question.is_estimate:
            # Wrong message for the question type — reject so a client bug
            # can't silently mis-submit an MC round as a guess.
            return ERR_INVALID_ACTION

        # Clamp the guess into the valid range (defence-in-depth; the slider
        # already constrains it client-side).
        q_min = question.estimate_min if question.estimate_min is not None else guess
        q_max = question.estimate_max if question.estimate_max is not None else guess
        clamped = max(q_min, min(q_max, float(guess)))

        # Team mode (#602): the guess belongs to the *team*, exactly as a tap
        # does on a multiple-choice round. Nobody is marked submitted here —
        # every member may keep re-guessing until the clock stops, and the
        # number standing then is the one that scores, once, in
        # `_settle_team_guesses`. Before this, estimate rounds ignored teams
        # completely: the points landed on the member's individual score,
        # which is invisible in team mode, and the team finished on zero.
        team = g.team_registry.get_by_member(player.name)
        if team is not None:
            if not team.set_guess(clamped, player.name):
                return ERR_TEAM_LOCKED
            g.notify_state_changed()
            return None

        elapsed = timer.get_elapsed() if timer else 0.0
        player.current_guess = clamped
        player.submitted = True
        player.last_elapsed = elapsed

        # `state.all_submitted()`, not the registry directly (#602): the public
        # accessor is the one that knows a team round always runs to the clock.
        # Reaching past it ended estimate rounds on the first guess from each
        # member, so the "the answer standing at the buzzer counts" rule did
        # not apply to estimates either.
        if g.all_submitted():
            g.evaluate_round()

        return None

