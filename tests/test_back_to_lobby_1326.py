"""``back_to_lobby`` (#1326): "Next game" keeps every guest seated.

The finale offered ``play_again`` (replays the old settings at once) and
``reset_game`` (closes every socket, clears the roster, wipes the session
tokens). Neither lets the host pick another pack for the same room. The new
admin command returns the room to the lobby with seats, tokens and teams kept.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from tests.admin_sources import ADMIN_SOURCES
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.const import (  # noqa: E402
    ERR_ADMIN_REQUIRED,
    ERR_NOT_FINALE,
    ERROR_FALLBACK_TEXT,
)
from custom_components.quizify.game.state import (  # noqa: E402
    GamePhase,
    QuizifyGameState,
)
from custom_components.quizify.server.connection import ConnectionManager  # noqa: E402
from custom_components.quizify.server.protocol import (  # noqa: E402
    CLIENT_MESSAGE_TYPES,
)
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path

    def create_background_task(self, coro, name):
        return self.create_task(coro)

    def create_task(self, coro):
        return asyncio.ensure_future(coro)

    async def run_in_executor(self, func, *args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, func, *args)


def _ws() -> MagicMock:
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    ws.close = AsyncMock()
    return ws


@pytest.fixture
def game(tmp_path: Path) -> QuizifyGameState:
    return QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")


@pytest.fixture
def handler(game: QuizifyGameState, tmp_path: Path) -> QuizifyWebSocketHandler:
    runtime = _FakeRuntime(tmp_path)
    h = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    h._conn = ConnectionManager(runtime, lambda: game)
    h._get_game_state = lambda: game  # type: ignore[assignment]
    h._conn.broadcast = AsyncMock()  # type: ignore[assignment]
    h._errors = []  # type: ignore[attr-defined]

    async def _send_error(ws, code, message) -> None:
        h._errors.append(code)  # type: ignore[attr-defined]

    h._conn.send_error = _send_error  # type: ignore[assignment]
    return h


def _finished_game(game: QuizifyGameState) -> None:
    game.add_player("Anna", "c-anna")
    game.add_player("Ben", "c-ben")
    game.get_player("Anna").score = 120
    game.get_player("Ben").score = 80
    game.start_game(num_rounds=3)
    game.get_player("Anna").score = 120
    game.end_game()
    assert game.phase == GamePhase.FINALE


def test_the_message_type_is_declared() -> None:
    assert "back_to_lobby" in CLIENT_MESSAGE_TYPES
    assert ERR_NOT_FINALE in ERROR_FALLBACK_TEXT


@pytest.mark.asyncio
async def test_finale_to_lobby_keeps_every_seat_and_session(
    handler: QuizifyWebSocketHandler, game: QuizifyGameState
) -> None:
    _finished_game(game)
    handler._conn.tokens._session_tokens["tok-anna"] = ("Anna", 9e12)
    handler._conn.cleanup = AsyncMock()  # type: ignore[method-assign]

    await handler.handle_back_to_lobby(_ws(), game)

    assert game.phase == GamePhase.LOBBY
    assert sorted(p.name for p in game.get_players()) == ["Anna", "Ben"]
    assert "tok-anna" in handler._conn.tokens._session_tokens
    # Removal timers of seats that went away must survive: no cleanup().
    handler._conn.cleanup.assert_not_called()
    # Nothing stale for the lobby to show.
    assert all(p.score == 0 for p in game.get_players())
    # Everyone gets the lobby snapshot; nobody gets the reset signal.
    (frame,), _ = handler._conn.broadcast.await_args
    assert frame["type"] == "game_state"
    assert frame["phase"] == "LOBBY"
    assert {"Anna", "Ben"} <= {
        p if isinstance(p, str) else p["name"] for p in frame["players"]
    }
    sent = [c.args[0].get("type") for c in handler._conn.broadcast.await_args_list]
    assert "game_reset" not in sent


@pytest.mark.asyncio
async def test_a_guest_who_left_stays_as_an_away_seat(
    handler: QuizifyWebSocketHandler, game: QuizifyGameState
) -> None:
    _finished_game(game)
    game.get_player("Ben").connected = False

    await handler.handle_back_to_lobby(_ws(), game)

    ben = game.get_player("Ben")
    assert ben is not None
    assert ben.connected is False


@pytest.mark.asyncio
async def test_teams_are_kept(
    handler: QuizifyWebSocketHandler, game: QuizifyGameState
) -> None:
    game.add_player("Anna", "c-anna")
    game.add_player("Ben", "c-ben")
    team = game.create_team("Foxes", "Anna")
    game.join_team(team["team_id"], "Ben")
    game.start_game(num_rounds=3)
    game.end_game()

    await handler.handle_back_to_lobby(_ws(), game)

    assert len(game._team_registry.all_teams()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "phase", [GamePhase.LOBBY, GamePhase.QUESTION_ACTIVE]
)
async def test_refused_outside_the_finale(
    handler: QuizifyWebSocketHandler, game: QuizifyGameState, phase: GamePhase
) -> None:
    game.add_player("Anna", "c-anna")
    game.phase = phase
    assert game.phase == phase

    await handler.handle_back_to_lobby(_ws(), game)

    assert handler._errors == [ERR_NOT_FINALE]  # type: ignore[attr-defined]
    assert game.phase == phase
    handler._conn.broadcast.assert_not_called()


@pytest.mark.asyncio
async def test_non_admin_socket_is_refused(
    handler: QuizifyWebSocketHandler, game: QuizifyGameState
) -> None:
    admin_ws = _ws()
    handler._conn.add_connection(admin_ws, is_admin=True, is_dashboard=False)
    game.add_player("Host", "c-host")
    game.get_player("Host").is_admin = True
    rogue_ws = _ws()
    handler._conn.add_connection(rogue_ws, is_admin=False, is_dashboard=False)
    game.add_player("Rogue", "c-rogue")
    game.start_game(num_rounds=3)
    game.end_game()

    await handler._handle_message(rogue_ws, {"type": "back_to_lobby"}, is_admin=False)

    assert handler._errors == [ERR_ADMIN_REQUIRED]  # type: ignore[attr-defined]
    assert game.phase == GamePhase.FINALE


@pytest.mark.asyncio
async def test_play_again_path_is_untouched(
    handler: QuizifyWebSocketHandler, game: QuizifyGameState
) -> None:
    _finished_game(game)
    handler.START_REDIRECT_GRACE = 0.0
    handler.start_next_question = AsyncMock()  # type: ignore[method-assign]

    await handler.handle_play_again(_ws(), game)

    # Rematch still goes straight into round 1, no lobby stop.
    assert game.phase != GamePhase.FINALE
    handler.start_next_question.assert_awaited()


# ---------------------------------------------------------------------------
# Host page wiring (#1326)
# ---------------------------------------------------------------------------

_WWW = _REPO_ROOT / "custom_components" / "quizify" / "www"


def test_host_finale_sends_back_to_lobby_and_reset_stays_in_the_header() -> None:
    js = ADMIN_SOURCES.read_text("utf-8")
    html = (_WWW / "admin.html").read_text("utf-8")
    assert "_debouncedSend(els.newGameBtn, 'back_to_lobby')" in js
    # The finale button no longer opens the reset sheet; the header one does.
    sheet = "openConfirmModal('reset-game-modal', 'reset-game-cancel-btn', "
    assert sheet + "els.newGameBtn)" not in js
    assert sheet + "els.resetGameBtn)" in js
    assert 'id="lobby-next-game"' in html
    assert 'data-i18n="lobby.changePacks"' in html


def test_every_locale_carries_the_new_keys() -> None:
    import json

    for loc in ("en", "de", "es", "fr"):
        data = json.loads((_WWW / "i18n" / f"{loc}.json").read_text("utf-8"))
        assert data["admin"]["nextGame"] and data["admin"]["nextGameSub"]
        assert "{packs}" in data["lobby"]["nextGame"]
        assert data["lobby"]["changePacks"]
        assert data["errors"][ERR_NOT_FINALE]
