"""EndGameController — end of game, history and analytics (#255, #222, #1344).

Extracted from ``QuizifyGameState`` (issue #1344, god-object split). The
finale (podium, superlatives, idempotency cache), the stats / analytics /
question-history writes that happen in ``end_game`` (#588) and the history
load/flush used to live in the game state.

``QuizifyGameState.end_game``, ``async_load_history``, ``_flush_history`` and
``_record_analytics`` stay as thin delegates, so callers and tests are
unchanged. Method bodies are moved verbatim, with ``self`` of the game
spelled ``g``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from .highlights import compute_superlatives
from .phase_controller import GamePhase
from .scoring import calculate_podium

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import QuizifyGameState

# Same logger name as before the move, so a host's ``logger:`` filter for
# ``game.state`` still shows these lines.
_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".state")


class EndGameController:
    """Owns the finale and the end-of-game persistence."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game."""
        self._game = game

    def end_game(self) -> dict[str, Any]:
        """End the game and transition to FINALE.

        Idempotent: re-entry while already in FINALE returns the cached
        finale payload without recomputing the podium/superlatives, firing
        a second ``game_ended`` broadcast, or recording analytics again.
        Two WS code paths (end-of-last-round + explicit end-game) could
        otherwise reach this and double-broadcast the finale + record the
        game twice in analytics. (#255.)
        """
        g = self._game
        if g.phase == GamePhase.FINALE and g._finale_data is not None:
            return g._finale_data

        # #1150: a tap on the last reveal has no later reveal to wait for, and
        # the podium below is frozen for good. The podium itself is the news,
        # so no banner goes with it.
        g._apply_out_of_scoring(announce=False)

        g.phase = GamePhase.FINALE
        g._current_question = None
        g.clear_auto_advance()

        # Cache podium and superlatives once so the state snapshot can reuse
        # them. In team mode the participants are the teams (#365) — the podium
        # and the awards are computed by the same code, one rung up.
        g._collect_team_powerup_stats()
        participants = g.get_ranked_participants()
        g._finale_podium = calculate_podium(participants)
        g._finale_superlatives = compute_superlatives(participants)

        podium = g._finale_podium

        finale_data = {
            "phase": GamePhase.FINALE.value,
            # Domain objects (#747). ``end_game``'s return never reaches a
            # client — it is the idempotency cache — so it holds the standings
            # rather than a second, drift-prone copy of the wire format.
            "leaderboard": g.get_standings(),
            "podium": [
                {"name": p.name, "score": p.score, "rank": i + 1}
                for i, p in enumerate(podium)
            ],
            "total_rounds": g.round,
        }
        g._finale_data = finale_data

        # Record to analytics
        g._record_analytics()

        # Save question history so next game prioritises least-recently-shown.
        # The write is offloaded to an executor thread so end_game never
        # blocks the event loop on disk I/O (issue #222).
        g._flush_history()

        # Persist any per-question stats accumulated this game.
        if g._question_stats is not None:
            # Bind to a local so the narrowed (non-None) type survives into the
            # nested coroutine closure (mypy can't assume the attribute stays
            # non-None across the await).
            question_stats = g._question_stats

            async def _save_qs() -> None:
                try:
                    await question_stats.save_if_dirty()
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Failed to save question stats")

            if g._runtime is not None:
                g._runtime.create_task(_save_qs())
            else:
                asyncio.ensure_future(_save_qs())

        _LOGGER.info("Game ended after %d rounds", g.round)
        g._fire_broadcast("game_ended")

        return finale_data


    async def async_load_history(self) -> None:
        """Load persisted question history off the event loop (#222).

        Called once from ``async_setup_entry`` after construction. The
        blocking ``read_text`` of ``question_history.json`` runs in an
        executor thread. A no-op when no runtime is wired.
        """
        g = self._game
        if g._runtime is None:
            return
        history_path = g._runtime.data_dir / "question_history.json"
        await g._question_bank.load_history_async(history_path, g._runtime)


    def flush_history(self, *, end_of_game: bool = True) -> None:
        """Persist question history without blocking the event loop (#222).

        ``end_of_game=False`` is the mid-game write after a detour (Lightning
        recap, Hot Seat reveal): it persists the history but keeps the
        per-game shown set, which later detours use to avoid repeating a
        question from this game (#1019). Only ``end_game`` clears it.

        When a runtime is available (HA or standalone), the blocking
        ``write_text`` of ``question_history.json`` is offloaded to an
        executor thread via a fire-and-forget task — mirroring how the
        per-question stats are saved in ``end_game``. Without a runtime
        (bare unit tests) it falls back to the synchronous flush so the
        behaviour and the on-disk result are unchanged.
        """
        g = self._game
        bank = g._question_bank
        runtime = g._runtime

        # No runtime, or no running event loop (bare synchronous unit tests):
        # fall back to the synchronous write. The on-disk result is identical;
        # there is no loop to block in that path.
        if end_of_game:
            bank.reset_shown_this_game()

        if runtime is None:
            bank.save_history()
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            bank.save_history()
            return

        # Narrowed (non-None) runtime, bound for the closure below.
        flush_runtime = runtime

        async def _do_flush() -> None:
            try:
                await bank.save_history_async(flush_runtime)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Failed to save question history")

        runtime.create_task(_do_flush())


    def record_analytics(self) -> None:
        """Record game to analytics service if available."""
        g = self._game
        if not g._stats_service or not g.game_id:
            return

        # Bind the narrowed (non-None) values to locals so they survive into
        # the nested coroutine closure below (mypy re-widens g.* across the
        # await boundary).
        stats_service = g._stats_service
        game_id = g.game_id

        duration = int(time.time() - (g._game_start_time or time.time()))
        # Participants, not players (#923). What gets written here is the
        # record of who played and who won: the all-time standings, the
        # evening tally (#612) and the end-screen head-to-head (#613) are all
        # built from it, and the season standing pushed to each phone (#624)
        # comes back out of it. In team mode the entrant is the team, so a
        # per-person map wrote a shadow score into the season table and put
        # "Tonight: Bert 2 wins" under a podium that says team Sofa won.
        # ``get_ranked_participants`` is the same list the podium is drawn
        # from; in solo mode it is exactly ``get_players()``.
        participants = g.get_ranked_participants()
        players = {p.name: p.score for p in participants}
        # Per-participant details feed the all-time rollup (best streak,
        # milestone hits). Keep this map narrow so the analytics module never
        # sees the full domain object — easier to evolve independently.
        player_details = {
            p.name: {
                "best_streak": p.max_streak,
                "streak_milestones_hit": p.streak_milestones_hit,
            }
            for p in participants
        }

        async def _do_record() -> None:
            try:
                await stats_service.record_game(
                    game_id=game_id,
                    category=g.category,
                    difficulty=g.difficulty,
                    num_rounds=g.round,
                    players=players,
                    duration_seconds=duration,
                    started_at=(
                        int(g._game_start_time) if g._game_start_time else None
                    ),
                    player_details=player_details,
                )
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Failed to record analytics")
                return
            # #624: only NOW does the all-time table include the game that just
            # finished. The finale is broadcast long before this — deliberately,
            # so a slow disk never delays the end screen — so a standing sent
            # with the finale would be the one from BEFORE this game and would
            # contradict the podium the player is looking at.
            #
            # Hence a second, later event. A player who has already closed the
            # tab simply never receives it, which is the correct outcome.
            g._fire_broadcast("analytics_recorded")

        if g._runtime is not None:
            g._runtime.create_task(_do_record())
        else:
            asyncio.ensure_future(_do_record())
