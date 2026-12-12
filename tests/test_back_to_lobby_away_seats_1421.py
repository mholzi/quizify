"""Next game (back_to_lobby) keeps away seats for good (#1421).

A guest whose phone locked during the finale has a removal task looping; it
used to delete the seat (team member, session token) as soon as the room was
back in the lobby, contradicting ``handle_back_to_lobby``'s docstring.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify.game.state import GamePhase, QuizifyGameState
from custom_components.quizify.server import websocket as ws_mod
from custom_components.quizify.server.connection import ConnectionManager
from custom_components.quizify.server.websocket import QuizifyWebSocketHandler

GRACE = 0.05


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
def room(tmp_path: Path, monkeypatch):  # noqa: ANN201
    monkeypatch.setattr(ws_mod, "LOBBY_DISCONNECT_GRACE_PERIOD", GRACE)
    game = QuizifyGameState(runtime=None, entry_id="test")
    runtime = _FakeRuntime(tmp_path)
    handler = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    handler._conn = ConnectionManager(runtime, lambda: game)
    handler._conn.broadcast = AsyncMock()
    handler._conn.PLAYER_SESSION_GRACE = GRACE
    anna_ws, ben_ws = _ws(), _ws()
    game.add_player("Anna", handler._conn.connection_id(anna_ws))
    game.add_player("Ben", handler._conn.connection_id(ben_ws))
    token = handler._conn.tokens.issue("Anna")
    game.start_game(language="en", num_rounds=3, difficulty="easy")
    game.end_game()
    assert game.phase == GamePhase.FINALE
    return game, handler, anna_ws, ben_ws, token


async def _drop(handler: QuizifyWebSocketHandler, ws) -> None:  # noqa: ANN001
    ws.closed = True
    await handler._handle_disconnect(ws)


@pytest.mark.asyncio
async def test_phone_locked_in_the_finale_keeps_seat_and_token(room) -> None:  # noqa: ANN001
    game, handler, anna_ws, _ben_ws, token = room
    await _drop(handler, anna_ws)  # finale: removal task armed

    await handler.handle_back_to_lobby(_ws(), game)
    await asyncio.sleep(GRACE * 6)

    assert game.get_player("Anna") is not None, "away seat was removed"
    assert handler._conn.tokens.resolve(token) == "Anna"


@pytest.mark.asyncio
async def test_a_seat_that_reconnected_and_drops_again_gets_the_lobby_grace(
    room,  # noqa: ANN001
) -> None:
    game, handler, anna_ws, ben_ws, token = room
    await _drop(handler, anna_ws)
    await handler.handle_back_to_lobby(_ws(), game)
    assert game.get_player("Anna").kept_away

    # Anna comes back on a new socket, then drops in the new lobby.
    anna2 = _ws()
    anna = game.get_player("Anna")
    anna.connected = True
    game.bind_player_connection(anna, handler._conn.connection_id(anna2))
    await _drop(handler, anna2)
    await asyncio.sleep(GRACE * 6)

    assert game.get_player("Anna") is None
    assert handler._conn.tokens.resolve(token) is None
