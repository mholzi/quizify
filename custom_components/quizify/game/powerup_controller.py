"""PowerUpController — using a held power-up during a question (#1124, #1344).

Extracted from ``QuizifyGameState`` (issue #1344, god-object split). The
validation of a power-up use (estimate-round and post-submit no-op gates,
target resolution), the consumption of the inventory entry and the side
effects of each type (freeze, time boost, steal) used to live in the game
state. The inventory itself is still ``PowerUpManager`` (``powerups.py``);
dealing a power-up at round start stays in ``QuizifyGameState``.

Like the Wager, Hot Seat and Lightning controllers it holds a reference to
the owning game. ``QuizifyGameState.use_powerup`` stays as a one-line
delegate, so callers and tests are unchanged. Method bodies are moved
verbatim, with ``self`` of the game spelled ``g``.
"""

from __future__ import annotations

import logging
import random
from typing import TYPE_CHECKING

from ..const import ERR_INVALID_ACTION
from .phase_controller import GamePhase
from .powerups import (
    FREEZE_DURATION,
    TIME_BOOST_DURATION,
    PowerUpEffect,
    PowerUpType,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .player import PlayerSession
    from .state import QuizifyGameState

_LOGGER = logging.getLogger(__name__)


def grant_powerup(
    g: QuizifyGameState, player_name: str, powerup: PowerUpType
) -> PlayerSession:
    """Put *powerup* into a player's inventory during a question (#1627).

    The deterministic counterpart of the random round deal, behind the
    ``quizify.grant_powerup`` service. It replaces a held power-up and counts
    as this player's one deal of the game (#340). Raises ``ValueError``, with
    a host-readable reason, whenever the power-up could not be used. The
    caller tells the player's phone.
    """
    question = g._current_question
    if g.phase != GamePhase.QUESTION_ACTIVE or question is None:
        raise ValueError("No question is active right now.")
    if not g._powerups_enabled:
        raise ValueError("Power-ups are switched off for this game.")
    player = g.get_player(player_name)
    if player is None or not player.connected:
        raise ValueError(f"No connected player called {player_name!r}.")
    # The same no-op cases the random deal leaves out (#406, #704).
    if powerup is PowerUpType.STEAL and (g.team_mode or question.is_estimate):
        raise ValueError("Steal does nothing in team mode or on an estimate question.")
    g._powerup_manager.assign_random_powerup(player.name, allowed_types=[powerup])
    return player


class PowerUpController:
    """Owns the rules of using a held power-up."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game."""
        self._game = game

    def use_powerup(
        self, player_id: str, target_id: str | None = None
    ) -> PowerUpEffect | str:
        """Use the player's held power-up.

        Returns PowerUpEffect on success, or error code string.
        """
        g = self._game
        if g.phase != GamePhase.QUESTION_ACTIVE:
            return ERR_INVALID_ACTION

        question = g._current_question
        if question is None:
            return ERR_INVALID_ACTION

        held = g._powerup_manager.get_powerup(player_id)

        # Estimate-round no-op gate (#406). On estimate rounds the scoring path
        # (_evaluate_estimate_round) applies points later at reveal, never reads
        # is_double_points_active, and the question carries no MC answers. So
        # STEAL reads a still-zero target.round_score (steals 0), DOUBLE_POINTS
        # is silently ignored, and JOKER has an empty question.answers to prune —
        # all three would burn the once-per-game power-up for nothing. Reject
        # them so the inventory survives for a later MC round. FREEZE/TIME_BOOST
        # are pure timer effects that behave identically on estimate rounds and
        # stay usable.
        if question.is_estimate and held in (
            PowerUpType.JOKER,
            PowerUpType.DOUBLE_POINTS,
            PowerUpType.STEAL,
        ):
            return ERR_INVALID_ACTION

        # Post-submit no-op gate. Joker/Double/TimeBoost only help BEFORE
        # the source locks in their answer — activating them afterward
        # consumes the power-up for nothing (live-test feedback). Reject
        # early so the inventory survives for a future round.
        source_player = g._player_registry.get_player(player_id)
        if held in (
            PowerUpType.JOKER,
            PowerUpType.DOUBLE_POINTS,
            PowerUpType.TIME_BOOST,
        ) and source_player and source_player.submitted:
            return ERR_INVALID_ACTION

        target_id, target_ok = self._resolve_powerup_target(player_id, target_id, held)
        if not target_ok:
            return ERR_INVALID_ACTION

        # Determine wrong answer indices for joker
        wrong_indices = [
            i for i, a in enumerate(question.answers) if not a.correct
        ]

        effect = g._powerup_manager.use_powerup(
            player_id=player_id,
            target_id=target_id,
            wrong_answer_indices=wrong_indices,
        )

        if effect is None:
            return ERR_INVALID_ACTION

        if self._apply_powerup_effect(effect, player_id, target_id) is not None:
            return ERR_INVALID_ACTION

        _LOGGER.info(
            "Power-up %s used by %s (target: %s)",
            effect.type.value,
            player_id,
            target_id,
        )

        return effect

    def _resolve_powerup_target(
        self, player_id: str, target_id: str | None, held: PowerUpType | None
    ) -> tuple[str | None, bool]:
        """Validate/choose the target for ``held`` (from use_powerup, #1124).

        Returns ``(target_id, ok)``; ``ok`` False means "reject with
        ERR_INVALID_ACTION" and nothing has been consumed.
        """
        g = self._game
        # Resolve target for opponent-targeted power-ups BEFORE consuming
        # inventory. The player UI passes an explicit target via picker, but
        # we also accept null and pick a random active opponent (safety net
        # for older clients / single-tap flow). If no opponent is connected
        # at all, reject so the power-up stays in the inventory instead of
        # silently no-op'ing.
        if held in (PowerUpType.FREEZE, PowerUpType.STEAL):
            target_player = (
                g._player_registry.get_player(target_id) if target_id else None
            )
            # #952: in team mode a teammate is not an opponent. Freezing one
            # locks out your own team's answer.
            own_team = (
                g._team_registry.get_by_member(player_id)
                if g.team_mode
                else None
            )
            teammates = set(own_team.members) if own_team is not None else set()
            if target_id and target_id in teammates:
                return None, False
            if (
                not target_id
                or target_id == player_id
                or not target_player
                or not target_player.is_active
            ):
                # FREEZE: skip already-submitted players so the pause is actually
                # useful (freezing a locked-in opponent burns the power-up).
                # STEAL: the opposite — only a SUBMITTED target has a round_score
                # worth stealing; an unsubmitted target yields 0 stolen points
                # and burns the power-up for nothing (#254). So require submitted.
                opponents = [
                    name
                    for name, p in g._player_registry.players.items()
                    if name != player_id and p.is_active
                    and name not in teammates
                    and (held != PowerUpType.FREEZE or not p.submitted)
                    and (held != PowerUpType.STEAL or p.submitted)
                ]
                if not opponents:
                    return None, False
                target_id = random.choice(opponents)

        # Explicit-target submitted-check (random fallback already filters above).
        # FREEZE rejects submitted targets; STEAL rejects un-submitted targets.
        if target_id:
            target_check = g._player_registry.get_player(target_id)
            if held == PowerUpType.FREEZE and target_check and target_check.submitted:
                return None, False
            if (
                held == PowerUpType.STEAL
                and target_check
                and not target_check.submitted
            ):
                return None, False

        return target_id, True

    def _apply_powerup_effect(
        self, effect: PowerUpEffect, player_id: str, target_id: str | None
    ) -> str | None:
        """Apply a consumed power-up's side effects (from use_powerup, #1124).

        Returns ``ERR_INVALID_ACTION`` if a STEAL target vanished, else None.
        """
        g = self._game
        # Count every successful power-up use for the finale "POWER-UPS GENUTZT"
        # stat. Done here (not per type below) so all four types contribute.
        source_player = g._player_registry.get_player(player_id)
        if source_player:
            source_player.powerups_used += 1

        # Apply side-effects
        if effect.type == PowerUpType.FREEZE and target_id:
            player = g._player_registry.get_player(player_id)
            if player:
                player.freezes_used += 1
            target_timer = g._timers.get(target_id)
            if target_timer:
                # Lockout, not a pause (#300): the target can't submit for the
                # freeze window, but their clock keeps running and the frozen
                # seconds count as elapsed (no speed-bonus refund).
                target_timer.freeze(FREEZE_DURATION)

        elif effect.type == PowerUpType.TIME_BOOST:
            own_timer = g._timers.get(player_id)
            if own_timer:
                own_timer.add_time(TIME_BOOST_DURATION)

        elif effect.type == PowerUpType.STEAL and target_id:
            # Steal half of target's current round score (applied at reveal).
            # The target was validated as an active opponent just above and
            # use_powerup is synchronous, so this re-fetch normally succeeds —
            # but make the invariant explicit: if the target is somehow gone,
            # return an error rather than broadcasting a hollow STEAL effect
            # (0 stolen points) that animates a steal that didn't happen (#167).
            target_player = g._player_registry.get_player(target_id)
            source_player = g._player_registry.get_player(player_id)
            if not target_player or not source_player:
                return ERR_INVALID_ACTION
            # Clamp the target's round_score at 0 before halving: on the final
            # round a wrong answer with a wager can drive round_score negative,
            # and a negative // 2 would invert the steal (target gains, source
            # loses). Treat a non-positive target round_score as nothing to
            # steal (#289).
            stolen = max(0, target_player.round_score) // 2
            # Subtract instead of clamping to 0: `stolen` is already bounded by
            # max(0, round_score) // 2, so the subtraction can never drive a
            # positive round_score below 0, and a negative round_score (wrong
            # final-round wager) yields stolen == 0, making this a true no-op.
            # The old `max(0, round_score - stolen)` rewrote a negative
            # round_score to 0 while stealing nothing, so at reveal
            # _do_evaluate_round reported points_earned == 0 and history logged
            # 0 even though the total had already dropped by the wager
            # (reveal/history desync, #484).
            target_player.round_score -= stolen
            target_player.score = max(0, target_player.score - stolen)
            source_player.round_score += stolen
            # Clamp the source total at 0 so a steal can never leave a player
            # with a permanently negative score (#289).
            source_player.score = max(0, source_player.score + stolen)
            effect.stolen_points = stolen

        return None
