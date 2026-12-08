"""The "Next game" card follows "Change packs" (#1402).

#1395 made the card prefer the lobby snapshot's ``next_game_packs`` (what a
phone-lobby start replays). After the host re-picks packs on the setup form,
the admin Start sends that form, so the stale snapshot must stop winning.
The real functions run under node against a card whose ``dataset`` coerces
values to strings like a real DOMStringMap.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.admin_sources import ADMIN_SOURCES, NODE_PRELUDE
from tests.test_not_host_page_1053 import _block

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_SCRIPT = r"""
%(prelude)s
function _t(key, params) { return key + ':' + params.packs; }
var selectedCategory = 'multi', selectedCategories = [];
// Real _selectedCategoryNames reads chips; here a slug is its own name.
function _selectedCategoryNames(slugs) {
    var v = slugs || selectedCategories;
    return v.map(function (s) { return s[0].toUpperCase() + s.slice(1); });
}
var els = {};
var views = {
    finale: null,
    lobby: { classList: { contains: function () { return true; } } },
    game: { classList: { contains: function () { return false; } } }
};
var currentPhase, _adminJoinedAs = null, _redirecting = false;
var QuizifyUtils = { writeAdminToken: function () {} };
var sessionStorage = {
    getItem: function () { return null; }, removeItem: function () {}
};
function showView() {}
function handleFinale() {}
function redirectToPlayer() {}
function _rosterHasName() { return false; }
function mkDataset() {
    var store = {};
    return new Proxy(store, {
        set: function (t, k, v) { t[k] = String(v); return true; },
        deleteProperty: function (t, k) { delete t[k]; return true; }
    });
}
var cls = new Set(['hidden']);
var card = { dataset: mkDataset(), classList: {
    contains: function (c) { return cls.has(c); },
    add: function (c) { cls.add(c); },
    toggle: function (c, on) {
        if (on) cls.add(c); else cls.delete(c);
    }
} };
var textEl = { attrs: {}, textContent: '', setAttribute: function () {} };
var document = { getElementById: function (id) {
    if (id === 'lobby-next-game') return card;
    return id === 'lobby-next-game-text' ? textEl : null;
} };
%(code)s
function shown() { _renderNextGameCard(true); return textEl.textContent; }
var R = {};
%(steps)s
console.log(JSON.stringify(R));
"""

_BLOCKS = (
    "function _renderNextGameCard(on) {",
    "function handleGameState(msg) {",
    "function _packsEditedByHost() {",
)


def _run(steps: str) -> dict:
    source = ADMIN_SOURCES.read_text("utf-8")
    script = _SCRIPT % {
        "prelude": NODE_PRELUDE,
        "code": "\n".join(b for b in (_block(source, s) for s in _BLOCKS) if b),
        "steps": steps,
    }
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_card_shows_the_new_packs_after_change_packs() -> None:
    r = _run(
        """
        // Finale -> lobby: snapshot says Science, form still Science.
        selectedCategories = ['science'];
        handleGameState({ phase: 'LOBBY', next_game_packs: ['science'] });
        R.before = shown();
        // Host: Change packs, picks Geography + Science, back to the lobby.
        _packsEditedByHost();
        selectedCategories = ['geography', 'science'];
        R.after = shown();
        // A later frame (a guest joins) still carries the stale packs.
        handleGameState({ phase: 'LOBBY', next_game_packs: ['science'] });
        R.afterFrame = shown();
        """
    )
    assert r["before"].endswith("Science")
    assert r["after"].endswith("Geography · Science")
    assert r["afterFrame"].endswith("Geography · Science")


def test_next_lobby_starts_from_the_snapshot_again() -> None:
    r = _run(
        """
        _packsEditedByHost();
        selectedCategories = ['geography'];
        handleGameState({ phase: 'FINALE', next_game_packs: null });
        selectedCategories = ['geography'];
        // Next finale -> lobby: the replay settings are Geography only.
        handleGameState({ phase: 'LOBBY', next_game_packs: ['history'] });
        R.snap = shown();
        _packsEditedByHost();
        _renderNextGameCard(false);   // game reset
        handleGameState({ phase: 'LOBBY', next_game_packs: ['art'] });
        R.afterReset = shown();
        """
    )
    assert r["snap"].endswith("History")
    assert r["afterReset"].endswith("Art")


def test_change_packs_button_marks_the_card_before_leaving_the_lobby() -> None:
    src = ADMIN_SOURCES.read_text("utf-8")
    i = src.index("on('lobby-next-game-change', 'click'")
    body = src[i : src.index("});", i)]
    assert body.index("_packsEditedByHost()") < body.index("showView('setup')")
