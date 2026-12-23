"""#1415 — the first setup screen recommended the World Cup pack all year.

The hero card was hard-wired to the World Cup pack, so a host opening Quizify
in December was never pointed at the Christmas pack, and the pack tiles under
the hero carried no season badge. The hero now follows
``/api/quizify/featured-pack`` (the in-season pack when there is one, never an
out-of-season pack otherwise), and in-season tiles carry the badge and lead
the grid.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.admin_sources import ADMIN_SOURCES, NODE_PRELUDE
from tests.test_mixed_tile_language_866 import _js_function
from tests.test_seasonal_packs_276 import (
    _FakeBank,
    _FakeRuntime,
    _featured,
    _freeze_today,
    _write_pack_file,
)

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO))
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"
_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

_XMAS = {"start": "12-01", "end": "12-26", "label": "🎄 Christmas season"}
_NYE = {"start": "12-27", "end": "01-06", "label": "🎆 New Year's Eve"}
_WC = {"start": "06-01", "end": "07-31", "label": "⚽ World Cup season"}


def _ctx(tmp_path: Path, packs: dict, analytics=None):  # noqa: ANN001, ANN202
    for slug in packs:
        _write_pack_file(tmp_path, slug, "mixed", slug)
    bank = _FakeBank(
        tmp_path, packs, {slug: [SimpleNamespace(id=slug)] for slug in packs}
    )

    def _aggregate(ids):  # noqa: ANN001, ANN202
        # World Cup is also the hardest pack: it wins on odd days too.
        hit = "world-cup" in list(ids)
        return (100, 0 if hit else 90)

    return SimpleNamespace(
        game=SimpleNamespace(question_bank=bank),
        analytics=analytics,
        question_stats=SimpleNamespace(aggregate_for_questions=_aggregate),
        runtime=_FakeRuntime(),
    )


_PACKS = {
    "geography": {"language": "en", "question_count": 30, "name": "Geography"},
    "world-cup": {"language": "en", "question_count": 20, "name": "World Cup", "season": _WC},
    "christmas": {"language": "en", "question_count": 20, "name": "Christmas", "season": _XMAS},
    "new-year": {"language": "en", "question_count": 20, "name": "New Year", "season": _NYE},
}

# World Cup is the most played pack, so only the season rule can keep it off.
_WC_FAVOURITE = SimpleNamespace(
    compute_metrics=lambda _p: {
        "category_stats": [{"category": "world-cup", "games_played": 999}]
    }
)


def test_christmas_pack_is_featured_on_the_first_of_december(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    _freeze_today(monkeypatch, 2026, 12, 1)
    out = _featured(_ctx(tmp_path, _PACKS, _WC_FAVOURITE), "en")
    assert (out["value"], out["is_seasonal"]) == ("christmas", True)


def test_new_years_eve_pack_is_featured_from_the_27th(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    _freeze_today(monkeypatch, 2026, 12, 27)
    out = _featured(_ctx(tmp_path, _PACKS, _WC_FAVOURITE), "en")
    assert (out["value"], out["is_seasonal"]) == ("new-year", True)


@pytest.mark.parametrize("day", [(2026, 3, 3), (2026, 8, 15), (2026, 11, 30)])
def test_outside_every_season_no_out_of_season_pack_is_featured(  # noqa: ANN001
    tmp_path, monkeypatch, day
) -> None:
    """The World Cup pack is the favourite but its window is closed."""
    _freeze_today(monkeypatch, *day)
    out = _featured(_ctx(tmp_path, _PACKS, _WC_FAVOURITE), "en")
    assert out["is_seasonal"] is False
    assert out["value"] == "geography"


def test_a_season_only_language_still_gets_a_pack(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """Nothing else to recommend: the endpoint does not come back empty."""
    _freeze_today(monkeypatch, 2026, 3, 3)
    packs = {"world-cup": _PACKS["world-cup"]}
    assert _featured(_ctx(tmp_path, packs), "en")["value"] == "world-cup"


# ----------------------------------------------------------------- client

_SCRIPT = """
require({stub});
{prelude}
var categoryChips = QZ.el('category-chips');
var heroPackChips = QZ.el('hero-pack-chips');
[['mixed', '', 'mixed'], ['geography', 'en', 'geography'], ['music', 'en', 'music'],
 ['christmas', 'en', 'christmas'], ['world-cup', 'en', 'worldcup']].forEach(function (c) {{
    var b = document.createElement('button');
    b.className = 'chip';
    b.setAttribute('data-value', c[0]);
    if (c[1]) b.setAttribute('data-lang', c[1]);
    b.setAttribute('data-theme', c[2]);
    b.innerHTML = '<span class="pack-card-name">' + c[0] + '</span><span class="pack-card-count">20 questions</span>';
    categoryChips.appendChild(b);
}});
var heroCard = document.createElement('button');
heroCard.innerHTML = '<span class="hero-feature-badge"></span><span class="hero-feature-body">' +
    '<span class="hero-feature-eyebrow"><span data-i18n="featured.recommended">Recommended</span>' +
    '<span data-i18n="featured.tag">New</span></span>' +
    '<span class="hero-feature-title" data-i18n="featured.worldCupTitle">World Cup</span>' +
    '<span class="hero-feature-desc" data-i18n="featured.worldCupDesc">100 football facts</span></span>';
var els = {{ categoryChips: categoryChips, heroPackChips: heroPackChips, heroFeatureCard: heroCard }};
var selectedLanguage = 'en';
var selectedCategory = 'mixed';
var selectedCategories = [];
var _CATEGORY_TINT = {{}};
var _FEATURED_PACK_THEME = 'worldcup';
function _categoryIconSvg() {{ return ''; }}
function _packIconKey(chip) {{ return chip.dataset.theme || 'mixed'; }}
function updateCategorySummary() {{}}
// #1562: no broken host packs on this page.
function appendBrokenPackTiles() {{}}
// #1565: no credited pack on this grid.
function _addAuthorLine() {{}}
function _carryI18nKey() {{}}
{funcs}

function names() {{
    return heroPackChips.querySelectorAll('.hero-cat-tile').map(function (t) {{
        var badge = t.querySelector('.pack-card-season-badge');
        return [t.dataset.value, badge ? badge.textContent : null];
    }});
}}
function card() {{
    return {{
        hidden: heroCard.classList.contains('hidden'),
        title: heroCard.querySelector('.hero-feature-title').textContent,
        feature: heroCard.dataset.feature
    }};
}}

var out = {{}};
buildHeroPackChips();
out.pending = {{ card: card(), tiles: names() }};

_heroPick.en = {{ value: 'christmas', label: '🎄 Christmas season' }};
_seasonLabels = {{ christmas: '🎄 Christmas season' }};
buildHeroPackChips();
out.xmas = {{ card: card(), tiles: names() }};

_heroPick.en = {{ value: 'geography', label: '' }};
_seasonLabels = {{ christmas: '🎄 Christmas season' }};
buildHeroPackChips();
out.second = {{ card: card(), tiles: names() }};

_seasonLabels = {{}};
buildHeroPackChips();
out.off = {{ card: card(), tiles: names() }};
console.log(JSON.stringify(out));
"""


def _run() -> dict:
    source = ADMIN_SOURCES.read_text(encoding="utf-8")
    sigs = [
        "function _heroPackSlug(",
        "function _heroSeasonLabel(",
        "function _isHeroPack(",
        "function _applySeasonalBadge(",
        "function _gridPackChipsForLang(",
        "function syncHeroPackChips(",
        "function _worldCupChipForLang(",
        "function _heroFeatureChipForLang(",
        "function _paintHeroFeatureCard(",
        "function syncHeroFeatureCardState(",
        "function buildHeroPackChips(",
    ]
    script = _SCRIPT.format(
        stub=json.dumps(str(_STUB)),
        prelude=NODE_PRELUDE
        + "var _heroPick = {};\nvar _seasonLabels = {};\n",
        funcs="\n".join(_js_function(source, s) for s in sigs),
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@_NEEDS_NODE
def test_hero_card_stays_hidden_until_the_featured_answer_arrives() -> None:
    """Never a flash of the out-of-season World Cup card in December."""
    assert _run()["pending"]["card"]["hidden"] is True


@_NEEDS_NODE
def test_hero_card_shows_the_in_season_pack() -> None:
    card = _run()["xmas"]["card"]
    assert card == {"hidden": False, "title": "christmas", "feature": "christmas"}


@_NEEDS_NODE
def test_hero_card_shows_the_regular_pick_outside_a_season() -> None:
    card = _run()["off"]["card"]
    assert (card["hidden"], card["feature"]) == (False, "geography")


@_NEEDS_NODE
def test_in_season_tiles_carry_the_badge_and_come_first() -> None:
    tiles = _run()["second"]["tiles"]
    assert tiles[0] == ["christmas", "🎄 Christmas season"]
    assert all(badge is None for _name, badge in tiles[1:])


@_NEEDS_NODE
def test_the_hero_pack_is_not_listed_twice_and_world_cup_is_back_in_the_grid() -> None:
    out = _run()
    assert "christmas" not in [name for name, _b in out["xmas"]["tiles"]]
    assert "world-cup" in [name for name, _b in out["xmas"]["tiles"]]
    assert "geography" not in [name for name, _b in out["off"]["tiles"]]


@_NEEDS_NODE
def test_nothing_is_badged_outside_a_season() -> None:
    assert all(badge is None for _name, badge in _run()["off"]["tiles"])
