"""``set_lobby_settings`` (#1406): the card and a phone-lobby start agree."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game.state import (  # noqa: E402
    GamePhase,
    QuizifyGameState,
)
from custom_components.quizify.server.connection import ConnectionManager  # noqa: E402
from custom_components.quizify.server.serializers import (  # noqa: E402
    serialize_state_snapshot,
)
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)

pytestmark = pytest.mark.asyncio


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path

    async def run_in_executor(self, func, *args):  # noqa: ANN001, ANN002
        return func(*args)

    def create_background_task(self, coro, name):
        return self.create_task(coro)

    def create_task(self, coro):  # noqa: ANN001
        return asyncio.ensure_future(coro)


def _ws() -> MagicMock:
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    ws.close = AsyncMock()
    return ws


def _setup(tmp_path):  # noqa: ANN001
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    runtime = _Runtime(tmp_path)
    h = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: gs)
    h._conn = ConnectionManager(runtime, lambda: gs)
    h._conn.broadcast = AsyncMock()
    h.START_REDIRECT_GRACE = 0.0
    return gs, h


async def test_pushed_packs_reach_a_phone_lobby_start(tmp_path) -> None:  # noqa: ANN001
    gs, h = _setup(tmp_path)
    gs.start_game(
        num_rounds=5, language="en", difficulty="easy", category="animals-nature"
    )
    gs.reset_to_lobby()

    await h.handle_set_lobby_settings(
        _ws(),
        {
            "category": ["geography-en", "science-en"],
            "difficulty": "hard",
            "num_rounds": 7,
        },
        gs,
    )

    snap = serialize_state_snapshot(gs)
    assert snap["next_game_packs"] == ["geography-en", "science-en"]
    assert snap["difficulty"] == "hard"
    await h.handle_start_game(_ws(), {}, gs)
    assert gs.total_rounds == 7
    assert gs.last_settings["categories"] == ["geography-en", "science-en"]
    h.cancel_round_tasks()


async def test_mixed_and_single_pick_and_clamping(tmp_path) -> None:  # noqa: ANN001
    gs, h = _setup(tmp_path)
    gs.start_game(num_rounds=5, language="en", category="science-en")
    gs.reset_to_lobby()
    await h.handle_set_lobby_settings(_ws(), {"category": None, "num_rounds": 999}, gs)
    assert serialize_state_snapshot(gs)["next_game_packs"] == []
    assert gs.last_settings["num_rounds"] == 50
    await h.handle_set_lobby_settings(_ws(), {"category": "science-en"}, gs)
    assert serialize_state_snapshot(gs)["next_game_packs"] == ["science-en"]
    # Keys the form did not carry stay as they were.
    assert gs.last_settings["num_rounds"] == 50


async def test_ignored_without_previous_game_or_outside_lobby(tmp_path) -> None:  # noqa: ANN001
    gs, h = _setup(tmp_path)
    await h.handle_set_lobby_settings(_ws(), {"category": "science-en"}, gs)
    assert gs.last_settings is None

    gs.start_game(num_rounds=5, language="en", category="animals-nature")
    assert gs.phase == GamePhase.LOBBY
    gs.start_next_question()
    assert gs.phase != GamePhase.LOBBY
    await h.handle_set_lobby_settings(_ws(), {"category": "science-en"}, gs)
    assert gs.last_settings["category"] == "animals-nature"


async def test_lobby_snapshot_shows_pushed_question_count_1409(tmp_path) -> None:  # noqa: ANN001
    gs, h = _setup(tmp_path)
    gs.start_game(num_rounds=5, language="en", difficulty="easy", category="science-en")
    gs.reset_to_lobby()
    assert serialize_state_snapshot(gs)["total_rounds"] == 5

    await h.handle_set_lobby_settings(_ws(), {"num_rounds": 10}, gs)
    assert serialize_state_snapshot(gs)["total_rounds"] == 10

    await h.handle_start_game(_ws(), {}, gs)
    assert gs.total_rounds == 10
    assert serialize_state_snapshot(gs)["total_rounds"] == 10
    h.cancel_round_tasks()
