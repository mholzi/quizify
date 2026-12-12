"""Regression tests for issue #358 (P2 security) — crown seizure.

During the host's reload / wifi blip the real admin is momentarily
disconnected, so the single-admin guard (``has_other_admin`` counts only
*connected* admins) doesn't block a claim. The #207 crown-recovery branch then
demoted the stale admin and crowned the claimer — so any LAN client sending
``join {is_admin: true}`` under a new name could seize control mid-game.

The crown *transfer* from a stale admin to a different name now requires a
valid admin session token in the join, and fails SOFT (no error, no crown)
without one. First claims (no admin yet) stay token-free only until the first
admin token is issued (#1339); after that a valid token is the rule for every
claim, and it wins over a connected player-admin too. Same-name reclaims of
the stale admin's slot used to be token-free too; since #1312 they need the token as well, because the LOBBY
name-rejoin hands that slot to anyone who types the host's name.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game.state import QuizifyGameState  # noqa: E402
from custom_components.quizify.server.connection import ConnectionManager  # noqa: E402
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)


class _FakeRuntime:
    def create_background_task(self, coro, name):
        return self.create_task(coro)

    def create_task(self, coro):
        import asyncio

        return asyncio.ensure_future(coro)

    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path

    async def run_in_executor(self, func, *args):  # noqa: ANN001, ANN002
        return func(*args)


def _ws() -> MagicMock:
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    return ws


async def _handler_with_token(game: QuizifyGameState):
    runtime = _FakeRuntime(game._runtime.data_dir)  # type: ignore[attr-defined]
    h = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    h._conn = ConnectionManager(runtime, lambda: game)
    h._conn.broadcast = AsyncMock()
    h._conn.send = AsyncMock()
    await h._conn.try_bootstrap_admin()
    return h, h._conn._admin_session_token


async def _handler_fresh_install(game: QuizifyGameState):
    """A handler whose token store loaded empty: no admin token ever issued."""
    runtime = _FakeRuntime(game._runtime.data_dir)  # type: ignore[attr-defined]
    h = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    h._conn = ConnectionManager(runtime, lambda: game)
    h._conn.broadcast = AsyncMock()
    h._conn.send = AsyncMock()
    await h._conn.async_load_admin_token()
    assert h._conn._admin_token_loaded is True
    assert h._conn._admin_session_token is None
    return h


def _make_game(tmp_path: Path) -> QuizifyGameState:
    return QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")


def _seat_stale_admin(game: QuizifyGameState, name: str = "Host") -> None:
    """Seat an admin player, then mark it disconnected (reload/wifi blip)."""
    game.add_player(name)
    admin = game.get_player(name)
    admin.is_admin = True
    admin.connected = False


class TestCrownSeizure358:
    @pytest.mark.asyncio
    async def test_no_token_cannot_seize_from_stale_admin(
        self, tmp_path: Path
    ) -> None:
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        _seat_stale_admin(game)

        # Attacker joins under a NEW name claiming admin, WITHOUT a token.
        await h.handle_join(_ws(), {"name": "Attacker", "is_admin": True}, game)

        assert game.get_player("Attacker") is not None
        assert game.get_player("Attacker").is_admin is False
        # The stale host keeps the crown.
        assert game.get_player("Host").is_admin is True

    @pytest.mark.asyncio
    async def test_wrong_token_cannot_seize(self, tmp_path: Path) -> None:
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        _seat_stale_admin(game)

        await h.handle_join(
            _ws(),
            {"name": "Attacker", "is_admin": True, "admin_token": "bogus"},
            game,
        )
        assert game.get_player("Attacker").is_admin is False
        assert game.get_player("Host").is_admin is True

    @pytest.mark.asyncio
    async def test_valid_token_transfers_crown(self, tmp_path: Path) -> None:
        game = _make_game(tmp_path)
        h, token = await _handler_with_token(game)
        _seat_stale_admin(game)

        # The legit host re-joins under a new name WITH the admin token.
        await h.handle_join(
            _ws(),
            {"name": "Host-again", "is_admin": True, "admin_token": token},
            game,
        )
        assert game.get_player("Host-again").is_admin is True
        assert game.get_player("Host").is_admin is False

    @pytest.mark.asyncio
    async def test_first_claim_needs_a_token_on_fresh_install(
        self, tmp_path: Path
    ) -> None:
        # No admin exists and no admin token was ever issued. The token is
        # issued only through the Home Assistant pairing, so a token-less
        # claim joins as a plain player and mints nothing.
        game = _make_game(tmp_path)
        h = await _handler_fresh_install(game)

        await h.handle_join(_ws(), {"name": "Host", "is_admin": True}, game)
        assert game.get_player("Host").is_admin is False
        assert game.get_admin() is None
        assert h._conn._admin_session_token is None

    @pytest.mark.asyncio
    async def test_first_claim_needs_token_once_one_was_issued(
        self, tmp_path: Path
    ) -> None:
        # #1339: once a token exists, "nobody wears the crown" is no longer a
        # free pass; the host's tabs carry the token.
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)

        await h.handle_join(_ws(), {"name": "Mallory", "is_admin": True}, game)
        assert game.get_player("Mallory").is_admin is False
        assert game.get_admin() is None

    @pytest.mark.asyncio
    async def test_first_claim_with_token_is_granted(self, tmp_path: Path) -> None:
        # The honest host's self-join (admin.js / player-core.js attach the
        # token) is crowned with no admin present.
        game = _make_game(tmp_path)
        h, token = await _handler_with_token(game)

        await h.handle_join(
            _ws(), {"name": "Host", "is_admin": True, "admin_token": token}, game
        )
        assert game.get_player("Host").is_admin is True

    @pytest.mark.asyncio
    async def test_first_claim_refused_when_token_store_unreadable(
        self, tmp_path: Path
    ) -> None:
        # #873 posture: an unreadable store means "a token may exist", which
        # must not open the token-free first claim.
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        h._conn._admin_session_token = None
        h._conn._admin_token_loaded = False

        await h.handle_join(_ws(), {"name": "Mallory", "is_admin": True}, game)
        assert game.get_player("Mallory").is_admin is False

    @pytest.mark.asyncio
    async def test_strip_then_claim_cannot_seize(self, tmp_path: Path) -> None:
        # #1339: frame 1 rejoins under the stale host's name without a token
        # (#389/#1312 strip the inherited crown, leaving no admin at all);
        # frame 2, from a second socket, claims admin under another name.
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        _seat_stale_admin(game, "Host")

        await h.handle_join(_ws(), {"name": "Host"}, game)
        assert game.get_admin() is None, "frame 1 should strip the crown"

        await h.handle_join(_ws(), {"name": "Mallory", "is_admin": True}, game)
        assert game.get_player("Mallory").is_admin is False
        assert game.get_admin() is None

        # The real host comes back with the token and gets the crown.
        await h.handle_join(
            _ws(),
            {"name": "Host 2", "is_admin": True, "admin_token": _tok},
            game,
        )
        assert game.get_player("Host 2").is_admin is True
        assert game.get_admin() is game.get_player("Host 2")

    @pytest.mark.asyncio
    async def test_host_row_removed_after_lobby_grace(self, tmp_path: Path) -> None:
        # #1339: the host's phone sleeps past the lobby grace and the host row
        # is removed — no admin is left, with no attacker frame at all. A
        # guest's token-less claim must not be crowned; the host's return with
        # the token is.
        game = _make_game(tmp_path)
        h, token = await _handler_with_token(game)
        _seat_stale_admin(game, "Host")
        game.add_player("Guest")
        game.remove_player("Host")
        assert game.get_admin() is None

        await h.handle_join(_ws(), {"name": "Guest", "is_admin": True}, game)
        assert game.get_player("Guest").is_admin is False

        await h.handle_join(
            _ws(), {"name": "Host", "is_admin": True, "admin_token": token}, game
        )
        assert game.get_player("Host").is_admin is True
        assert game.get_player("Guest").is_admin is False

    @pytest.mark.asyncio
    async def test_same_name_reclaim_with_token_keeps_crown(
        self, tmp_path: Path
    ) -> None:
        # The admin's /admin -> /player redirect re-joining under the SAME name
        # carries the admin token (player-core.js) and keeps the crown.
        game = _make_game(tmp_path)
        h, token = await _handler_with_token(game)
        _seat_stale_admin(game, "Host")

        await h.handle_join(
            _ws(), {"name": "Host", "is_admin": True, "admin_token": token}, game
        )
        assert game.get_player("Host").is_admin is True

    @pytest.mark.asyncio
    async def test_same_name_claim_without_token_cannot_seize(
        self, tmp_path: Path
    ) -> None:
        # #1312: a guest types the stale host's name AND adds
        # ``is_admin: true``. The LOBBY name-rejoin hands them the slot; the
        # claim must not hand them the crown without the admin token.
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        _seat_stale_admin(game, "Host")

        await h.handle_join(_ws(), {"name": "Host", "is_admin": True}, game)

        host = game.get_player("Host")
        assert host.connected is True, "the slot was not reclaimed"
        assert host.is_admin is False
        assert game.get_admin() is None

    @pytest.mark.asyncio
    async def test_same_name_claim_with_bogus_token_cannot_seize(
        self, tmp_path: Path
    ) -> None:
        # #1312: a wrong token is no proof either (and the stub is the real
        # ConnectionManager, which refuses it).
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        _seat_stale_admin(game, "Host")

        await h.handle_join(
            _ws(), {"name": "Host", "is_admin": True, "admin_token": "bogus"}, game
        )
        assert game.get_player("Host").is_admin is False

    @pytest.mark.asyncio
    async def test_same_name_claim_case_variant_cannot_seize(
        self, tmp_path: Path
    ) -> None:
        # #1312 + #995: the case-folded reclaim (``HOST`` -> ``Host``) is the
        # same slot and the same gate.
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        _seat_stale_admin(game, "Host")

        await h.handle_join(_ws(), {"name": "HOST", "is_admin": True}, game)
        assert game.get_player("Host").is_admin is False

    @pytest.mark.asyncio
    async def test_connected_admin_still_blocks_tokenless_claim(
        self, tmp_path: Path
    ) -> None:
        # #208 invariant: a *connected* admin blocks any other claim without
        # a valid token.
        game = _make_game(tmp_path)
        h, _tok = await _handler_with_token(game)
        game.add_player("Host")
        game.get_player("Host").is_admin = True  # connected admin

        for data in (
            {"name": "Attacker", "is_admin": True},
            {"name": "Attacker2", "is_admin": True, "admin_token": "bogus"},
        ):
            await h.handle_join(_ws(), data, game)
            assert game.get_player(data["name"]).is_admin is False
        assert game.get_player("Host").is_admin is True

    @pytest.mark.asyncio
    async def test_valid_token_wins_over_connected_player_admin(
        self, tmp_path: Path
    ) -> None:
        # #1339: a guest wears the crown (however it got there) and is
        # connected; kick_player refuses to remove an admin. The host's join
        # with the valid token must take the crown back instead of being
        # refused by the #208 guard.
        game = _make_game(tmp_path)
        h, token = await _handler_with_token(game)
        game.add_player("Mallory")
        game.get_player("Mallory").is_admin = True  # connected admin

        await h.handle_join(
            _ws(), {"name": "Host", "is_admin": True, "admin_token": token}, game
        )
        assert game.get_player("Host").is_admin is True
        assert game.get_player("Mallory").is_admin is False
        assert game.get_admin() is game.get_player("Host")
