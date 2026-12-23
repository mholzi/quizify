# ruff: noqa: E501
"""The host on a phone can remove a guest from the lobby (#1561).

The kick existed on the admin page only. A host running the evening from their
phone was stuck with a duplicate or a ghost guest in the lobby and, later, in
the scores. Design variant B (approved): a tap on a guest circle opens a sheet
with the guest's name, "verbunden" / "abwesend" and a red "Aus der Lobby
entfernen"; the sheet is the confirmation. The hint line shows only while a
guest is away; a removed guest may rejoin.

The server side was already host-gated (``HostCapability.HOST``); the tests
below pin both halves of that through the real dispatch: a crowned phone may
remove, a plain guest may not.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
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

_WWW = _REPO_ROOT / "custom_components" / "quizify" / "www"
_JS = _WWW / "js"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"

_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


# --------------------------------------------------------------------------
# Server: only the host may remove (real dispatch + guard)
# --------------------------------------------------------------------------


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


def _ws() -> MagicMock:
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    ws.close = AsyncMock()
    return ws


def _room(tmp_path: Path):
    game = QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")
    h = QuizifyWebSocketHandler(
        runtime=_FakeRuntime(tmp_path), game_state_provider=lambda: game
    )
    h._conn = ConnectionManager(_FakeRuntime(tmp_path), lambda: game)
    h._get_game_state = lambda: game  # type: ignore[assignment]
    errors: dict[int, list[str]] = {}

    async def _send_error(ws, code, message) -> None:  # noqa: ANN001
        errors.setdefault(id(ws), []).append(code)

    async def _noop(*_a, **_k) -> None:
        return None

    h._conn.send_error = _send_error  # type: ignore[assignment]
    h._conn.broadcast = _noop  # type: ignore[assignment]
    h._conn._safe_send = _noop  # type: ignore[assignment]
    h.mark_roster_dirty = lambda *_a, **_k: None  # type: ignore[method-assign]

    # A phone host: a player wearing the crown, NOT an admin tab.
    host_ws = _ws()
    h._conn.add_connection(host_ws, is_admin=False, is_dashboard=False)
    game.add_player("Host", h._conn.connection_id(host_ws))
    game.get_player("Host").is_admin = True

    guest_ws = _ws()
    h._conn.add_connection(guest_ws, is_admin=False, is_dashboard=False)
    game.add_player("Lena", h._conn.connection_id(guest_ws))

    ghost_ws = _ws()
    h._conn.add_connection(ghost_ws, is_admin=False, is_dashboard=False)
    game.add_player("Lena2", h._conn.connection_id(ghost_ws))
    return game, h, errors, host_ws, guest_ws, ghost_ws


@pytest.mark.asyncio
async def test_a_plain_guest_cannot_remove_anyone(tmp_path: Path) -> None:
    game, h, errors, _host_ws, guest_ws, ghost_ws = _room(tmp_path)
    assert game.phase == GamePhase.LOBBY

    await h._handle_message(
        guest_ws, {"type": "kick_player", "player_name": "Lena2"}, is_admin=False
    )

    assert errors.get(id(guest_ws)) == ["ADMIN_REQUIRED"]
    assert game.get_player("Lena2") is not None
    ghost_ws.send_json.assert_not_called()
    ghost_ws.close.assert_not_called()


@pytest.mark.asyncio
async def test_a_guest_cannot_remove_the_host_either(tmp_path: Path) -> None:
    game, h, errors, _host_ws, guest_ws, _ghost_ws = _room(tmp_path)

    await h._handle_message(
        guest_ws, {"type": "kick_player", "player_name": "Host"}, is_admin=False
    )

    assert errors.get(id(guest_ws)) == ["ADMIN_REQUIRED"]
    assert game.get_player("Host") is not None


@pytest.mark.asyncio
async def test_the_crowned_phone_removes_a_guest(tmp_path: Path) -> None:
    game, h, errors, host_ws, _guest_ws, ghost_ws = _room(tmp_path)

    await h._handle_message(
        host_ws, {"type": "kick_player", "player_name": "Lena2"}, is_admin=False
    )

    assert errors.get(id(host_ws)) is None
    assert game.get_player("Lena2") is None
    assert game.get_player("Lena") is not None
    ghost_ws.send_json.assert_awaited_with({"type": "kicked", "reason": "removed_by_admin"})
    ghost_ws.close.assert_awaited()


@pytest.mark.asyncio
async def test_a_removed_guest_may_join_again(tmp_path: Path) -> None:
    """Markus' call: no block for the rest of the evening."""
    game, h, _errors, host_ws, _guest_ws, _ghost_ws = _room(tmp_path)
    await h._handle_message(
        host_ws, {"type": "kick_player", "player_name": "Lena2"}, is_admin=False
    )
    assert game.get_player("Lena2") is None

    ok, _err = game.add_player("Lena2", "new-conn")
    assert ok
    assert game.get_player("Lena2") is not None


# --------------------------------------------------------------------------
# Phone: the lobby sheet (real player-lobby.js under node)
# --------------------------------------------------------------------------

_SCRIPT = """
require(%(stub)s);
var ids = ['player-list', 'pl-kick-hint', 'kick-sheet', 'kick-sheet-avatar',
           'kick-sheet-name', 'kick-sheet-status', 'kick-sheet-rejoin',
           'kick-sheet-confirm-btn', 'kick-sheet-cancel-btn', 'admin-controls',
           'lobby-status', 'start-game-btn', 'pl-also'];
QZ.els(ids);
QZ.el('kick-sheet').classList.add('hidden');
QZ.el('pl-kick-hint').classList.add('hidden');
var backdrop = QZ.document.createElement('div');
QZ.el('kick-sheet').querySelector = function () { return backdrop; };

// The orbit row is delegated: catch its listeners so a test can "tap" a chip.
var orbitListeners = {};
QZ.el('player-list').addEventListener = function (type, fn) { orbitListeners[type] = fn; };
function tapChip(name) {
    var html = QZ.el('player-list').innerHTML;
    var re = new RegExp('<div class="([^"]*)" data-player="' + name + '"');
    var m = re.exec(html);
    var kickable = !!m && m[1].split(' ').indexOf('is-kickable') !== -1;
    var chip = { getAttribute: function () { return name; } };
    orbitListeners.click({ target: { closest: function () { return kickable ? chip : null; } } });
}

global.WebSocket = { OPEN: 1 };
var toasts = [];
var state = { playerName: 'Host', ws: { readyState: 1 } };
var puBase = {
    state: state,
    escapeHtml: function (s) { return String(s); },
    showToast: function (m) { toasts.push(m); }
};
window.QuizifyPlayerUtils = new Proxy(puBase, { get: function (t, k) {
    return k in t ? t[k] : function () {};
} });
QZ.load(%(lobby)s);
var lobby = window.QuizifyPlayerLobby;
var sent = [];
lobby.init(function (type, payload) { sent.push([type, payload]); });

function roster(list) { lobby.renderLobby({ players: list }); }
function chipClasses(name) {
    var m = new RegExp('<div class="([^"]*)" data-player="' + name + '"').exec(QZ.el('player-list').innerHTML);
    return m ? m[1] : null;
}
var HOST = { name: 'Host', is_admin: true, connected: true, color: '#111111' };
var LENA = { name: 'Lena', connected: true, color: '#222222' };
var LENA2 = { name: 'Lena2', connected: false, color: '#333333' };
var out = {};

%(body)s

console.log(JSON.stringify(out));
"""


def _run(body: str) -> dict:
    script = _SCRIPT % {
        "stub": json.dumps(str(_STUB)),
        "lobby": json.dumps(str(_JS / "player-lobby.js")),
        "body": body,
    }
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    if res.returncode != 0:  # pragma: no cover
        pytest.fail(res.stderr)
    return json.loads(res.stdout.strip().splitlines()[-1])


@_NEEDS_NODE
def test_host_taps_a_ghost_and_removes_it() -> None:
    out = _run(
        """
roster([HOST, LENA, LENA2]);
out.lena = chipClasses('Lena');
out.hintHidden = QZ.el('pl-kick-hint').classList.contains('hidden');
tapChip('Lena2');
out.sheetOpen = !QZ.el('kick-sheet').classList.contains('hidden');
out.name = QZ.el('kick-sheet-name').textContent;
out.status = QZ.el('kick-sheet-status').getAttribute('data-i18n');
out.rejoin = QZ.el('kick-sheet-rejoin').getAttribute('data-i18n');
out.sentBefore = sent.length;
QZ.el('kick-sheet-confirm-btn').click();
out.sent = sent;
out.sheetClosed = QZ.el('kick-sheet').classList.contains('hidden');
out.toastsBefore = toasts.slice();
roster([HOST, LENA]);
out.toasts = toasts;
"""
    )
    assert "is-kickable" in out["lena"].split()
    assert out["hintHidden"] is False
    assert out["sheetOpen"] is True
    assert out["name"] == "Lena2"
    assert out["status"] == "lobby.away"
    assert out["rejoin"] == "lobby.kickRejoinHint"
    # The tap only opens the sheet; the red button is what sends.
    assert out["sentBefore"] == 0
    assert out["sent"] == [["kick_player", {"player_name": "Lena2"}]]
    assert out["sheetClosed"] is True
    # "ist raus" waits for the roster, not the tap.
    assert out["toastsBefore"] == []
    assert out["toasts"] == ["lobby.kickDone"]


@_NEEDS_NODE
def test_cancel_removes_nobody_and_status_reads_connected() -> None:
    out = _run(
        """
roster([HOST, LENA, LENA2]);
tapChip('Lena');
out.status = QZ.el('kick-sheet-status').getAttribute('data-i18n');
QZ.el('kick-sheet-cancel-btn').click();
out.closed = QZ.el('kick-sheet').classList.contains('hidden');
QZ.el('kick-sheet-confirm-btn').click();
out.sent = sent;
"""
    )
    assert out["status"] == "lobby.connected"
    assert out["closed"] is True
    assert out["sent"] == []


@_NEEDS_NODE
def test_hint_only_while_a_guest_is_away() -> None:
    out = _run(
        """
roster([HOST, LENA, { name: 'Lena2', connected: true }]);
out.allConnected = QZ.el('pl-kick-hint').classList.contains('hidden');
roster([HOST, LENA, LENA2]);
out.oneAway = QZ.el('pl-kick-hint').classList.contains('hidden');
"""
    )
    assert out == {"allConnected": True, "oneAway": False}


@_NEEDS_NODE
def test_a_guest_phone_gets_no_remove_and_no_hint() -> None:
    out = _run(
        """
state.playerName = 'Lena';
roster([HOST, LENA, LENA2]);
out.lena2 = chipClasses('Lena2');
out.host = chipClasses('Host');
out.hintHidden = QZ.el('pl-kick-hint').classList.contains('hidden');
tapChip('Lena2');
out.sheetHidden = QZ.el('kick-sheet').classList.contains('hidden');
"""
    )
    assert "is-kickable" not in out["lena2"].split()
    assert "is-kickable" not in out["host"].split()
    assert out["hintHidden"] is True
    assert out["sheetHidden"] is True


@_NEEDS_NODE
def test_a_crowned_guest_is_not_tappable() -> None:
    out = _run(
        """
roster([HOST, { name: 'Co', is_admin: true, connected: false }, LENA]);
out.co = chipClasses('Co');
"""
    )
    assert "is-kickable" not in out["co"].split()


@_NEEDS_NODE
def test_sheet_closes_when_its_guest_leaves_or_the_game_starts() -> None:
    out = _run(
        """
roster([HOST, LENA, LENA2]);
tapChip('Lena2');
roster([HOST, LENA]);
out.closedOnLeave = QZ.el('kick-sheet').classList.contains('hidden');
tapChip('Lena');
lobby.closeKickSheet();
out.closedOnStart = QZ.el('kick-sheet').classList.contains('hidden');
out.toasts = toasts;
"""
    )
    assert out["closedOnLeave"] is True
    assert out["closedOnStart"] is True
    # Nobody was removed from this phone, so no "ist raus".
    assert out["toasts"] == []


# --------------------------------------------------------------------------
# Markup, wiring and strings
# --------------------------------------------------------------------------


def test_sheet_markup() -> None:
    html = (_WWW / "player.html").read_text("utf-8")
    assert 'id="kick-sheet"' in html
    confirm = html.split('id="kick-sheet-confirm-btn"', 1)[1].split(">", 1)[0]
    assert "btn-danger" in confirm and 'data-i18n="lobby.kickRemove"' in confirm
    assert 'id="kick-sheet-cancel-btn"' in html
    assert 'id="pl-kick-hint"' in html
    # Hidden until the lobby script finds a guest away.
    assert re.search(r'<p class="pl-kick-hint hidden" id="pl-kick-hint"', html)


def test_sheet_closes_outside_the_lobby() -> None:
    core = (_JS / "player-core.js").read_text("utf-8")
    assert "msg.phase !== 'LOBBY' && lobby && lobby.closeKickSheet" in core


_STRINGS = {
    "de": {
        "kickHint": "Tippe auf einen Gast, um ihn zu entfernen.",
        "connected": "verbunden",
        "away": "abwesend",
        "kickRemove": "Aus der Lobby entfernen",
        "kickRejoinHint": "{name} kann danach über den QR-Code neu beitreten.",
        "kickDone": "{name} ist raus.",
    },
    "en": {
        "kickHint": "Tap a guest to remove them.",
        "connected": "connected",
        "away": "away",
        "kickRemove": "Remove from lobby",
        "kickRejoinHint": "{name} can join again with the QR code.",
        "kickDone": "{name} is out.",
    },
}


@pytest.mark.parametrize("lang", ["de", "en", "es", "fr"])
def test_strings_in_every_bundle(lang: str) -> None:
    bundle = json.loads((_WWW / "i18n" / f"{lang}.json").read_text("utf-8"))
    lobby = bundle["lobby"]
    for key in ("kickHint", "connected", "away", "kickRemove", "kickRejoinHint", "kickDone"):
        assert lobby.get(key), f"{lang}: lobby.{key} missing"
    for key in ("kickRejoinHint", "kickDone"):
        assert "{name}" in lobby[key]
    if lang in _STRINGS:
        for key, value in _STRINGS[lang].items():
            assert lobby[key] == value
