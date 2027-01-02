"""A "Holidays & more" theme tab and per-pack icons for the trivia packs (#1435).

38 shipped packs file under ``theme: trivia`` (Christmas, New Year's Eve,
Halloween, Kids, Art, Video games, picture rounds, estimation, ...). They were
reachable only under All and all wore the picture-frame glyph. Now one tab
lists them (in-season packs first, season badge as before) and each pack names
its own glyph in its JSON (``"icon": "christmas"``).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from custom_components.quizify.game.questions import _normalize_icon_key
from custom_components.quizify.server import views

REPO = Path(__file__).resolve().parent.parent
BASE = REPO / "custom_components" / "quizify"
QUESTIONS = BASE / "questions"
WWW = BASE / "www"
LOCALES = ("en", "de", "fr", "es")

#: The approved glyphs: Christmas tree, fireworks, carnival mask, trident, pumpkin,
#: kid, palette, gamepad; picture and estimation packs keep fitting icons.
EXPECTED = {
    "christmas": {"christmas-en", "weihnachten-de", "navidad-es", "noel-fr"},
    "fireworks": {
        "new-years-eve-en", "silvester-de", "nochevieja-es", "nouvel-an-fr",
        # Lunar New Year (#1629) reuses the fireworks glyph.
        "mondneujahr-de", "lunar-new-year-en", "ano-nuevo-lunar-es",
        "nouvel-an-lunaire-fr",
    },
    # Carnival got its own mask instead of borrowing the fireworks (#1517).
    "mask": {"karneval-de", "mardi-gras-en", "carnaval-es", "carnaval-fr",
             "carnaval-nl"},
    "trident": {
        "mythologie-sagen-de",
        "mythology-legends-en",
        "mitologia-leyendas-es",
        "mythologie-legendes-fr",
    },
    "pumpkin": {"halloween-en", "halloween-de", "halloween-es", "halloween-fr"},
    "kid": {
        "kids-family-en",
        "kinder-familie-de",
        "ninos-familia-es",
        "enfants-famille-fr",
    },
    "palette": {
        "art-literature-en",
        "kunst-literatur-de",
        "arte-literatura-es",
        "arts-litterature-fr",
    },
    "gamepad": {"video-games-en", "videospiele-de", "videojuegos-es", "jeux-video-fr"},
    "picture": {"picture-round-en", "bilderraetsel-de", "imagenes-es", "images-fr"},
    "estimate": {"estimation-en", "schaetzfragen-de", "estimacion-es", "estimation-fr"},
}


def _packs() -> dict[str, dict]:
    out = {}
    for path in QUESTIONS.glob("*.json"):
        if path.name == "versions.json":
            continue
        out[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return out


def test_the_trivia_packs_name_their_glyph() -> None:
    packs = _packs()
    for key, slugs in EXPECTED.items():
        for slug in slugs:
            assert packs[slug]["theme"] == "trivia"
            assert packs[slug]["icon"] == key, slug


def test_every_pack_icon_key_has_a_glyph_and_an_emoji() -> None:
    js = (WWW / "js" / "icons.js").read_text(encoding="utf-8")
    block = js[js.index("var CATEGORY_ICON_SVG = {") : js.index("var UI_ICON_SVG")]
    glyphs = set(re.findall(r"^\s{8}(\w+): '", block, re.M))
    used = {p["icon"] for p in _packs().values() if "icon" in p}
    assert used <= glyphs, used - glyphs
    assert set(views._PACK_ICONS) == set(EXPECTED)
    assert set(views._PACK_ICONS) <= glyphs


def test_theme_tab_for_the_trivia_packs() -> None:
    html = (WWW / "admin.html").read_text(encoding="utf-8")
    tab = re.search(r'<button[^>]*data-theme="trivia"[^>]*>.*?</button>', html, re.S)
    assert tab and 'data-i18n="theme.holidays"' in tab.group(0)
    assert "Holidays &amp; more" in tab.group(0)
    # one new tab, not three
    assert html.count('class="theme-tab"') == 10


@pytest.mark.parametrize("locale", LOCALES)
def test_tab_label_in_every_locale(locale: str) -> None:
    data = json.loads((WWW / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))
    assert data["theme"]["holidays"]


def test_server_cards_carry_the_pack_icon() -> None:
    cards = views._render_category_chips(
        {
            "christmas-en": {
                "name": "Christmas",
                "language": "en",
                "theme": "trivia",
                "icon": "christmas",
                "question_count": 5,
            },
            "thanksgiving-en": {
                "name": "Thanksgiving",
                "language": "en",
                "theme": "trivia",
                "question_count": 5,
            },
            "x-en": {
                "name": "X",
                "language": "en",
                "theme": "trivia",
                "icon": "nonsense",
                "question_count": 5,
            },
        },
        "en",
    )
    xmas = re.search(r'<button[^>]*data-value="christmas-en"[^>]*>', cards).group(0)
    assert 'data-theme="trivia"' in xmas  # the tab filter still keys on theme
    assert 'data-icon-key="christmas"' in xmas and 'data-icon="🎄"' in xmas
    plain = re.search(r'<button[^>]*data-value="thanksgiving-en"[^>]*>', cards).group(0)
    assert "data-icon-key" not in plain and 'data-icon="🖼️"' in plain
    odd = re.search(r'<button[^>]*data-value="x-en"[^>]*>', cards).group(0)
    assert "data-icon-key" not in odd


@pytest.mark.parametrize(
    ("raw", "ok"),
    [("christmas", True), ("Christmas", False), ("a b", False), ('x"y', False),
     (3, False), (None, False), ("", False), ("a" * 21, False)],
)
def test_icon_key_is_sanitised(raw: object, ok: bool) -> None:
    assert bool(_normalize_icon_key(raw)) is ok


def test_in_season_packs_lead_the_tab() -> None:
    css = (WWW / "css" / "src" / "02-shared.css").read_text(encoding="utf-8")
    assert re.search(
        r'\[data-theme-filter="trivia"\] \.chip\[data-in-season\] \{\s*order: -1;', css
    )
    js = (WWW / "js" / "admin" / "setup.js").read_text(encoding="utf-8")
    assert "chip.dataset.inSeason = '1'" in js
    assert "els.categoryChips.dataset.themeFilter = theme" in js


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_client_prefers_the_pack_icon_and_falls_back_to_the_theme() -> None:
    script = r"""
global.window = global;
const fs = require('fs');
eval(fs.readFileSync(ICONS, 'utf8'));
const src = fs.readFileSync(SETUP, 'utf8');
const m = src.match(/function _packIconKey\(chip\) \{[\s\S]*?\n    \}\n/);
eval(m[0].replace('function _packIconKey', 'global._packIconKey = function'));
const chip = (key, theme) => ({ dataset: { iconKey: key, theme: theme } });
console.log(JSON.stringify([
    _packIconKey(chip('christmas', 'trivia')),
    _packIconKey(chip('nonsense', 'trivia')),
    _packIconKey(chip(undefined, 'trivia')),
    _packIconKey(chip(undefined, undefined)),
    window.QuizifyIcons.icon('christmas') !== window.QuizifyIcons.icon('trivia'),
    window.QuizifyIcons.icon('picture') !== window.QuizifyIcons.icon('trivia'),
]));
""".replace("ICONS", json.dumps(str(WWW / "js" / "icons.js"))).replace(
        "SETUP", json.dumps(str(WWW / "js" / "admin" / "setup.js"))
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(out.stdout) == ["christmas", "trivia", "trivia", "mixed", True, True]
