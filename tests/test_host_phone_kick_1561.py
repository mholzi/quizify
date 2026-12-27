# ruff: noqa: E501
"""The host on a phone can remove a guest from the lobby (#1561).

The kick existed on the admin page only. A host running the evening from their
phone was stuck with a duplicate or a ghost guest in the lobby and, later, in
the scores. Design variant B (approved): a tap on a guest circle opens a sheet
with the guest's name and a red button. #1589 replaced that sheet with the
admin page's 5 s undo: a tap removes the circle at once, a toast offers Undo,
and ``kick_player`` leaves when the window closes. The hint line shows only
while a guest is away; a removed guest may rejoin.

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
# Phone: tap, then undo (#1589) — real kick-undo.js + player-lobby.js under node
# --------------------------------------------------------------------------

_SCRIPT = """
require(%(stub)s);
var ids = ['player-list', 'pl-kick-hint', 'kick-undo-toast', 'kick-undo-text',
           'kick-undo-count', 'kick-undo-btn', 'admin-controls', 'lobby-status',
           'start-game-btn', 'pl-also', 'player-count-badge'];
QZ.els(ids);
QZ.document.createTextNode = function (t) { return { text: t }; };
QZ.el('kick-undo-toast').classList.add('hidden');
QZ.el('pl-kick-hint').classList.add('hidden');

// A clock the test drives: the undo window is 5 s.
var now = 0, timers = [], nextId = 1;
global.setTimeout = function (fn, ms) { timers.push({ id: nextId, fn: fn, at: now + (ms || 0) }); return nextId++; };
global.clearTimeout = function (id) { timers = timers.filter(function (x) { return x.id !== id; }); };
global.setInterval = function () { return nextId++; };
global.clearInterval = function () {};
Date.now = function () { return now; };
function advance(ms) {
    var until = now + ms;
    for (;;) {
        var due = timers.filter(function (x) { return x.at <= until; })
            .sort(function (a, b) { return a.at - b.at || a.id - b.id; })[0];
        if (!due) break;
        timers = timers.filter(function (x) { return x !== due; });
        now = due.at;
        due.fn();
    }
    now = until;
}
var winListeners = {};
window.addEventListener = function (type, fn) { winListeners[type] = fn; };

// The orbit row is delegated: catch its listeners so a test can "tap" a chip.
var orbitListeners = {};
QZ.el('player-list').addEventListener = function (type, fn) { orbitListeners[type] = fn; };
QZ.el('player-list').querySelectorAll = function () { return []; };
function tapChip(name) {
    var classes = chipClasses(name);
    var kickable = !!classes && classes.split(' ').indexOf('is-kickable') !== -1;
    var chip = { getAttribute: function () { return name; }, classList: { add: function () {} } };
    orbitListeners.click({ target: { closest: function () { return kickable ? chip : null; } } });
    advance(200);   // the slide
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
QZ.load(%(undo)s);
QZ.load(%(lobby)s);
var lobby = window.QuizifyPlayerLobby;
var sent = [];
lobby.init(function (type, payload) { sent.push([type, payload]); return true; });

function roster(list) { lobby.renderLobby({ players: list }); }
function chipClasses(name) {
    var m = new RegExp('<div class="([^"]*)" data-player="' + name + '"').exec(QZ.el('player-list').innerHTML);
    return m ? m[1] : null;
}
function toastShown() { return !QZ.el('kick-undo-toast').classList.contains('hidden'); }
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
        "undo": json.dumps(str(_JS / "admin" / "kick-undo.js")),
        "lobby": json.dumps(str(_JS / "player-lobby.js")),
        "body": body,
    }
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    if res.returncode != 0:  # pragma: no cover
        pytest.fail(res.stderr)
    return json.loads(res.stdout.strip().splitlines()[-1])


_KICK = ["kick_player", {"player_name": "Lena2", "from_lobby": True}]


@_NEEDS_NODE
def test_a_tap_removes_the_circle_and_sends_after_five_seconds() -> None:
    out = _run(
        """
roster([HOST, LENA, LENA2]);
out.hintHidden = QZ.el('pl-kick-hint').classList.contains('hidden');
tapChip('Lena2');
out.gone = chipClasses('Lena2') === null;
out.toast = toastShown();
out.count = QZ.el('player-count-badge').textContent;
advance(4700); out.before = sent.slice();
advance(100); out.after = sent.slice();
out.toastAfter = toastShown();
"""
    )
    assert out["hintHidden"] is False
    assert out["gone"] is True and out["toast"] is True
    assert str(out["count"]) == "2"
    assert out["before"] == []
    assert out["after"] == [_KICK]
    assert out["toastAfter"] is False


@_NEEDS_NODE
def test_undo_brings_the_guest_back_and_sends_nothing() -> None:
    out = _run(
        """
roster([HOST, LENA, LENA2]);
tapChip('Lena2');
QZ.el('kick-undo-btn').click();
out.back = chipClasses('Lena2') !== null;
advance(10000);
out.sent = sent; out.toast = toastShown();
"""
    )
    assert out == {"back": True, "sent": [], "toast": False}


@_NEEDS_NODE
def test_second_kick_start_button_and_page_close_flush() -> None:
    out = _run(
        """
roster([HOST, LENA, LENA2]);
tapChip('Lena2');
tapChip('Lena');
out.second = sent.map(function (s) { return s[1].player_name; });
QZ.el('start-game-btn').click();
out.start = sent.map(function (s) { return s[0] + ':' + (s[1].player_name || ''); });
tapChip('Lena2');
winListeners.pagehide();
out.close = sent.length;
"""
    )
    assert out["second"] == ["Lena2"]
    assert out["start"] == ["kick_player:Lena2", "kick_player:Lena", "start_game:"]
    assert out["close"] == 4


@_NEEDS_NODE
@pytest.mark.parametrize(
    "then",
    [
        "roster([HOST, LENA]);",  # left on their own
        "roster([{ name: 'Host', connected: true }, LENA, LENA2]);",  # crown lost
        "lobby.dropPendingKick();",  # this phone lost its seat
    ],
)
def test_pending_kick_ends_quietly(then: str) -> None:
    out = _run(
        "roster([HOST, LENA, LENA2]); tapChip('Lena2');"
        + then
        + "advance(10000); out.sent = sent; out.toast = toastShown();"
    )
    assert out == {"sent": [], "toast": False}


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
out.toast = toastShown();
"""
    )
    assert "is-kickable" not in out["lena2"].split()
    assert "is-kickable" not in out["host"].split()
    assert out["hintHidden"] is True
    assert out["toast"] is False


@_NEEDS_NODE
def test_a_crowned_guest_is_not_tappable() -> None:
    out = _run(
        """
roster([HOST, { name: 'Co', is_admin: true, connected: false }, LENA]);
out.co = chipClasses('Co');
"""
    )
    assert "is-kickable" not in out["co"].split()


# --------------------------------------------------------------------------
# Markup, wiring and strings
# --------------------------------------------------------------------------


def test_toast_markup_replaces_the_sheet() -> None:
    html = (_WWW / "player.html").read_text("utf-8")
    assert 'id="kick-sheet"' not in html
    assert 'id="kick-undo-toast"' in html and 'id="kick-undo-btn"' in html
    assert 'data-i18n="admin.kickUndo"' in html
    # Hidden until the lobby script finds a guest away.
    assert re.search(r'<p class="pl-kick-hint hidden" id="pl-kick-hint"', html)


def test_leaving_the_lobby_flushes_and_losing_the_seat_drops() -> None:
    utils = (_JS / "player-utils.js").read_text("utf-8")
    assert "viewId !== 'lobby-view' && lobby && lobby.flushPendingKick" in utils
    core = (_JS / "player-core.js").read_text("utf-8")
    assert core.count("lobby.dropPendingKick()") == 2
    bundle = (_JS / "player.bundle.js").read_text("utf-8")
    assert "window.QuizifyAdminKickUndo =" in bundle


_STRINGS = {
    "de": "Tippe auf einen Gast, um ihn zu entfernen.",
    "en": "Tap a guest to remove them.",
}


@pytest.mark.parametrize("lang", ["de", "en", "es", "fr", "nl"])
def test_strings_in_every_bundle(lang: str) -> None:
    bundle = json.loads((_WWW / "i18n" / f"{lang}.json").read_text("utf-8"))
    assert bundle["lobby"].get("kickHint")
    if lang in _STRINGS:
        assert bundle["lobby"]["kickHint"] == _STRINGS[lang]
    assert "{name}" in bundle["admin"]["kickRemoved"]
    assert bundle["admin"]["kickUndo"] and bundle["admin"]["kickPlayer"]
    for gone in ("kickConfirm", "kickModalTitle", "kickConfirmBtn"):
        assert gone not in bundle["admin"]
