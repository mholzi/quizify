"""The one-time GitHub star card on the host finale.

Replaces the muted star line under "Start new game" from #1104. The card sits
between the final standings and the "Start new game" button, in the install
offer's card family, and is shown on exactly one finale:

* from the second finished game on this device (each game_id counts once —
  the live ``finale`` frame and the FINALE snapshot both carry it);
* never on a finale where the install offer is showing — that one wins, and
  the star card waits for a later finale;
* ``quizify_star_card_shown`` remembers the finale it first appeared on, so a
  reload of that finale shows it again and every later finale never does;
* never for a host who dismissed the old line (``quizify_star_hint_dismissed``);
* never when localStorage is unavailable.

The rules run the real ``_updateStarCard`` / ``_dismissStarCard`` from
``admin.js`` under node (``tests/fixtures/dom_stub.js``).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from tests.admin_sources import ADMIN_SOURCES

import pytest

from custom_components.quizify.server.serializers import serialize_finale
from tests.test_admin_live_controls_1017 import _block

_REPO = Path(__file__).resolve().parent.parent
_WWW = _REPO / "custom_components" / "quizify" / "www"
_ADMIN_JS = ADMIN_SOURCES
_ADMIN_HTML = _WWW / "admin.html"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"
_KEYS = ("starCardTitle", "starCardBody", "starCardGive", "starCardNo")
_LANGS = ("de", "en", "es", "fr")

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)


def _finale_markup() -> str:
    html = _ADMIN_HTML.read_text("utf-8")
    start = html.index('id="admin-finale-view"')
    return html[start : html.index('id="admin-lightning-view"')]


def test_card_sits_between_the_standings_and_new_game() -> None:
    view = _finale_markup()
    card = view.index('id="admin-star-card"')
    assert view.index('id="admin-finale-leaderboard"') < card
    assert view.index('id="admin-install-card"') < card
    assert card < view.index('id="new-game-btn"')
    tag = re.search(r'<section [^>]*id="admin-star-card"[^>]*>', view)
    assert tag and " hidden" in tag.group(0), "must start hidden"
    assert "card-section" in tag.group(0)


def test_give_opens_github_in_a_new_tab_and_no_thanks_is_a_button() -> None:
    view = _finale_markup()
    give = re.search(r'<a [^>]*id="admin-star-give"[^>]*>', view)
    assert give
    assert 'href="https://github.com/mholzi/quizify"' in give.group(0)
    assert 'target="_blank"' in give.group(0)
    assert 'rel="noopener"' in give.group(0)
    assert "btn-primary" in give.group(0)
    no = re.search(r'<button [^>]*id="admin-star-no"[^>]*>', view)
    assert no and "btn-secondary" in no.group(0)


def test_the_old_muted_line_is_gone() -> None:
    assert "admin-star-hint" not in _ADMIN_HTML.read_text("utf-8")
    for lang in _LANGS:
        admin = json.loads((_WWW / "i18n" / f"{lang}.json").read_text("utf-8"))["admin"]
        assert "starHint" not in admin and "starHintDismiss" not in admin, lang


def test_card_is_host_only() -> None:
    for page in ("player.html", "dashboard.html"):
        text = (_WWW / page).read_text("utf-8")
        assert "starCard" not in text and "admin-star-card" not in text, page


@pytest.mark.parametrize("lang", _LANGS)
def test_every_bundle_carries_the_card(lang: str) -> None:
    admin = json.loads((_WWW / "i18n" / f"{lang}.json").read_text("utf-8"))["admin"]
    for key in _KEYS:
        assert admin.get(key), f"{lang}: admin.{key}"
    assert admin["starCardGive"].startswith("⭐")
    assert "GitHub" in admin["starCardBody"]


def test_live_finale_frame_carries_the_game_id() -> None:
    assert serialize_finale([], [], game_id="abc123")["game_id"] == "abc123"


_SCRIPT = r"""
require(%(stub)s);
function memStore() {
    var d = Object.create(null);
    return {
        getItem: function (k) { return k in d ? d[k] : null; },
        setItem: function (k, v) { d[k] = String(v); },
        removeItem: function (k) { delete d[k]; }
    };
}
var localStorage = memStore();
var card = QZ.el('admin-star-card');
card.hidden = true;
var els = { starCard: card };

%(admin)s

function fresh() { localStorage = memStore(); card.hidden = true; }
function fin(id, install) {
    _updateStarCard(id, !!install);
    return card.hidden ? 0 : 1;
}
var out = {};

// 1st game hidden, 2nd shown, reload of the 2nd still shown, 3rd never.
fresh();
out.basic = [fin('g1'), fin('g1'), fin('g2'), fin('g2'), fin('g3'), fin('g4')];
out.basicShownOn = localStorage.getItem('quizify_star_card_shown');

// Ignored, then tapped / dismissed: same result on the next finale.
fresh();
out.dismiss = [fin('g1'), fin('g2')];
_dismissStarCard();
out.dismiss.push(card.hidden ? 0 : 1, fin('g2'), fin('g3'));
out.dismissKey = localStorage.getItem('quizify_star_hint_dismissed');

// Install offer visible on the 2nd finale: hidden and not marked; the 3rd shows it.
fresh();
out.install = [fin('g1', true), fin('g2', true)];
out.installShownOn = localStorage.getItem('quizify_star_card_shown');
out.install.push(fin('g3'), fin('g3'), fin('g4'));

// Old line dismissed before (#1104): never a card.
fresh();
localStorage.setItem('quizify_star_hint_dismissed', '1');
out.oldDismissed = [fin('g1'), fin('g2'), fin('g3')];

// Storage that throws: no card, and no exception escapes.
localStorage = { getItem: function () { throw new Error('denied'); },
                 setItem: function () { throw new Error('denied'); } };
card.hidden = false;
_updateStarCard('g9', false);
out.broken = card.hidden;
_dismissStarCard();
out.brokenAfterDismiss = card.hidden;

console.log(JSON.stringify(out));
"""


def _run() -> dict:
    source = _ADMIN_JS.read_text("utf-8")
    consts = "\n".join(
        re.search(rf"    var {name} = [^;]+;", source).group(0)
        for name in (
            "STAR_GAMES_KEY",
            "STAR_DISMISSED_KEY",
            "STAR_CARD_SHOWN_KEY",
            "STAR_CARD_MIN_GAMES",
        )
    )
    parts = [
        consts,
        _block(source, "function _updateStarCard(gameId, installShowing) {"),
        _block(source, "function _dismissStarCard() {"),
    ]
    script = _SCRIPT % {"stub": json.dumps(str(_STUB)), "admin": "\n\n".join(parts)}
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def run() -> dict:
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    return _run()


@_NEEDS_NODE
def test_second_game_shows_reload_keeps_it_next_game_never(run: dict) -> None:
    assert run["basic"] == [0, 0, 1, 1, 0, 0]
    assert run["basicShownOn"] == "g2"


@_NEEDS_NODE
def test_either_button_hides_it_for_good(run: dict) -> None:
    assert run["dismiss"] == [0, 1, 0, 0, 0]
    assert run["dismissKey"] == "1"


@_NEEDS_NODE
def test_install_offer_wins_and_the_card_waits(run: dict) -> None:
    assert run["installShownOn"] is None
    assert run["install"] == [0, 0, 1, 1, 0]


@_NEEDS_NODE
def test_dismissed_old_line_means_no_card(run: dict) -> None:
    assert run["oldDismissed"] == [0, 0, 0]


@_NEEDS_NODE
def test_unavailable_storage_never_shows_the_card(run: dict) -> None:
    assert run["broken"] is True
    assert run["brokenAfterDismiss"] is True


def test_finale_handler_gives_the_install_offer_priority() -> None:
    source = _ADMIN_JS.read_text("utf-8")
    assert (
        "_updateStarCard(msg && msg.game_id, _updateInstallOffer(msg && msg.game_id));"
        in _block(source, "function handleFinale(msg) {")
    )


def test_both_buttons_are_wired() -> None:
    source = _ADMIN_JS.read_text("utf-8")
    assert "on(els.starCardGive, 'click', _dismissStarCard);" in source
    assert "on(els.starCardNo, 'click', _dismissStarCard);" in source
