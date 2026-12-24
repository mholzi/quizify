# ruff: noqa: E501
"""#1576: the host phone's Start button must not stay on "Starting..."."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent
_JS = _ROOT.parent / "custom_components" / "quizify" / "www" / "js"

_SCRIPT = """
require(%(stub)s);
var btn = QZ.el('start-game-btn');
btn.innerHTML = '<span>Start game</span>';
btn.disabled = false;
var clickFn = null;
btn.addEventListener = function (type, fn) { if (type === 'click') clickFn = fn; };
window.QuizifyPlayerUtils = { state: { playerName: 'Host', ws: { readyState: 1 } }, setupCollapsibles: function () {} };
global.WebSocket = { OPEN: 1 };
QZ.load(%(utils)s);
var pu = window.QuizifyPlayerUtils;
pu.state.playerName = 'Host';
pu.state.ws = { readyState: 1 };
QZ.load(%(lobby)s);
window.QuizifyPlayerLobby.init(function () {});
clickFn();
pu.showView('lobby-view');
var pending = { disabled: btn.disabled, html: btn.innerHTML };
pu.showView('game-view');
pu.showView('lobby-view');
console.log(JSON.stringify({ pending: pending, second: { disabled: btn.disabled, html: btn.innerHTML } }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_start_button_reads_start_game_in_the_second_lobby() -> None:
    script = _SCRIPT % {
        "stub": json.dumps(str(_ROOT / "fixtures" / "dom_stub.js")),
        "utils": json.dumps(str(_JS / "player-utils.js")),
        "lobby": json.dumps(str(_JS / "player-lobby.js")),
    }
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    # Still pending while the lobby is on screen, so no double tap.
    assert out["pending"]["disabled"] is True
    assert "admin.starting" in out["pending"]["html"] or "Starting" in out["pending"]["html"]
    assert out["second"] == {"disabled": False, "html": "<span>Start game</span>"}
