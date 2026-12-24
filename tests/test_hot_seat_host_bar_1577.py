"""The settled Hot Seat shows the button its hint names (#1577).

The live ``hot_seat_result`` frame only hid Pause, so the host's bar kept the
chair question's "Reveal" while the hint said "Next question".
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_WWW = _REPO / "custom_components" / "quizify" / "www"
_CORE = _WWW / "js" / "player-core.js"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"


def _function(name: str) -> str:
    source = _CORE.read_text("utf-8")
    start = source.index(f"    function {name}(")
    return source[start : source.index("\n    }\n", start) + len("\n    }\n")]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("is_admin", [True, False])
def test_settled_bar_offers_next_and_not_reveal(is_admin: bool) -> None:
    script = f"""
require({json.dumps(str(_STUB))});
var state = {{ isAdmin: {json.dumps(is_admin)} }};
var ids = ['admin-control-bar', 'next-round-admin-btn', 'skip-question-btn',
           'pause-game-btn', 'resume-game-btn'];
ids.forEach(function (id) {{ QZ.el(id); }});
// What the chair's question leaves behind.
QZ.el('next-round-admin-btn').classList.add('hidden');
{_function("setHostPause")}
{_function("setSettledHotSeatHostBar")}
setSettledHotSeatHostBar();
var out = {{}};
ids.forEach(function (id) {{ out[id] = !QZ.el(id).classList.contains('hidden'); }});
console.log(JSON.stringify(out));
"""
    run = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )

    assert json.loads(run.stdout) == {
        "admin-control-bar": is_admin,
        "next-round-admin-btn": is_admin,
        "skip-question-btn": False,
        "pause-game-btn": False,
        "resume-game-btn": False,
    }


def test_the_live_result_frame_sets_that_bar() -> None:
    case = _CORE.read_text("utf-8").split("case 'hot_seat_result':", 1)[1]

    assert "setSettledHotSeatHostBar();" in case.split("break;", 1)[0]


@pytest.mark.parametrize("lang", ["en", "de", "es", "fr", "nl"])
def test_the_hint_names_the_button_label(lang: str) -> None:
    data = json.loads((_WWW / "i18n" / f"{lang}.json").read_text("utf-8"))
    html = (_WWW / "player.html").read_text("utf-8")
    button = html.split('id="next-round-admin-btn"', 1)[1].split("</button>", 1)[0]
    key = re.findall(r'class="control-label" data-i18n="admin\.(\w+)"', button)

    assert key == ["nextQuestion"]
    assert data["admin"][key[0]] in data["hotSeat"]["hostSettled"]
