"""play_again with an empty pool reports the real error code (#1423)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify.const import (
    ERR_GAME_ALREADY_STARTED,
    ERR_NO_QUESTIONS_REMAINING,
)
from custom_components.quizify.game.state import QuizifyGameState
from custom_components.quizify.server.connection import ConnectionManager
from custom_components.quizify.server.websocket import QuizifyWebSocketHandler


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path

    def create_background_task(self, coro, name):
        return self.create_task(coro)

    def create_task(self, coro):  # noqa: ANN001, ANN201
        return asyncio.ensure_future(coro)


@pytest.mark.asyncio
async def test_play_again_with_an_empty_pool_reports_no_questions(
    tmp_path: Path,
) -> None:
    game = QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")
    runtime = _FakeRuntime(tmp_path)
    handler = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    handler._conn = ConnectionManager(runtime, lambda: game)
    errors: list[str] = []

    async def _send_error(ws, code, message) -> None:  # noqa: ANN001
        errors.append(code)

    handler._conn.send_error = _send_error  # type: ignore[assignment]
    game.add_player("Anna", "c-anna")
    game.start_game(language="en", num_rounds=3)
    game.end_game()
    game.last_settings["category"] = "no-such-pack"
    ws = MagicMock()
    ws.send_json = AsyncMock()

    await handler.handle_play_again(ws, game)

    assert errors == [ERR_NO_QUESTIONS_REMAINING]
    assert ERR_GAME_ALREADY_STARTED not in errors
