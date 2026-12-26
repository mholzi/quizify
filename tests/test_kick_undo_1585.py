"""Kicking a guest: gone at once, 5 s to undo (#1585).

The console used to ask first (#480's sheet). Now the row slides out on the
tap, a toast offers Undo for 5 s, and ``kick_player`` only leaves once that
window has closed. The window closes early when the host kicks a second
guest, when the game starts, or when the page goes away; a guest who leaves
on their own ends it without a send.

The behaviour lives in ``admin/kick-undo.js``. These tests run that panel
under node with a fake clock and a minimal DOM, so the timing rules are
checked for real, not read off the source.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"
_ADMIN = _WWW / "js" / "admin.js"
_SETUP = _WWW / "js" / "admin" / "setup.js"
_PANEL = _WWW / "js" / "admin" / "kick-undo.js"

_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _block() -> str:
    return _PANEL.read_text("utf-8")


_HARNESS = r"""
var BLOCK = %(block)s;
var SCENARIO = %(scenario)s;
var REDUCE = %(reduce)s;

var now = 0, timers = [], nextId = 1;
function fakeSetTimeout(fn, ms) { var t = { id: nextId++, fn: fn, at: now + (ms || 0) }; timers.push(t); return t.id; }
function fakeClearTimeout(id) { timers = timers.filter(function (t) { return t.id !== id; }); }
function fakeSetInterval() { return nextId++; }
function fakeClearInterval() {}
function advance(ms) {
    var until = now + ms;
    for (;;) {
        var due = timers.filter(function (t) { return t.at <= until; })
            .sort(function (a, b) { return a.at - b.at || a.id - b.id; })[0];
        if (!due) break;
        timers = timers.filter(function (t) { return t !== due; });
        now = due.at;
        due.fn();
    }
    now = until;
}
var FakeDate = { now: function () { return now; } };

function classList() {
    var s = new Set();
    return { add: function (c) { s.add(c); }, remove: function (c) { s.delete(c); },
             contains: function (c) { return s.has(c); } };
}
function el(id) {
    return { id: id, classList: classList(), textContent: '', children: [], offsetWidth: 1,
             appendChild: function (n) { this.children.push(n); },
             focus: function () { log.push('focus:' + id); } };
}
var log = [];
var nodes = { 'kick-undo-toast': el('kick-undo-toast'), 'kick-undo-text': el('kick-undo-text'),
              'kick-undo-count': el('kick-undo-count') };
nodes['kick-undo-toast'].classList.add('hidden');
// One card per guest; the kick button finds its card through closest().
var cards = {};
function card(name) {
    if (!cards[name]) {
        var c = el('card-' + name);
        var b = el('kick-' + name);
        b.getAttribute = function () { return name; };
        b.closest = function () { return c; };
        c.querySelector = function () { return b; };
        c.btn = b;
        cards[name] = c;
    }
    return cards[name];
}
var els = { lobbyPlayerChips: { querySelectorAll: function () {
    return Object.keys(cards).map(function (n) { return cards[n].btn; });
} } };
var document = {
    getElementById: function (id) { return nodes[id] || null; },
    createElement: function (tag) { return { tag: tag, textContent: '' }; },
    createTextNode: function (t) { return { text: t }; }
};
var winListeners = {};
var rerenders = 0;
var window = {
    matchMedia: function () { return { matches: REDUCE }; },
    addEventListener: function (ev, fn) { winListeners[ev] = fn; },
    QuizifyAdminSetup: { rerenderLobbyPlayers: function () { rerenders++; } }
};
var handlers = {};
function on(id, ev, fn) { handlers[id] = fn; }
var sent = [];
function send(type, payload) { sent.push([type, payload.player_name]); return true; }
function _t() { return null; }

new Function(
    'document', 'window', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date',
    BLOCK
)(document, window, fakeSetTimeout, fakeClearTimeout, fakeSetInterval, fakeClearInterval, FakeDate);
var api = window.QuizifyAdminKickUndo;
api.bind({ els: els, _t: _t, on: on, send: send });
api.run1();

var out = {};
function toastShown() { return !nodes['kick-undo-toast'].classList.contains('hidden'); }
function snap(tag) {
    out[tag] = { sent: sent.slice(), pending: api.pendingKickName(), toast: toastShown(),
                 rerenders: rerenders };
}
SCENARIO(api);
console.log(JSON.stringify(out));
"""


def _run(scenario: str, *, reduce: bool = False) -> dict:
    script = _HARNESS % {
        "block": json.dumps(_block()),
        "scenario": "function (api) {\n" + scenario + "\n}",
        "reduce": "true" if reduce else "false",
    }
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


@_NEEDS_NODE
def test_the_kick_waits_out_the_five_seconds() -> None:
    out = _run(
        """
        api.kickWithUndo('Anna', card('Anna').btn);
        snap('tap');
        advance(4999); snap('before');
        advance(1); snap('after');
        """
    )
    assert out["tap"]["sent"] == [] and out["tap"]["pending"] == "Anna" and out["tap"]["toast"]
    assert out["before"]["sent"] == []
    assert out["after"]["sent"] == [["kick_player", "Anna"]]
    assert out["after"]["pending"] is None and not out["after"]["toast"]


@_NEEDS_NODE
def test_undo_cancels_the_kick_and_brings_the_row_back() -> None:
    out = _run(
        """
        api.kickWithUndo('Anna', card('Anna').btn);
        advance(1000);
        var before = rerenders;
        handlers['kick-undo-btn']();
        out.repainted = rerenders > before;
        out.returning = cards['Anna'].classList.contains('is-returning');
        advance(10000); snap('later');
        """
    )
    assert out["later"]["sent"] == [] and out["later"]["pending"] is None
    assert not out["later"]["toast"]
    assert out["repainted"] and out["returning"]


@_NEEDS_NODE
def test_a_second_kick_sends_the_first_at_once() -> None:
    out = _run(
        """
        api.kickWithUndo('Anna', card('Anna').btn);
        advance(2000);
        api.kickWithUndo('Lena', card('Lena').btn);
        snap('second');
        advance(5000); snap('end');
        """
    )
    assert out["second"]["sent"] == [["kick_player", "Anna"]]
    assert out["second"]["pending"] == "Lena" and out["second"]["toast"]
    assert out["end"]["sent"] == [["kick_player", "Anna"], ["kick_player", "Lena"]]


@_NEEDS_NODE
def test_game_start_and_page_close_send_the_pending_kick_first() -> None:
    out = _run(
        """
        api.kickWithUndo('Anna', card('Anna').btn);
        api.flushPendingKick();
        snap('start');
        advance(6000); snap('noDouble');
        api.kickWithUndo('Lena', card('Lena').btn);
        winListeners.pagehide();
        snap('close');
        """
    )
    assert out["start"]["sent"] == [["kick_player", "Anna"]] and not out["start"]["toast"]
    assert out["noDouble"]["sent"] == [["kick_player", "Anna"]]
    assert out["close"]["sent"] == [["kick_player", "Anna"], ["kick_player", "Lena"]]


@_NEEDS_NODE
def test_a_guest_who_leaves_alone_ends_it_quietly() -> None:
    out = _run(
        """
        api.kickWithUndo('Anna', card('Anna').btn);
        api.dropPendingKick();
        snap('left');
        advance(10000); snap('later');
        """
    )
    assert out["left"]["sent"] == [] and not out["left"]["toast"] and out["left"]["pending"] is None
    assert out["later"]["sent"] == []


@_NEEDS_NODE
def test_the_row_slides_out_unless_motion_is_reduced() -> None:
    script = """
        api.kickWithUndo('Anna', card('Anna').btn);
        out.kicking = cards['Anna'].classList.contains('is-kicking');
        out.rerenderAtTap = rerenders;
        advance(200);
        out.rerenderAfterSlide = rerenders;
        handlers['kick-undo-btn']();
        out.returning = cards['Anna'].classList.contains('is-returning');
    """
    moving = _run(script)
    assert moving["kicking"] and moving["rerenderAtTap"] == 0 and moving["rerenderAfterSlide"] == 1
    assert moving["returning"]
    still = _run(script, reduce=True)
    assert not still["kicking"] and still["rerenderAtTap"] == 1
    assert not still["returning"]


@_NEEDS_NODE
def test_the_toast_names_the_guest_as_text() -> None:
    out = _run(
        """
        api.kickWithUndo('<img src=x>', card('<img src=x>').btn);
        var kids = nodes['kick-undo-text'].children;
        out.bold = kids.filter(function (k) { return k.tag === 'b'; }).map(function (k) { return k.textContent; });
        out.rest = kids.filter(function (k) { return k.text; }).map(function (k) { return k.text; });
        out.count = nodes['kick-undo-count'].textContent;
        """
    )
    assert out["bold"] == ["<img src=x>"] and out["rest"] == [" removed"]
    assert out["count"] == "5"


def test_the_lobby_and_start_honour_the_pending_kick() -> None:
    """setup.js hides the pending guest, drops the kick when they left on
    their own, and sends it before start_game; admin.js sends it when the
    phase leaves the lobby."""
    setup = _SETUP.read_text("utf-8")
    assert "_c.pendingKickName()" in setup and "_c.dropPendingKick()" in setup
    start = setup.index("function doStartGameNoJoin()")
    body = setup[start : setup.index("}", setup.index("_c.send('start_game'", start))]
    assert body.index("_c.flushPendingKick()") < body.index("_c.send('start_game'")
    core = _ADMIN.read_text("utf-8")
    setter = re.search(r"set currentPhase\(v\) \{(.*?)\n        \},", core, re.S)
    assert setter and "QuizifyAdminKickUndo.flushPendingKick()" in setter.group(1)


def test_reduced_motion_holds_the_row_and_the_ring_still() -> None:
    css = (_WWW / "css" / "src" / "07-player.css").read_text("utf-8")
    block = css[css.index("@media (prefers-reduced-motion: reduce) {\n    .lobby-e-row-card.is-kicking") :][:300]
    assert ".kick-undo-toast.is-counting .kick-undo-ring-fill" in block and "animation: none" in block
