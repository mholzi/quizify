"""The host card's socket gets the stall watchdog the other surfaces have (#1452).

#1035: the admin page and the TV froze on a Lightning question because their
sockets went half-open and neither page noticed. ``createSocket`` got a stall
watchdog then; the Lovelace host card opens its own socket and was left out.
Same rule here: while a Lightning question is live (between ``lightning_question``
and ``lightning_recap``), five seconds without any frame drops the socket and
takes the card's normal reconnect path.

The card is loaded into node with a stub DOM/WebSocket and a fake clock.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
CARD_JS = (
    REPO / "custom_components" / "quizify" / "www" / "cards" / "quizify-host-card.js"
)

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_SCRIPT = r"""
const fs = require('fs');
let now = 0;
Date.now = () => now;
let intervals = [];
global.setInterval = (fn) => { intervals.push(fn); return intervals.length; };
global.clearInterval = (id) => { intervals[id - 1] = null; };
global.setTimeout = (fn) => 0;
global.clearTimeout = () => {};
const tickClock = (ms) => { now += ms; intervals.forEach(fn => { if (fn) fn(); }); };
let sockets = [];
class FakeWS {
    constructor(url) {
        this.url = url; this.readyState = 0; this.sent = []; sockets.push(this);
    }
    send(d) { this.sent.push(JSON.parse(d)); }
    close() { this.readyState = 3; this.closeCalled = true; }
    open() { this.readyState = 1; if (this.onopen) this.onopen(); }
}
class HTMLElement {
    attachShadow() {
        this.shadowRoot = { innerHTML: '', querySelector() { return null; },
            querySelectorAll() { return []; }, getElementById() { return null; } };
        return this.shadowRoot;
    }
}
const registry = {};
global.HTMLElement = HTMLElement;
global.WebSocket = FakeWS;
global.location = { protocol: 'http:', host: 'ha.local' };
global.document = { createElement() { return {}; }, head: { appendChild() {} } };
global.window = global;
window.customElements = {
    get(t) { return registry[t]; }, define(t, c) { registry[t] = c; },
};
window.QuizifyUtils = { readAdminToken() { return 'tok'; }, writeAdminToken() {} };
window.customCards = [];
eval(fs.readFileSync(PATH, 'utf8'));

const tick = () => new Promise(r => { process.nextTick(r); });
const frame = (ws, type) => ws.onmessage({ data: JSON.stringify({ type }) });

async function scenario(frames, silentMs, perSecond) {
    intervals = []; sockets = []; now = 0;
    const Card = registry['quizify-host-card'];
    const card = new Card();
    card.connectedCallback();
    await tick(); await tick();
    const ws = sockets[0];
    ws.open();
    frames.forEach(t => frame(ws, t));
    for (let t = 0; t < silentMs; t += 1000) {
        tickClock(1000);
        if (perSecond) frame(ws, perSecond);
    }
    const dropped = card._ws === null;
    const closed = !!ws.closeCalled;
    // A late close from the dead socket must not do anything more.
    if (ws.onclose) ws.onclose();
    return { dropped, closed, status: card._status };
}

(async () => {
    console.log(JSON.stringify({
        stalled: await scenario(['lightning_question'], 6000),
        before: await scenario(['lightning_question'], 4000),
        ticking: await scenario(['lightning_question'], 10000, 'lightning_tick'),
        splash: await scenario(['lightning_splash'], 10000),
        recap: await scenario(['lightning_question', 'lightning_recap'], 10000),
        idle: await scenario([], 10000),
    }));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def result() -> dict:
    script = _SCRIPT.replace("PATH", json.dumps(str(CARD_JS)))
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


@_NEEDS_NODE
def test_silent_live_lightning_question_drops_the_socket(result: dict) -> None:
    assert result["stalled"] == {"dropped": True, "closed": True, "status": "offline"}


@_NEEDS_NODE
def test_silence_shorter_than_the_window_is_left_alone(result: dict) -> None:
    assert result["before"]["dropped"] is False
    assert result["before"]["closed"] is False


@_NEEDS_NODE
def test_a_ticking_round_is_left_alone(result: dict) -> None:
    assert result["ticking"]["dropped"] is False


@_NEEDS_NODE
@pytest.mark.parametrize("name", ["splash", "recap", "idle"])
def test_silence_outside_a_live_question_is_left_alone(
    result: dict, name: str
) -> None:
    """The splash holds for seconds without a frame; the recap and the lobby
    are quiet by design. Only the live question stretch is guarded."""
    assert result[name]["dropped"] is False
