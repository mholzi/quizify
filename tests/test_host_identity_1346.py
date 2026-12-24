"""One rule decides "is this connection the host" (#1346).

Before #1346 ``_handle_message`` answered it three ways: WS-level admin for
``admin_connect`` / ``_WS_ADMIN_ONLY`` / the ``start_game`` tts-house strip
(#724), ``is_authorized_admin`` for the ``admin_required`` half of the
dispatch table (#208, #586), and ``is_reset_authorized`` for ``reset_game``
(#207). Now every message type carries a ``HostCapability`` and
``host_identity.may`` is the only check.

The old decision points are written out below exactly as they stood on
origin/main before the refactor, and the table compares them with the new
rule over every message type and every connection state the rule reads. The
expectation is identical answers: the three rules turned out to be nested
tiers of one ladder, with no case where they disagreed.
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game.state import QuizifyGameState  # noqa: E402
from custom_components.quizify.server import admin_auth, host_identity  # noqa: E402
from custom_components.quizify.server import websocket as ws_mod  # noqa: E402
from custom_components.quizify.server.connection import ConnectionManager  # noqa: E402
from custom_components.quizify.server.host_identity import (  # noqa: E402
    HostCapability,
    HostRole,
)
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)

# ---------------------------------------------------------------------------
# The old decision points, verbatim from before #1346
# ---------------------------------------------------------------------------

_OLD_WS_ADMIN_ONLY = frozenset({"configure_tts", "configure_house", "house_probe"})
_OLD_ADMIN_REQUIRED = frozenset({
    "start_game", "next_question", "next_round", "admin_skip", "end_game",
    "play_again", "back_to_lobby", "pause_game", "resume_game", "kick_player",
    "set_scoring", "configure_tts", "configure_house", "house_probe",
    "set_language", "set_difficulty", "set_lobby_settings",
    # #1560 came after #1346; it takes the same host bar as every game step.
    "void_question",
    # #1558: the reveal's Hold, the same host bar again.
    "hold_auto_advance",
})


def _old_is_authorized_admin(is_admin: bool, player) -> bool:  # noqa: ANN001
    return is_admin or bool(player and player.is_admin)


def _old_allowed(msg_type: str, is_admin: bool, player, host_connected: bool) -> bool:  # noqa: ANN001
    """Whether the old ``_handle_message`` let *msg_type* through."""
    if msg_type == "admin_connect":
        return is_admin
    if msg_type == "reset_game":
        if _old_is_authorized_admin(is_admin, player):
            return True
        return not host_connected
    if msg_type in _OLD_WS_ADMIN_ONLY and not is_admin:
        return False
    if msg_type in _OLD_ADMIN_REQUIRED:
        return _old_is_authorized_admin(is_admin, player)
    return True


def _old_strips_start_blocks(is_admin: bool) -> bool:
    """Whether the old code dropped tts/house off ``start_game``."""
    return not is_admin


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


class _Player:
    def __init__(self, *, is_admin: bool) -> None:
        self.is_admin = is_admin
        self.connected = True


_PLAYERS = {
    "no-seat": None,
    "guest": _Player(is_admin=False),
    "crowned": _Player(is_admin=True),
}

_ALL_TYPES = sorted(
    set(QuizifyWebSocketHandler._DISPATCH) | set(ws_mod._OUT_OF_BAND_CAPABILITY)
)


def _capability(msg_type: str) -> HostCapability:
    if msg_type in ws_mod._OUT_OF_BAND_CAPABILITY:
        return ws_mod._OUT_OF_BAND_CAPABILITY[msg_type]
    return QuizifyWebSocketHandler._DISPATCH[msg_type][1]


def _fake_handler(player, host_connected: bool) -> MagicMock:  # noqa: ANN001
    h = MagicMock()
    h.player_for_ws = lambda gs, ws: player
    h.host_connected = lambda gs: host_connected
    # #1417: "no host" here means gone past the guest window, so the old
    # rule's ``not host_connected`` still describes the hatch.
    h.host_gone_for = lambda gs: (
        0.0 if host_connected else host_identity.GUEST_RESET_AFTER_HOST_GONE
    )
    return h


_CASES = list(
    itertools.product(_ALL_TYPES, (True, False), sorted(_PLAYERS), (True, False))
)


@pytest.mark.parametrize(("msg_type", "ws_admin", "seat", "host_connected"), _CASES)
def test_single_rule_matches_the_old_decision_points(
    msg_type: str, ws_admin: bool, seat: str, host_connected: bool
) -> None:
    player = _PLAYERS[seat]
    h = _fake_handler(player, host_connected)
    new = host_identity.may(h, object(), ws_admin, None, _capability(msg_type))
    old = _old_allowed(msg_type, ws_admin, player, host_connected)
    assert new is old, (
        f"{msg_type} ws_admin={ws_admin} seat={seat} "
        f"host_connected={host_connected}: old={old} new={new}"
    )


@pytest.mark.parametrize(
    ("ws_admin", "seat", "host_connected"),
    list(itertools.product((True, False), sorted(_PLAYERS), (True, False))),
)
def test_start_game_strip_matches_the_old_rule(
    ws_admin: bool, seat: str, host_connected: bool
) -> None:
    h = _fake_handler(_PLAYERS[seat], host_connected)
    strips = not host_identity.may(
        h, object(), ws_admin, None, HostCapability.ADMIN_TAB
    )
    assert strips is _old_strips_start_blocks(ws_admin)


@pytest.mark.parametrize(
    ("ws_admin", "seat", "host_connected"),
    list(itertools.product((True, False), sorted(_PLAYERS), (True, False))),
)
def test_admin_auth_wrappers_are_the_same_rule(
    ws_admin: bool, seat: str, host_connected: bool
) -> None:
    player = _PLAYERS[seat]
    h = _fake_handler(player, host_connected)
    assert admin_auth.is_authorized_admin(h, object(), ws_admin, None) is (
        _old_is_authorized_admin(ws_admin, player)
    )
    assert admin_auth.is_reset_authorized(h, object(), ws_admin, None) is (
        _old_allowed("reset_game", ws_admin, player, host_connected)
    )


def test_every_type_has_exactly_one_capability() -> None:
    """The out-of-band pair stays out of the dispatch table, and the table
    plus the pair cover the whole client wire contract."""
    from custom_components.quizify.server.protocol import CLIENT_MESSAGE_TYPES

    assert not set(ws_mod._OUT_OF_BAND_CAPABILITY) & set(
        QuizifyWebSocketHandler._DISPATCH
    )
    for msg_type in _ALL_TYPES:
        assert isinstance(_capability(msg_type), HostCapability)
    # admin_auth is consumed by ``handle`` before ``_handle_message``.
    assert set(_ALL_TYPES) | {"admin_auth"} == set(CLIENT_MESSAGE_TYPES)


def test_the_partition_is_the_old_one() -> None:
    table = QuizifyWebSocketHandler._DISPATCH
    assert {t for t, (_, c) in table.items() if c is HostCapability.ADMIN_TAB} == (
        _OLD_WS_ADMIN_ONLY
    )
    assert {t for t, (_, c) in table.items() if c.needs_host} == _OLD_ADMIN_REQUIRED
    assert ws_mod._OUT_OF_BAND_CAPABILITY == {
        "admin_connect": HostCapability.ADMIN_TAB,
        "reset_game": HostCapability.HOST_OR_ORPHANED,
    }


@pytest.mark.parametrize("seat", ["no-seat", "guest"])
def test_a_short_host_absence_keeps_reset_shut(seat: str) -> None:
    """#1417: a wifi blip or a locked host phone does not open the hatch."""
    h = _fake_handler(_PLAYERS[seat], False)
    h.host_gone_for = lambda gs: host_identity.GUEST_RESET_AFTER_HOST_GONE - 1
    assert not host_identity.may(
        h, object(), False, None, HostCapability.HOST_OR_ORPHANED
    )


def test_role_ladder() -> None:
    for seat, player in _PLAYERS.items():
        h = _fake_handler(player, True)
        assert host_identity.host_role(h, object(), True, None) is HostRole.ADMIN_TAB
        expected = HostRole.CROWNED_PLAYER if seat == "crowned" else HostRole.NONE
        assert host_identity.host_role(h, object(), False, None) is expected


# ---------------------------------------------------------------------------
# End to end through ``_handle_message``
# ---------------------------------------------------------------------------


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path
        self.hass = None

    async def run_in_executor(self, func, *args):  # noqa: ANN001, ANN002
        return func(*args)


def _ws() -> MagicMock:
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    return ws


@pytest.mark.asyncio
async def test_crowned_player_cannot_reach_house_services(tmp_path: Path) -> None:
    """#724 holds through the new gate: the crown starts the game, but the
    house blocks are dropped and the three HA-service messages are refused."""
    game = QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="t")
    h = QuizifyWebSocketHandler(
        runtime=_FakeRuntime(tmp_path), game_state_provider=lambda: game
    )
    h._conn = ConnectionManager(_FakeRuntime(tmp_path), lambda: game)
    h._conn.broadcast = AsyncMock()
    errors: list[dict] = []

    async def _err(ws, code, message):  # noqa: ANN001, ANN202
        errors.append({"code": code, "message": message})

    h._conn.send_error = _err  # type: ignore[method-assign]
    ws = _ws()
    h._conn.add_connection(ws, is_admin=False, is_dashboard=False)
    game.add_player("Host", h._conn.connection_id(ws))
    game.get_player("Host").is_admin = True

    for msg_type in sorted(_OLD_WS_ADMIN_ONLY):
        errors.clear()
        await h._handle_message(ws, {"type": msg_type}, is_admin=False)
        assert errors and errors[-1]["code"] == "ADMIN_REQUIRED", msg_type

    seen: list[dict] = []

    async def _start(ws, data, gs):  # noqa: ANN001, ANN202
        seen.append(data)

    h.handle_start_game = _start  # type: ignore[method-assign]
    await h._handle_message(
        ws, {"type": "start_game", "tts": {"x": 1}, "house": {"y": 2}}, is_admin=False
    )
    assert seen == [{"type": "start_game"}]
