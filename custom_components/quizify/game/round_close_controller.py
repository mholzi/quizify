"""RoundCloseController — evaluating and closing a round (#810, #1344).

Extracted from ``QuizifyGameState`` (issue #1344, god-object split). The
per-player timeout/correctness pass of a multiple-choice round and the tail
every round evaluator shares (summary, phase transition, calibrator feed,
question stats, broadcast) used to live in the game state.

``QuizifyGameState._do_evaluate_round`` and ``_close_round`` stay as thin
delegates, so callers and tests are unchanged. Method bodies are moved
verbatim, with ``self`` of the game spelled ``g``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from .phase_controller import GamePhase
from .questions import Answer, Question

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import QuizifyGameState, RoundSummary

# Same logger name as before the move, so a host's ``logger:`` filter for
# ``game.state`` still shows the round-close lines.
_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".state")


class RoundCloseController:
    """Owns round evaluation and the shared close-out tail."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game."""
        self._game = game

    def do_evaluate_round(self) -> RoundSummary:
        """Internal: evaluate the round, build summary, transition to ANSWER_REVEAL."""
        g = self._game
        question = g._current_question
        if question is None:
            # Hard invariant: this method is only called when a round is
            # active. If the question is gone, the caller violated the
            # state machine. Raise so the bug is visible instead of
            # silently returning None and crashing downstream. (#144.)
            raise RuntimeError(
                "_do_evaluate_round called with no active question"
            )

        # Estimate rounds (#275) are scored by closeness across all players,
        # not per-answer correctness, so they short-circuit the MC
        # correctness/scoring path below. Both paths end in ``_close_round``,
        # which owns the summary, the phase transition, the calibrator feed,
        # the stats and the broadcast (#810).
        if question.is_estimate:
            return g._evaluate_estimate_round(question)

        # Team mode (#365): settle each team's standing answer before the
        # per-player pass below reads `submitted`. Exactly one member is scored
        # per team — the one whose tap stands — so the team earns one score per
        # round, which is what "a team behaves like a single player" means.
        if g.team_mode:
            g._settle_team_answers()

        correct_answer = g._question_bank.get_correct_answer(question)

        # Build per-player correctness from cached `last_answer_correct`
        # set during submit_answer (#145). No second validate_answer call,
        # and no `current_answer or -1` bug that misclassified answer
        # index 0 as a timeout.
        player_correct: dict[str, bool] = {}
        for player in g._player_registry.players.values():
            if not player.submitted:
                # Timeout: the player never submitted this round, so they score
                # 0 for it and their streak breaks.
                #
                # On the FINAL round the wager is resolved anyway, as a loss
                # (#653). This reverses #301, where a timeout left the stake
                # untouched so a sleeping phone cost nothing. The Hot Seat
                # auction (#616) cannot inherit that rule — there the stake buys
                # the right to answer alone, so sitting the question out would
                # mean taking the round for free — and two settlement rules side
                # by side would be worse than either. Both are strict now.
                player.streak = 0
                g._wager_controller.settle_timeout(player)
                player.record_round_result("timeout")
                # Record round_score, not a literal 0 (#472). For a genuine
                # timeout this is 0 (reset_round zeroed it and the player never
                # submitted), but a pre-submit STEAL can have folded points into
                # this player's round_score before they timed out. The reveal's
                # AnswerResult below already reports points_earned=round_score,
                # so the round_scores history and Top-Score aggregation must
                # match — appending 0 here under-counted that stolen amount.
                player.round_scores.append(player.round_score)
                player_correct[player.name] = False
            else:
                is_correct = player.last_answer_correct
                player_correct[player.name] = is_correct
                player.record_round_result("correct" if is_correct else "wrong")
                player.round_scores.append(player.round_score)
            # Count this round toward the player's "rounds played" tally
            # regardless of timeout/answer — what matters for the late-joiner
            # average is that they've experienced a scored round.
            player.rounds_played += 1

        return g._close_round(question, correct_answer, player_correct)

    def close_round(
        self,
        question: Question,
        correct_answer: Answer,
        correctness: dict[str, bool],
        *,
        estimate: dict[str, Any] | None = None,
        calibration_correctness: dict[str, bool] | None = None,
    ) -> RoundSummary:
        """The tail every round evaluator shares (#810).

        Both evaluators used to carry their own copy of this sequence, and the
        copies had drifted: the estimate path never fed the ``GroupCalibrator``,
        so since #566 (every pack carries estimate questions) an auto-mode room
        contributed no signal on those rounds at all. One helper, two callers,
        no second chance to drift.

        Each caller does its own scoring and hands over:

        * ``correctness`` — participant name -> did they get it right. Drives
          the per-player ``AnswerResult`` the reveal renders and the
          per-question stats. For estimate rounds this is the exact-hit test,
          unchanged.
        * ``calibration_correctness`` — the same shape, but for the
          auto-difficulty signal, defaulting to ``correctness``. The estimate
          path passes a *different* dict on purpose; see
          ``estimate_within_calibration_band``.
        * ``estimate`` — the number-line reveal block, MC rounds pass None.
        """
        from .state import (  # noqa: PLC0415 - state imports this module
            AnswerResult,
        )
        from .state import (
            RoundSummary as _RoundSummary,
        )

        g = self._game
        if calibration_correctness is None:
            calibration_correctness = correctness

        # Build per-player results (connected only).
        results: list[AnswerResult] = []
        for player in g._player_registry.players.values():
            if not player.connected:
                continue
            results.append(
                AnswerResult(
                    player_id=player.name,
                    correct=correctness.get(player.name, False),
                    points_earned=player.round_score,
                    new_streak=player.streak,
                    new_total=player.score,
                    # #1335: the TV's streak chip reads these off the summary.
                    milestone_bonus=player.round_milestone_bonus,
                    milestone_streak=player.round_milestone_streak,
                )
            )

        # #1150: the normal reveal is where the host's call reaches the room,
        # before the standings below are built from the ranking.
        g._tally_missed_round()
        g._apply_out_of_scoring(announce=True)

        leaderboard = g.get_standings()

        g._round_summary = _RoundSummary(
            question=question,
            correct_answer=correct_answer,
            fun_fact=question.fun_fact,
            results=results,
            leaderboard=leaderboard,
            estimate=estimate,
        )

        g.phase = GamePhase.ANSWER_REVEAL

        # Feed the group-level difficulty calibrator (#40). Signal = the share
        # of *participating* players who answered correctly. Then advance the
        # target for the next round. No-op when not in "auto" mode. Rounds with
        # zero participants carry no signal (the calibrator ignores total<=0).
        #
        # #302: base the signal on players who actually SUBMITTED, not merely
        # connected. Counting every connected-but-idle tab (late joiners, AFK
        # phones) as wrong dragged the difficulty easier — the opposite of the
        # intended adaptation, and inconsistent with question_stats.record_round
        # below, which deliberately excludes timeouts.
        if g._calibrator is not None:
            participants = [
                p for p in g._player_registry.players.values() if p.submitted
            ]
            total = len(participants)
            correct = sum(
                1
                for p in participants
                if calibration_correctness.get(p.name, False)
            )
            g._calibrator.record_round(correct=correct, total=total)
            new_target = g._calibrator.next_target()
            _LOGGER.debug(
                "Auto-difficulty: round %d group %d/%d correct, "
                "avg=%.2f, next target=%s",
                g.round,
                correct,
                total,
                g._calibrator.average_rate() or 0.0,
                new_target.value,
            )

        # Record this round into the per-question stats. Only count
        # players who actually submitted — timeouts shouldn't blame the
        # question for the player being away. ``last_elapsed`` was
        # captured against the round timer in submit_answer.
        if g._question_stats is not None:
            try:
                submitted_results = [
                    (correctness.get(p.name, False), p.last_elapsed)
                    for p in g._player_registry.players.values()
                    if p.submitted
                ]
                g._question_stats.record_round(question.id, submitted_results)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Failed to record question stats")

        # Clear the late-joiner flag now that this round (the one they
        # joined into) has been evaluated. The flag only exists to keep a
        # mid-round arrival from forcing the full timer on the round they
        # entered — from their *next* round on they're a full participant
        # and must count toward all_submitted(). Without this reset the flag
        # persisted for the rest of the game and late joiners were scored 0
        # (timeout) every round because all_submitted() never waited for
        # them. (#255.)
        for player in g._player_registry.players.values():
            player.joined_late = False

        _LOGGER.info("Round %d evaluated, transitioning to ANSWER_REVEAL", g.round)
        g._fire_broadcast("round_evaluated")

        return g._round_summary
