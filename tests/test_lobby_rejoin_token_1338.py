"""A name-reclaimed slot keeps exactly one live session token (#1338).

In the LOBBY a disconnected slot goes to whoever types its name, with no
token (``PlayerRegistry.add_player``). ``handle_join`` then minted a fresh
session token for the slot without revoking the ones already issued for it,
so the earlier holder and the name-rejoiner both walked away with a valid
token. Mid-game, a ``reconnect`` with the stray one moved the seat (score,
and the crown if it was the host's) to its socket, defeating the rule that
during gameplay a slot is reclaimed only by token.

Every successful join that takes over an existing slot now revokes the
slot's earlier tokens before issuing the new one. The previous holder gets
``reconnect_failed`` and joins as "Name 2" instead of fighting over the row.
"""

from __future__ import annotations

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
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path

    async def run_in_executor(self, func, *args):  # noqa: ANN001, ANN002
        return func(*args)


def _ws() -> MagicMock:
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    return ws


def _frames(ws: MagicMock) -> list[dict]:
    return [c.args[0] for c in ws.send_json.await_args_list]


def _of_type(ws: MagicMock, kind: str) -> list[dict]:
    return [f for f in _frames(ws) if f.get("type") == kind]


@pytest.fixture
def game(tmp_path: Path) -> QuizifyGameState:
    return QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")


@pytest.fixture
async def handler(game: QuizifyGameState, tmp_path: Path) -> QuizifyWebSocketHandler:
    runtime = _FakeRuntime(tmp_path)
    h = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    h._conn = ConnectionManager(runtime, lambda: game)
    h._conn.broadcast = AsyncMock()
    h._mark_roster_dirty = MagicMock()  # type: ignore[method-assign]
    await h._conn.try_bootstrap_admin()
    return h


async def _join(handler, game, data: dict) -> tuple[MagicMock, str]:
    """Join over a fresh socket; return the socket and the issued token."""
    ws = _ws()
    await handler._handle_join(ws, data, game)
    joined = _of_type(ws, "joined")
    assert len(joined) == 1, _frames(ws)
    return ws, joined[0]["session_token"]


def _drop(game: QuizifyGameState, name: str) -> None:
    """The phone's socket dropped in the lobby (inside the grace period)."""
    game.get_player(name).connected = False


def _start(game: QuizifyGameState) -> None:
    game.start_game(language="de", num_rounds=3, difficulty="easy")
    game.start_next_question()
    assert game.phase != GamePhase.LOBBY


class TestLobbyNameRejoinToken1338:
    @pytest.mark.asyncio
    async def test_name_rejoin_revokes_the_earlier_token(self, handler, game) -> None:
        _owner_ws, owner_token = await _join(handler, game, {"name": "Ben"})
        _drop(game, "Ben")

        rejoin_ws, rejoin_token = await _join(handler, game, {"name": "Ben"})

        assert handler._conn.get_player_for_token(owner_token) is None
        assert handler._conn.get_player_for_token(rejoin_token) == "Ben"
        seat = game.get_player("Ben")
        assert seat.connection_id == handler._conn.connection_id(rejoin_ws)

    @pytest.mark.asyncio
    async def test_previous_owner_gets_reconnect_failed_and_joins_as_new_slot(
        self, handler, game
    ) -> None:
        _owner_ws, owner_token = await _join(handler, game, {"name": "Ben"})
        _drop(game, "Ben")
        rejoin_ws, _rejoin_token = await _join(handler, game, {"name": "Ben"})

        # The owner's phone wakes up and tries its stored token.
        back_ws = _ws()
        await handler._handle_reconnect(
            back_ws, {"session_token": owner_token, "name": "Ben"}, game
        )
        assert len(_of_type(back_ws, "reconnect_failed")) == 1
        assert not _of_type(back_ws, "reconnected")
        # The row stays with the socket that holds it; nobody was moved.
        assert game.get_player("Ben").connection_id == handler._conn.connection_id(
            rejoin_ws
        )
        assert not _of_type(rejoin_ws, "session_moved")

        # The join form then seats the owner on a new row, not on "Ben".
        await handler._handle_join(back_ws, {"name": "Ben"}, game)
        joined = _of_type(back_ws, "joined")
        assert len(joined) == 1
        assert joined[0]["player_id"] == "Ben 2"
        assert game.get_player("Ben 2").connection_id == handler._conn.connection_id(
            back_ws
        )

    @pytest.mark.asyncio
    async def test_owner_takes_row_back_and_old_rejoiners_token_is_dead(
        self, handler, game
    ) -> None:
        """The test the issue asks for, played into the game."""
        _owner_ws, _owner_token = await _join(handler, game, {"name": "Ben"})
        _drop(game, "Ben")

        # Someone types "Ben" inside the lobby grace and keeps the token.
        _rejoin_ws, rejoin_token = await _join(handler, game, {"name": "Ben"})
        _drop(game, "Ben")

        # The owner comes back by name and holds the row again.
        owner_ws, owner_token = await _join(handler, game, {"name": "Ben"})
        assert handler._conn.get_player_for_token(rejoin_token) is None
        assert handler._conn.get_player_for_token(owner_token) == "Ben"

        _start(game)
        game.get_player("Ben").score = 900

        # Mid-game the old rejoiner replays its lobby token.
        attacker_ws = _ws()
        await handler._handle_reconnect(
            attacker_ws, {"session_token": rejoin_token, "name": "Ben"}, game
        )
        assert len(_of_type(attacker_ws, "reconnect_failed")) == 1
        seat = game.get_player("Ben")
        assert seat.connection_id == handler._conn.connection_id(owner_ws)
        assert seat.score == 900
        assert not _of_type(owner_ws, "session_moved")

    @pytest.mark.asyncio
    async def test_host_seat_and_crown_cannot_be_hijacked_mid_game(
        self, handler, game
    ) -> None:
        admin_token = handler._conn._admin_session_token
        host_claim = {"name": "Markus", "is_admin": True, "admin_token": admin_token}

        _host_ws, _host_token = await _join(handler, game, host_claim)
        assert game.get_player("Markus").is_admin is True
        _drop(game, "Markus")

        # A guest types the host's name during the lobby blip (#389 strips
        # the crown) and keeps the token.
        _rejoin_ws, rejoin_token = await _join(handler, game, {"name": "Markus"})
        assert game.get_player("Markus").is_admin is False
        _drop(game, "Markus")

        # The host comes back with the admin token and re-claims the crown.
        host_ws, _ = await _join(handler, game, host_claim)
        assert game.get_player("Markus").is_admin is True
        assert handler._conn.get_player_for_token(rejoin_token) is None

        _start(game)

        attacker_ws = _ws()
        await handler._handle_reconnect(
            attacker_ws, {"session_token": rejoin_token, "name": "Markus"}, game
        )
        assert len(_of_type(attacker_ws, "reconnect_failed")) == 1
        assert game.get_player_by_connection(
            handler._conn.connection_id(attacker_ws)
        ) is None
        host = game.get_player("Markus")
        assert host.connection_id == handler._conn.connection_id(host_ws)
        assert host.is_admin is True
        assert not _of_type(host_ws, "session_moved")

    @pytest.mark.asyncio
    async def test_ghost_reclaim_mid_game_revokes_the_earlier_token(
        self, handler, game
    ) -> None:
        """The other name-based reclaim: a dead socket reaped in any phase."""
        owner_ws, owner_token = await _join(handler, game, {"name": "Ben"})
        _start(game)
        owner_ws.closed = True  # died without a disconnect

        _new_ws, new_token = await _join(handler, game, {"name": "Ben"})

        assert handler._conn.get_player_for_token(owner_token) is None
        assert handler._conn.get_player_for_token(new_token) == "Ben"

    @pytest.mark.asyncio
    async def test_new_slot_leaves_other_tokens_alone(self, handler, game) -> None:
        """Off path: a join that creates a slot revokes nothing."""
        _ben_ws, ben_token = await _join(handler, game, {"name": "Ben"})
        _drop(game, "Ben")

        _ws_a, ana_token = await _join(handler, game, {"name": "Ana"})

        assert handler._conn.get_player_for_token(ben_token) == "Ben"
        assert handler._conn.get_player_for_token(ana_token) == "Ana"

    @pytest.mark.asyncio
    async def test_token_reconnect_keeps_working(self, handler, game) -> None:
        """Off path: the token reconnect itself is not a name reclaim."""
        _ben_ws, ben_token = await _join(handler, game, {"name": "Ben"})
        _drop(game, "Ben")

        back_ws = _ws()
        await handler._handle_reconnect(
            back_ws, {"session_token": ben_token, "name": "Ben"}, game
        )
        assert len(_of_type(back_ws, "reconnected")) == 1
