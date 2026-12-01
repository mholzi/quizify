"""A tap whose send() was refused must not lock the UI (#1314).

player-core ``send()`` returns False (and toasts "Reconnecting...") when the
socket is not open. The answer, wager, hot-seat and lightning handlers used to
lock the screen regardless, so the guest saw "Submitted" for a move that never
left the phone. These tests run the real modules against the DOM stub with a
send() that refuses (socket down) and one that accepts, so the stub models both
sides.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_WWW = _REPO / "custom_components" / "quizify" / "www"
_JS = _WWW / "js"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_SCRIPT = """
require({stub});
QZ.els([
    'hotseat-panel', 'hotseat-title', 'hotseat-hint', 'hotseat-bank',
    'hotseat-bid-stage', 'hotseat-bet-stage', 'hotseat-bid-btn',
    'hotseat-bid-count', 'hotseat-slider', 'hotseat-value',
    'hotseat-bet-slider', 'hotseat-bet-value', 'hotseat-bet-will',
    'hotseat-bet-wont', 'hotseat-bet-place', 'hotseat-result-stage',
    'question-text', 'question-category', 'answer-buttons',
    'answers-container', 'estimate-container', 'submitted-confirmation',
    'wager-panel', 'wager-slider', 'wager-submit-btn', 'wager-panel-title',
    'wager-panel-hint', 'wager-panel-timeout-note', 'lightning-answered'
]);
QZ.load({utils_js});
QZ.load({render_shared});
QZ.load({player_utils});
QZ.load({player_game});
QZ.load({hotseat});
QZ.load({lightning});

var G = window.QuizifyPlayerGame;
var HS = window.QuizifyPlayerHotSeat;
var LT = window.QuizifyPlayerLightning;
var open = false;
var sent = [];
function sendFn(type, payload) {{
    if (!open) return false;
    sent.push(type);
    return true;
}}
window.QuizifyPlayer = {{ send: sendFn }};
window.QuizifyPlayerUtils.state.playerName = 'Anna';
LT.setSend(sendFn);

var grid = document.getElementById('answer-buttons');
var btns = [];
for (var i = 0; i < 3; i++) {{
    var b = QZ.el('answer-btn-' + i);
    b.tagName = 'BUTTON';
    b.className = 'answer-btn';
    b.dataset = {{ index: String(i) }};
    grid.appendChild(b);
    btns.push(b);
}}
function anyDisabled() {{ return btns.some(function (x) {{ return !!x.disabled; }}); }}
function reset() {{ btns.forEach(function (x) {{ x.disabled = false; }}); }}
function count(type) {{ return sent.filter(function (t) {{ return t === type; }}).length; }}
function el(id) {{ return document.getElementById(id); }}

var lb = [0, 1].map(function (n) {{
    var x = QZ.el('lb' + n);
    x.tagName = 'BUTTON';
    x.setAttribute('data-lightning-answer', String(n));
    return x;
}});
LT.init();

var out = {{}};
for (var pass = 0; pass < 2; pass++) {{
    open = pass === 1;
    sent.length = 0;
    var r = {{}};

    // normal answer: tap, then tap again
    reset();
    G.resetSubmissionState();
    G.handleAnswerClick(1, sendFn);
    r.answerLocked = anyDisabled();
    r.answerConfirm = !el('submitted-confirmation').classList.contains('hidden');
    G.handleAnswerClick(2, sendFn);
    r.answerSends = count('submit_answer');

    // wager
    el('wager-slider').value = '30';
    G.renderWagerWindow({{ round_num: pass + 1, player_score: 100 }});
    el('wager-slider').value = '30';
    el('wager-submit-btn').onclick();
    r.wagerLocked = !!el('wager-submit-btn').disabled;
    el('wager-submit-btn').onclick();
    r.wagerSends = count('submit_wager');

    // hot-seat seat answer
    reset();
    HS.handleQuestion({{ question: 'Q', you_are_seated: true, answers: ['a', 'b', 'c'] }});
    HS.handleSeatAnswerClick(0);
    r.seatLocked = anyDisabled();
    HS.handleSeatAnswerClick(0);
    r.seatSends = count('hot_seat_answer');

    // hot-seat bid
    HS.handleAuctionYou({{ score: 100 }});
    el('hotseat-bid-btn').onclick();
    r.bidLocked = !!el('hotseat-bid-btn').disabled;
    el('hotseat-bid-btn').onclick();
    r.bidSends = count('hot_seat_bid');

    // lightning
    el('lightning-answered').classList.add('hidden');
    lb[0].click();
    r.lightningLocked = !!lb[0].disabled;
    r.lightningAnswered = !el('lightning-answered').classList.contains('hidden');
    lb[1].click();
    r.lightningSends = count('lightning_answer');

    out[open ? 'up' : 'down'] = r;
}}
console.log(JSON.stringify(out));
"""


def _run() -> dict:
    script = _SCRIPT.format(
        stub=json.dumps(str(_STUB)),
        utils_js=json.dumps(str(_JS / "utils.js")),
        render_shared=json.dumps(str(_JS / "render-shared.js")),
        player_utils=json.dumps(str(_JS / "player-utils.js")),
        player_game=json.dumps(str(_JS / "player-game.js")),
        hotseat=json.dumps(str(_JS / "player-hotseat.js")),
        lightning=json.dumps(str(_JS / "player-lightning.js")),
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


_KEYS = ("answer", "wager", "seat", "bid", "lightning")


@_NEEDS_NODE
@pytest.mark.parametrize("key", _KEYS)
def test_refused_send_locks_nothing_and_can_be_retried(key: str) -> None:
    down = _run()["down"]

    assert down[f"{key}Sends"] == 0
    assert down[f"{key}Locked"] is False, (
        f"{key}: send() was refused (socket down) yet the UI locked"
    )


@_NEEDS_NODE
def test_refused_answer_shows_no_confirmation() -> None:
    down = _run()["down"]

    assert down["answerConfirm"] is False
    assert down["lightningAnswered"] is False


@_NEEDS_NODE
@pytest.mark.parametrize("key", _KEYS)
def test_delivered_send_still_locks_and_sends_once(key: str) -> None:
    up = _run()["up"]

    assert up[f"{key}Locked"] is True
    assert up[f"{key}Sends"] == 1
