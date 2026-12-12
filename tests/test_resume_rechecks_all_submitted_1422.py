"""Resume re-checks ``all_submitted()`` (#1422).

A guest who disconnects while the game is PAUSED never triggers the early
reveal (``maybe_evaluate_after_dropout`` only acts in QUESTION_ACTIVE), and
neither resume path re-tested it, so the room waited out the remaining clock.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify.game.state import GamePhase, QuizifyGameState
from custom_components.quizify.server.connection import ConnectionManager
from custom_components.quizify.server.websocket import QuizifyWebSocketHandler


class _FakeRuntime:
    def create_background_task(self, coro, name):
        return self.create_task(coro)

    def create_task(self, coro):
        import asyncio

        return asyncio.ensure_future(coro)

    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


def _ws() -> MagicMock:
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    return ws


@pytest.fixture
def room(tmp_path: Path):  # noqa: ANN201
    game = QuizifyGameState(runtime=None, entry_id="test")
    runtime = _FakeRuntime(tmp_path)
    handler = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    handler._conn = ConnectionManager(runtime, lambda: game)
    handler._conn.broadcast = AsyncMock()
    handler.start_timer_tick = MagicMock()  # type: ignore[method-assign]
    host_ws = _ws()
    game.add_player("Host", handler._conn.connection_id(host_ws))
    game.get_player("Host").is_admin = True
    game.add_player("Ben", handler._conn.connection_id(_ws()))
    game.start_game(language="en", num_rounds=3, difficulty="easy")
    assert game.start_next_question() is not None
    assert game.phase == GamePhase.QUESTION_ACTIVE
    # The host answered; Ben has not.
    game.submit_answer("Host", 0)
    assert not game.all_submitted()
    return game, handler, host_ws


@pytest.mark.asyncio
async def test_resume_evaluates_when_everyone_left_has_answered(room) -> None:  # noqa: ANN001
    game, handler, _host_ws = room
    assert game.pause("admin_paused")
    # Ben drops while paused: no QUESTION_ACTIVE, so nothing re-checks.
    game.get_player("Ben").connected = False

    assert await handler.admin_action_resume(game) is True

    assert game.phase != GamePhase.QUESTION_ACTIVE, "reveal waited for the timer"


@pytest.mark.asyncio
async def test_resume_keeps_the_round_open_while_someone_has_not_answered(
    room,  # noqa: ANN001
) -> None:
    game, handler, _host_ws = room
    assert game.pause("admin_paused")

    assert await handler.admin_action_resume(game) is True

    assert game.phase == GamePhase.QUESTION_ACTIVE


@pytest.mark.asyncio
async def test_host_auto_resume_evaluates_too(room) -> None:  # noqa: ANN001
    game, handler, _host_ws = room
    token = handler._conn.tokens.issue("Host")
    assert game.pause("admin_disconnected")
    game.get_player("Host").connected = False
    game.get_player("Ben").connected = False
    # Ben is gone; the host had answered and now comes back.
    new_ws = _ws()
    handler._conn.send = AsyncMock()  # type: ignore[method-assign]

    await handler.handle_reconnect(new_ws, {"session_token": token}, game)

    assert game.phase != GamePhase.QUESTION_ACTIVE, "reveal waited for the timer"
