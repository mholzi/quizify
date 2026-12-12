# ruff: noqa: E501
"""``?admin=true`` only asks for the crown; the server's answer is the truth (#1445).

Since v1.30.0 the server crowns a claim only against a valid admin token. A
host whose browser lost its token used to keep ``state.isAdmin = true`` from the
URL flag, so Start / Skip / Next and the admin bars sat on the page and every
tap came back ``ADMIN_REQUIRED``, with the lobby Start button stuck on
"Starting...". Now ``joined`` / ``reconnected`` set the flag from ``is_admin``
(false when absent), and ``ADMIN_REQUIRED`` gives the Start button back.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify.game.state import QuizifyGameState
from custom_components.quizify.server import join_handlers
from custom_components.quizify.server.connection import ConnectionManager
from custom_components.quizify.server.websocket import QuizifyWebSocketHandler

_JS = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www" / "js"

_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _node(script: str) -> dict:
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


def _core() -> str:
    return (_JS / "player-core.js").read_text("utf-8")


def _fn(source: str, start: str) -> str:
    a = source.index(start)
    return source[a : source.index("\n    }\n", a) + len("\n    }\n")]


def _joined_cases() -> str:
    source = _core()
    a = source.index("            case 'joined':")
    b = source.index("                // #1193: seated;", a)
    return source[a:b]


_JOINED = """
var state = { isAdmin: true, playerName: 'Host' };
var pu = { saveSession: function () {} };
function endJoinPending() {}
function hideJoinHint() {}
function handle(msg) {
  switch (msg.type) {
%(cases)s
      break;
  }
}
var out = {};
handle({ type: 'joined', player_id: 'Host', is_admin: false });
out.joinedDenied = state.isAdmin;
state.isAdmin = true;
handle({ type: 'reconnected', player_id: 'Host' });
out.reconnectedAbsent = state.isAdmin;
handle({ type: 'joined', player_id: 'Host', is_admin: true });
out.joinedGranted = state.isAdmin;
console.log(JSON.stringify(out));
"""


@_NEEDS_NODE
def test_a_denied_crown_drops_the_host_flag_and_a_granted_one_keeps_it() -> None:
    out = _node(_JOINED % {"cases": _joined_cases()})
    assert out == {
        "joinedDenied": False,
        "reconnectedAbsent": False,
        "joinedGranted": True,
    }


_REARM = """
var state = { joinPending: false, playerName: 'Host' };
var els = {};
var game = null, team = null;
var pu = { showToast: function (m) { toasts.push(m); } };
var toasts = [];
function _t() { return function (k) { return k; }; }
var rearmed = 0;
var lobby = { rearmStartButton: function () { rearmed++; } };
%(handle_error)s
handleError({ code: 'ADMIN_REQUIRED', message: 'no' });
handleError({ code: 'NAME_TAKEN' });
console.log(JSON.stringify({ rearmed: rearmed }));
"""


@_NEEDS_NODE
def test_admin_required_rearms_the_start_button() -> None:
    out = _node(_REARM % {"handle_error": _fn(_core(), "    function handleError(msg) {")})
    assert out == {"rearmed": 1}


_START = """
require(%(stub)s);
var btn = QZ.el('start-game-btn');
btn.innerHTML = '<span>Start game</span>';
btn.disabled = false;
QZ.el('admin-controls');
var clickFn = null;
btn.addEventListener = function (t, fn) { clickFn = fn; };
global.WebSocket = { OPEN: 1 };
var puBase = { state: { ws: { readyState: 1 } } };
window.QuizifyPlayerUtils = new Proxy(puBase, { get: function (t, k) {
  return k in t ? t[k] : function () {};
} });
QZ.load(%(lobby)s);
var lobby = window.QuizifyPlayerLobby;
lobby.init(function () {});
clickFn();
var during = { disabled: btn.disabled, html: btn.innerHTML };
lobby.rearmStartButton();
console.log(JSON.stringify({ during: during, after: { disabled: btn.disabled, html: btn.innerHTML } }));
"""


@_NEEDS_NODE
def test_rearm_puts_the_start_button_back() -> None:
    stub = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"
    script = _START % {
        "stub": json.dumps(str(stub)),
        "lobby": json.dumps(str(_JS / "player-lobby.js")),
    }
    try:
        out = _node(script)
    except subprocess.CalledProcessError as exc:  # pragma: no cover
        pytest.fail(exc.stderr)
    assert out["during"]["disabled"] is True
    assert "admin.starting" in out["during"]["html"]
    assert out["after"] == {"disabled": False, "html": "<span>Start game</span>"}


class _FakeRuntime:
    def create_background_task(self, coro, name):
        return self.create_task(coro)

    def create_task(self, coro):
        import asyncio

        return asyncio.ensure_future(coro)

    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


@pytest.mark.asyncio
@pytest.mark.parametrize("is_admin", [True, False])
async def test_the_reconnected_frame_carries_the_crown(
    tmp_path: Path, is_admin: bool
) -> None:
    game = QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")
    handler = QuizifyWebSocketHandler(
        runtime=_FakeRuntime(tmp_path), game_state_provider=lambda: game
    )
    handler._conn = ConnectionManager(_FakeRuntime(tmp_path), lambda: game)
    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    game.add_player("Host", handler._conn.connection_id(ws))
    game.get_player("Host").is_admin = is_admin
    token = handler._conn.tokens.issue("Host")
    sent: list[dict] = []

    async def _send(_ws, payload) -> None:  # noqa: ANN001
        sent.append(payload)

    handler._conn.send = _send  # type: ignore[assignment]
    handler._conn.broadcast = AsyncMock()  # type: ignore[assignment]

    await join_handlers.handle_reconnect(
        handler, ws, {"session_token": token}, game
    )

    frame = next(m for m in sent if m.get("type") == "reconnected")
    assert frame["is_admin"] is is_admin
