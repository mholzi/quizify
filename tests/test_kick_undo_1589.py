# ruff: noqa: E501
"""Kick with undo on the Lovelace host card (#1589).

Same rules as the admin page (#1585): the row leaves at once, a toast offers
Undo for 5 s, and ``kick_player`` only goes out when that window closes. The
phone's half is in ``test_host_phone_kick_1561``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_CARD = (
    Path(__file__).resolve().parent.parent
    / "custom_components/quizify/www/cards/quizify-host-card.js"
)

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

_HARNESS = r"""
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
var registry = {};
global.HTMLElement = class {
    attachShadow() {
        this.shadowRoot = { innerHTML: '', activeElement: null,
            getElementById: function () { return null; },
            querySelectorAll: function () { return []; },
            querySelector: function () { return null; } };
    }
};
global.window = { customElements: { define: function (n, c) { registry[n] = c; }, get: function () {} },
                  matchMedia: function () { return { matches: false }; } };
global.document = {};
global.location = { origin: 'http://ha', protocol: 'http:', host: 'ha' };
global.fetch = function () { return Promise.reject(new Error('offline')); };
require(%(card)s);

var card = new registry['quizify-host-card']();
var sent = [];
card._status = 'online';
card._ws = { readyState: 1, send: function (s) { sent.push(JSON.parse(s)); }, close: function () {} };
card._config = { mode: 'expanded' };
card._drawQr = function () {};
function P(name) { return { name: name, connected: true, score: 0 }; }
function lobby(names) {
    card._handleMessage({ type: 'game_state', phase: 'LOBBY', players: names.map(P) });
}
function has(name) { return card.shadowRoot.innerHTML.indexOf('data-kick="' + name + '"') !== -1; }
function toast() { return card.shadowRoot.innerHTML.indexOf('class="undo"') !== -1; }
function kick(name) { card._kickWithUndo(name, null); }
var out = {};
%(body)s
console.log(JSON.stringify(out));
"""

_KICK = {"name": "Anna", "from_lobby": True, "type": "kick_player"}


def _run(body: str) -> dict:
    script = _HARNESS % {"card": json.dumps(str(_CARD)), "body": body}
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_the_row_leaves_at_once_and_the_kick_waits_five_seconds() -> None:
    out = _run(
        """
        lobby(['Anna', 'Ben']); kick('Anna');
        out.row = has('Anna'); out.toast = toast();
        advance(4999); out.before = sent.slice();
        advance(1); out.after = sent.slice(); out.rowAfter = has('Anna'); out.toastAfter = toast();
        """
    )
    assert out["row"] is False and out["toast"] is True
    assert out["before"] == []
    assert out["after"] == [_KICK]
    assert out["rowAfter"] is False and out["toastAfter"] is False


def test_undo_restores_the_row() -> None:
    out = _run(
        """
        lobby(['Anna', 'Ben']); kick('Anna'); card._undoKick(); advance(9000);
        out.row = has('Anna'); out.toast = toast(); out.sent = sent;
        """
    )
    assert out == {"row": True, "toast": False, "sent": []}


@pytest.mark.parametrize(
    "then",
    [
        "kick('Ben');",
        "card._startGame();",
        "card._handleMessage({ type: 'game_state', phase: 'QUESTION_ACTIVE', players: [P('Anna')] });",
        "card._flushKick();",  # pagehide
        "card.disconnectedCallback();",
    ],
)
def test_these_send_the_pending_kick_at_once(then: str) -> None:
    out = _run("lobby(['Anna', 'Ben']); kick('Anna');" + then + "out.first = sent[0];")
    assert out["first"] == _KICK


@pytest.mark.parametrize(
    "then",
    [
        "card._handleMessage({ type: 'player_left', players: [P('Ben')] });",
        "card._handleMessage({ type: 'game_reset' });",
    ],
)
def test_these_end_it_without_a_send(then: str) -> None:
    out = _run(
        "lobby(['Anna', 'Ben']); kick('Anna');"
        + then
        + "advance(9000); out.sent = sent; out.toast = toast();"
    )
    assert out == {"sent": [], "toast": False}


def test_the_confirm_sheet_no_longer_handles_kicks() -> None:
    text = _CARD.read_text("utf-8")
    assert 'data-ask="kick"' not in text
    assert "admin.kickConfirm" not in text and "admin.kickModalTitle" not in text
    assert "window[method]('pagehide', this._flushKick)" in text
