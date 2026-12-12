"""A bare ``start_game`` from the phone lobby must not run the factory game (#1329).

The host's phone lobby sends ``start_game`` with ``{}``. Every field used to be
read with a factory default, so an English, Spanish or French evening continued
as a German mixed 10-question game. Omitted fields now resolve the way the HA
service path does (last settings, then the lobby's language/difficulty); fields
the payload carries (the host page sends all of them) keep winning.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game.state import (  # noqa: E402
    GamePhase,
    QuizifyGameState,
)
from custom_components.quizify.server.connection import (  # noqa: E402
    ConnectionManager,
)
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)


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


def _game(tmp_path: Path) -> QuizifyGameState:
    return QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")


def _handler(gs: QuizifyGameState, tmp_path: Path) -> QuizifyWebSocketHandler:
    runtime = _Runtime(tmp_path)
    h = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: gs)
    h._conn = ConnectionManager(runtime, lambda: gs)
    h._conn.broadcast = AsyncMock()
    h.START_REDIRECT_GRACE = 0.0
    return h


async def test_empty_payload_uses_last_settings(tmp_path) -> None:  # noqa: ANN001
    gs = _game(tmp_path)
    gs.start_game(num_rounds=4, language="en", lightning_enabled=False)
    gs.reset_to_lobby()
    handler = _handler(gs, tmp_path)

    await handler.handle_start_game(_ws(), {}, gs)

    assert gs.phase != GamePhase.LOBBY
    assert gs.language == "en"
    assert gs.total_rounds == 4
    assert gs.last_settings["lightning_enabled"] is False
    handler.cancel_round_tasks()


async def test_empty_payload_uses_lobby_language(tmp_path) -> None:  # noqa: ANN001
    gs = _game(tmp_path)
    handler = _handler(gs, tmp_path)
    await handler.handle_set_language(_ws(), {"language": "es"}, gs)
    assert gs.last_settings is None

    await handler.handle_start_game(_ws(), {}, gs)

    assert gs.language == "es"
    assert gs.total_rounds == 10
    handler.cancel_round_tasks()


async def test_full_payload_beats_last_settings_and_lobby(tmp_path) -> None:  # noqa: ANN001
    gs = _game(tmp_path)
    gs.start_game(num_rounds=4, language="en", lightning_enabled=False)
    gs.reset_to_lobby()
    handler = _handler(gs, tmp_path)
    await handler.handle_set_language(_ws(), {"language": "fr"}, gs)

    await handler.handle_start_game(
        _ws(),
        {
            "category": None,
            "difficulty": None,
            "num_rounds": 7,
            "language": "de",
            "timer_duration": None,
            "lightning_enabled": True,
            "hot_seat_enabled": True,
            "powerups_enabled": True,
            "wager_enabled": True,
            "auto_advance": 0,
        },
        gs,
    )

    assert gs.language == "de"
    assert gs.total_rounds == 7
    assert gs.last_settings["lightning_enabled"] is True
    assert gs.last_settings["difficulty"] is None
    handler.cancel_round_tasks()


async def test_fresh_lobby_empty_payload_is_the_factory_game(tmp_path) -> None:  # noqa: ANN001
    """Nothing set anywhere: unchanged — German, 10 rounds, mixed difficulty."""
    gs = _game(tmp_path)
    handler = _handler(gs, tmp_path)

    await handler.handle_start_game(_ws(), {}, gs)

    assert gs.language == "de"
    assert gs.total_rounds == 10
    assert gs.last_settings["difficulty"] is None
    handler.cancel_round_tasks()


async def test_lobby_label_matches_the_start_that_follows_1365(tmp_path) -> None:  # noqa: ANN001
    """The lobby snapshot shows what a bare start will run, not the stale pick.

    After an Easy game the host page reconnects and pushes its default
    (Medium); the phone lobby label read Medium while the start replayed Easy.
    """
    from custom_components.quizify.server.serializers import serialize_state_snapshot

    gs = _game(tmp_path)
    gs.start_game(num_rounds=5, language="en", difficulty="easy")
    gs.reset_to_lobby()
    handler = _handler(gs, tmp_path)
    await handler.handle_set_difficulty(_ws(), {"difficulty": "medium"}, gs)

    assert gs.phase == GamePhase.LOBBY
    assert serialize_state_snapshot(gs)["difficulty"] == "easy"

    await handler.handle_start_game(_ws(), {}, gs)
    assert gs.difficulty == "easy"
    handler.cancel_round_tasks()


async def test_last_settings_beat_a_lobby_pick_and_label_agrees_1365(tmp_path) -> None:  # noqa: ANN001
    from custom_components.quizify.server.serializers import serialize_state_snapshot

    gs = _game(tmp_path)
    gs.start_game(num_rounds=5, language="en", difficulty="easy")
    gs.reset_to_lobby()
    handler = _handler(gs, tmp_path)
    await handler.handle_set_difficulty(_ws(), {"difficulty": "hard"}, gs)

    assert serialize_state_snapshot(gs)["difficulty"] == "easy"
    await handler.handle_start_game(_ws(), {}, gs)
    assert gs.difficulty == "easy"
    handler.cancel_round_tasks()


async def test_lobby_snapshot_names_next_start_packs_1395(tmp_path) -> None:  # noqa: ANN001
    """The admin "Next game" card reads the packs from the snapshot (#1395).

    last_settings win for a bare start, so the lobby snapshot must carry the
    last game's packs, not leave the host page to guess "All packs".
    """
    from custom_components.quizify.server.serializers import serialize_state_snapshot

    gs = _game(tmp_path)
    assert serialize_state_snapshot(gs)["next_game_packs"] is None

    gs.start_game(num_rounds=5, language="en", difficulty="easy", category="science-en")
    gs.reset_to_lobby()
    assert serialize_state_snapshot(gs)["next_game_packs"] == ["science-en"]

    handler = _handler(gs, tmp_path)
    await handler.handle_start_game(_ws(), {}, gs)
    assert gs.category == "science-en"
    handler.cancel_round_tasks()

    gs.reset_to_lobby()
    gs.start_game(num_rounds=5, language="en")
    gs.reset_to_lobby()
    assert serialize_state_snapshot(gs)["next_game_packs"] == []
