"""The Lovelace host card offers 'Next game' at the finale (#1436).

'Next game' (back_to_lobby, everyone stays in) is the primary action; the old
'Play again' (same settings) becomes the secondary button below it.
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
I18N = REPO / "custom_components" / "quizify" / "www" / "i18n"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_HEAD = r"""
const fs = require('fs');
const sockets = [];
const timers = [];
class FakeWS {
    constructor(url) { this.url = url; this.readyState = 0; this.sent = []; sockets.push(this); }
    send(d) { this.sent.push(JSON.parse(d)); }
    close() { this.readyState = 3; }
    open() { this.readyState = 1; if (this.onopen) this.onopen(); }
    fireClose() { this.readyState = 3; if (this.onclose) this.onclose(); }
}
class HTMLElement {
    attachShadow() {
        this.shadowRoot = {
            innerHTML: '',
            querySelector() { return null; },
            querySelectorAll() { return []; },
            getElementById() { return null; },
        };
        return this.shadowRoot;
    }
}
const registry = {};
global.HTMLElement = HTMLElement;
global.WebSocket = FakeWS;
global.location = { protocol: 'http:', host: 'ha.local', origin: 'http://ha.local' };
global.document = {
    hidden: false,
    createElement() { return { dataset: {}, addEventListener() {} }; },
    head: { appendChild() {} },
    querySelector() { return null; },
};
global.window = global;
window.customElements = { get(t) { return registry[t]; }, define(t, c) { registry[t] = c; } };
window.QuizifyUtils = { readAdminToken() { return 'tok'; }, writeAdminToken() {} };
window.customCards = [];
const realSetTimeout = setTimeout;
global.setTimeout = (fn, ms) => { timers.push(ms); return timers.length; };
global.clearTimeout = () => {};
eval(fs.readFileSync(PATH, 'utf8'));

const tick = () => new Promise(r => realSetTimeout(r, 0));
const LOBBY = { type: 'game_state', phase: 'LOBBY', round: 0, total_rounds: 10, players: [] };
const GAME = { type: 'game_state', phase: 'ANSWER_REVEAL', round: 4, total_rounds: 10,
               players: [{ name: 'Lena', connected: true, score: 2300 }],
               leaderboard: [{ name: 'Lena', score: 2300 }] };

async function card(mode) {
    sockets.length = 0;
    const Card = registry['quizify-host-card'];
    const c = new Card();
    c.setConfig({ mode: mode || 'expanded' });
    c.connectedCallback();
    await tick();
    sockets[0].open();
    return c;
}
const send = (c, f) => sockets[sockets.length - 1].onmessage({ data: JSON.stringify(f) });
const html = c => c.shadowRoot.innerHTML;


(async () => {
    const out = {};
    const FINALE = { type: 'game_state', phase: 'FINALE', round: 10, total_rounds: 10,
        players: [{ name: 'Lena', connected: true, score: 2300 }],
        leaderboard: [{ name: 'Lena', score: 2300 }] };
    for (const mode of ['compact', 'expanded']) {
        let c = await card(mode);
        send(c, FINALE);
        const h = html(c);
        out[mode] = {
            primary: /id="primary">Next game<small class="sub">Everyone stays in<\/small><\/button>/.test(h),
            playAgain: h.includes('<button data-msg="play_again">Play again</button>'),
            order: h.indexOf('id="primary"') < h.indexOf('data-msg="play_again"'),
            primaryMsg: c._primary().msg,
        };
        c._hostStep(c._primary().msg);
        out[mode].sent = sockets[0].sent.map(f => f.type).filter(t => t !== 'admin_auth' && t !== 'admin_connect');
    }
    // not in the finale: no Play again button, no subtitle
    let c = await card('compact');
    send(c, { type: 'game_state', phase: 'ANSWER_REVEAL', round: 4, total_rounds: 10, players: [] });
    out.reveal = { playAgain: html(c).includes('play_again'), sub: html(c).includes('class="sub"') };
    // offline: both disabled
    c = await card('compact');
    send(c, FINALE);
    sockets[0].fireClose();
    out.offline = { primary: html(c).includes('id="primary" disabled'),
                    playAgain: html(c).includes('data-msg="play_again" disabled') };
    console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def result() -> dict:
    script = _HEAD.replace("PATH", json.dumps(str(CARD_JS)))
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("mode", ["compact", "expanded"])
def test_next_game_is_primary_and_play_again_secondary(
    result: dict, mode: str
) -> None:
    r = result[mode]
    assert r["primary"], "primary should read 'Next game' with its subtitle"
    assert r["playAgain"] and r["order"]
    assert r["primaryMsg"] == "back_to_lobby"
    assert r["sent"] == ["back_to_lobby"]


def test_the_extra_button_is_finale_only(result: dict) -> None:
    assert result["reveal"] == {"playAgain": False, "sub": False}


def test_both_finale_buttons_lock_offline(result: dict) -> None:
    assert result["offline"] == {"primary": True, "playAgain": True}


def test_card_keys_point_at_the_host_page_strings() -> None:
    text = CARD_JS.read_text(encoding="utf-8")
    assert "nextGame: 'admin.nextGame'" in text
    assert "nextGameSub: 'admin.nextGameSub'" in text
    for lang in ("en", "de", "es", "fr"):
        data = json.loads((I18N / f"{lang}.json").read_text(encoding="utf-8"))
        assert data["admin"]["nextGame"] and data["admin"]["nextGameSub"]
