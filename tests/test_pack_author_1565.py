"""#1565 — credit the author of community packs in the pack picker.

Monarchie-Tratsch (#1552) was the first pack sent in from the in-app composer,
and the pack schema had no field for whoever sent it. Approved design (variant
A): an optional ``author`` in the pack header, shown as a third line "von
<Name>" under the question count (muted, one line, cut with "…", at most 40
characters), and on the recommended card as "144 Fragen · von <Name>". The
composer gets an optional field "Dein Name im Pack (optional)" in its submit
step, and the name travels in the pack JSON. Packs without ``author`` look as
before.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from custom_components.quizify.game.questions import QuestionBank
from custom_components.quizify.server.pack_submission import validate_pack
from custom_components.quizify.server.views import _render_category_chips
from tests.admin_sources import ADMIN_SOURCES, NODE_PRELUDE

_REPO = Path(__file__).resolve().parent.parent
_WWW = _REPO / "custom_components" / "quizify" / "www"
_JS = _WWW / "js"
_I18N = _WWW / "i18n"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"
_WORKER = _REPO / "cf-workers" / "quizify-api.js"

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_QUESTION = {
    "id": "q1",
    "question": "Wer ist die Queen?",
    "answers": [
        {"text": "Elizabeth", "correct": True},
        {"text": "Victoria", "correct": False},
        {"text": "Anne", "correct": False},
    ],
}


def _pack(**extra: object) -> dict:
    return {
        "name": "Monarchie-Tratsch",
        "language": "de",
        "questions": [_QUESTION],
        **extra,
    }


def _bank_with(tmp_path: Path, files: dict[str, dict]) -> QuestionBank:
    builtin = tmp_path / "questions"
    builtin.mkdir()
    host = tmp_path / "packs"
    host.mkdir()
    for name, pack in files.items():
        folder = builtin if name.startswith("builtin:") else host
        (folder / name.split(":")[-1]).write_text(json.dumps(pack), encoding="utf-8")
    bank = QuestionBank(questions_dir=builtin, community_dir=host)
    bank.load_all_categories()
    return bank


# --------------------------------------------------------------------------
# The pack header
# --------------------------------------------------------------------------


def test_the_author_reaches_the_pack_metadata(tmp_path: Path) -> None:
    bank = _bank_with(
        tmp_path,
        {
            "tratsch.json": _pack(author="Sabine K."),
            "builtin:royals.json": _pack(name="Royals", author="Jens aus Kiel"),
            "plain.json": _pack(name="Ohne"),
        },
    )
    meta = bank.get_pack_versions()
    assert meta["community-tratsch"]["author"] == "Sabine K."
    assert meta["royals"]["author"] == "Jens aus Kiel"
    assert "author" not in meta["community-plain"], "no author, no key"


def test_the_author_is_one_tidy_line_of_at_most_40_chars(tmp_path: Path) -> None:
    long_name = "Sabine Kleinschmidt-Bergmann von und zu Hohenstein"
    bank = _bank_with(
        tmp_path,
        {
            "a.json": _pack(author="  Sabine \n  K.  "),
            "b.json": _pack(name="B", author=long_name),
            "c.json": _pack(name="C", author=42),
            "d.json": _pack(name="D", author="   "),
        },
    )
    meta = bank.get_pack_versions()
    assert meta["community-a"]["author"] == "Sabine K."
    assert meta["community-b"]["author"] == long_name[:40].strip()
    assert len(meta["community-b"]["author"]) <= 40
    assert "author" not in meta["community-c"]
    assert "author" not in meta["community-d"]


def test_the_server_puts_the_author_on_the_pack_chip() -> None:
    chips = _render_category_chips(
        {
            "community-x": {
                "language": "de",
                "name": "Tratsch",
                "question_count": 144,
                "author": 'Sabine "<K>"',
            },
            "geographie": {
                "language": "de",
                "name": "Geographie",
                "question_count": 159,
            },
        },
        "de",
    )
    tratsch = re.search(r'<button[^>]*data-value="community-x"[^>]*>', chips)
    geo = re.search(r'<button[^>]*data-value="geographie"[^>]*>', chips)
    assert tratsch and geo
    assert 'data-author="Sabine &quot;&lt;K&gt;&quot;"' in tratsch.group(0)
    assert "data-author" not in geo.group(0)


# --------------------------------------------------------------------------
# Submitting
# --------------------------------------------------------------------------


def test_the_submit_validator_takes_an_optional_author() -> None:
    assert validate_pack(_pack())[0]
    assert validate_pack(_pack(author="Sabine K."))[0]
    assert validate_pack(_pack(author="x" * 40))[0]
    ok, errors = validate_pack(_pack(author="x" * 41))
    assert not ok and any("author" in e for e in errors)
    ok, errors = validate_pack(_pack(author=["Sabine"]))
    assert not ok and any("author" in e for e in errors)


@_NEEDS_NODE
def test_the_review_issue_names_the_author() -> None:
    """The issue is what the maintainer turns into a pack file, so the credit
    has to be in it; without a name there is no Author row at all."""
    src = _WORKER.read_text(encoding="utf-8")
    fns = "\n".join(
        re.search(rf"function {name}\([^)]*\)\s*\{{[\s\S]*?\n\}}", src).group(0)
        for name in ("escTitle", "esc", "buildIssue")
    )
    script = (
        fns
        + "\nconsole.log(JSON.stringify(["
        + f"buildIssue({json.dumps(_pack(author='Sabine @K.'))}).body,"
        + f"buildIssue({json.dumps(_pack())}).body]));"
    )
    with_name, without = json.loads(
        subprocess.run(
            ["node", "-e", script], capture_output=True, text=True, check=True
        ).stdout
    )
    assert "| **Author** | Sabine @\u200bK. |" in with_name
    assert "Author" not in without


_SUBMIT_SCRIPT = """
require({stub});
QZ.serveI18n({i18n});
QZ.load({i18njs});
QZ.els(['pack-submit-section', 'pack-submit-author', 'hero-pack-chips']);
QZ.load({packjs});
var api = window.QuizifyPackSubmit;
var input = QZ.el('pack-submit-author');
var out = {{}};
var pack = {{ name: 'Tratsch', language: 'de', questions: [],
             author: 'Aus der Datei' }};

api.prefillAuthor(pack);
out.prefilled = input.value;
input.value = '  Sabine   K.  ';
api.prefillAuthor(pack);
out.keptTyped = input.value;
out.sent = api.withAuthor(pack);
out.packUntouched = pack.author;
input.value = '';
out.emptyDropsAuthor = 'author' in api.withAuthor(pack);
input.value = 'x'.repeat(60);
out.capped = api.withAuthor({{ name: 'A' }}).author.length;
console.log(JSON.stringify(out));
"""


@_NEEDS_NODE
def test_the_composer_name_field_goes_into_the_pack_json() -> None:
    script = _SUBMIT_SCRIPT.format(
        stub=json.dumps(str(_STUB)),
        i18n=json.dumps(str(_I18N)),
        i18njs=json.dumps(str(_JS / "i18n.js")),
        packjs=json.dumps(str(_JS / "pack-submit.js")),
    )
    out = json.loads(
        subprocess.run(
            ["node", "-e", script], capture_output=True, text=True, check=True
        ).stdout.strip().splitlines()[-1]
    )
    assert out["prefilled"] == "Aus der Datei", "a pasted author fills the field"
    assert out["keptTyped"] == "  Sabine   K.  ", "a typed name is not overwritten"
    assert out["sent"]["author"] == "Sabine K."
    assert out["sent"]["name"] == "Tratsch"
    assert out["packUntouched"] == "Aus der Datei", "the checked pack is not mutated"
    assert out["emptyDropsAuthor"] is False, "empty field = no name in the pack"
    assert out["capped"] == 40


def test_the_submit_step_has_the_optional_name_field() -> None:
    html = (_WWW / "admin.html").read_text("utf-8")
    pane = html[html.index('data-pane="3"') : html.index("/#pack-submit-pane")]
    assert 'id="pack-submit-author"' in pane
    assert 'maxlength="40"' in pane
    assert 'data-i18n="packSubmit.authorLabel"' in pane
    assert 'data-i18n="packSubmit.authorHint"' in pane
    de = json.loads((_I18N / "de.json").read_text("utf-8"))
    assert de["packSubmit"]["authorLabel"] == "Dein Name im Pack (optional)"
    assert de["packSubmit"]["authorHint"] == (
        "Steht in der Pack-Auswahl bei allen, die dein Pack spielen. "
        "Leer lassen, dann ohne Namen."
    )
    by = {
        lang: json.loads((_I18N / f"{lang}.json").read_text("utf-8"))["admin"][
            "packAuthor"
        ]
        for lang in ("de", "en", "es", "fr")
    }
    assert by == {
        "de": "von {author}",
        "en": "by {author}",
        "es": "de {author}",
        "fr": "par {author}",
    }


# --------------------------------------------------------------------------
# The pack picker
# --------------------------------------------------------------------------


def _js_function(source: str, signature: str) -> str:
    start = source.index(signature)
    depth = 0
    seen = False
    for i in range(start, len(source)):
        if source[i] == "{":
            depth += 1
            seen = True
        elif source[i] == "}":
            depth -= 1
            if seen and depth == 0:
                return source[start : i + 1]
    raise AssertionError(f"unbalanced braces after {signature!r}")


_GRID_SCRIPT = """
require({stub});
QZ.serveI18n({i18n});
QZ.load({i18njs});

var categoryChips = QZ.el('category-chips');
var heroPackChips = QZ.el('hero-pack-chips');
{chips}.forEach(function (c) {{
    var b = document.createElement('button');
    b.className = 'chip';
    Object.keys(c.attrs).forEach(function (k) {{ b.setAttribute(k, c.attrs[k]); }});
    b.innerHTML = c.inner;
    categoryChips.appendChild(b);
}});
var heroCard = document.createElement('button');
heroCard.innerHTML = '<span class="hero-feature-badge"></span>' +
    '<span class="hero-feature-title">x</span><span class="hero-feature-desc">y</span>';

var els = {{ categoryChips: categoryChips, heroPackChips: heroPackChips,
            heroFeatureCard: heroCard }};
var selectedLanguage = 'de';
var selectedCategory = 'mixed';
var selectedCategories = [];
var _CATEGORY_TINT = {{}};
var _FEATURED_PACK_THEME = 'worldcup';
function _t(key, params) {{ return window.QuizifyI18n.t(key, params); }}
function _categoryIconSvg() {{ return ''; }}
function _packIconKey(chip) {{ return chip.dataset.theme || 'mixed'; }}
function syncHeroFeatureCardState() {{}}
function _isHeroPack() {{ return false; }}
function _heroSeasonLabel() {{ return ''; }}
function _applySeasonalBadge() {{}}
function updateCategorySummary() {{}}
function _carryI18nKey() {{}}
// #1562: no broken host packs on this grid.
function appendBrokenPackTiles() {{}}
{prelude}
{fns}

(async function () {{
    await window.QuizifyI18n.init('de');
    buildHeroPackChips();
    window.QuizifyI18n.initPageTranslations();
    var tiles = heroPackChips.querySelectorAll('.hero-cat-tile').map(function (t) {{
        var a = t.querySelector('.hct-author');
        return {{ value: t.dataset.value, author: a ? a.textContent : null,
                 title: a ? a.title : null }};
    }});
    var chip = categoryChips.querySelector('.chip[data-value="community-tratsch"]');
    _paintHeroFeatureCard(chip, '');
    var desc = heroCard.querySelector('.hero-feature-desc').textContent;
    var geo = categoryChips.querySelector('.chip[data-value="geographie"]');
    _paintHeroFeatureCard(geo, '');
    var plainDesc = heroCard.querySelector('.hero-feature-desc').textContent;
    await window.QuizifyI18n.setLanguage('en');
    window.QuizifyI18n.initPageTranslations();
    var english = heroPackChips.querySelector('.hct-author').textContent;
    console.log(JSON.stringify({{ tiles: tiles, desc: desc, plainDesc: plainDesc,
                                  english: english }}));
}})();
"""


def _run_grid() -> dict:
    markup = _render_category_chips(
        {
            "community-tratsch": {
                "language": "de",
                "name": "Monarchie-Tratsch",
                "theme": "history",
                "question_count": 144,
                "author": "Sabine K.",
            },
            "geographie": {
                "language": "de",
                "name": "Geographie",
                "theme": "geography",
                "question_count": 159,
            },
        },
        "de",
    )
    chips = [
        {
            "attrs": dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(1))),
            "inner": m.group(2),
        }
        for m in re.finditer(
            r'<button type="button" class="chip[^"]*"([^>]*)>(.*?)</button>', markup
        )
    ]
    source = ADMIN_SOURCES.read_text(encoding="utf-8")
    fns = "\n".join(
        _js_function(source, sig)
        for sig in (
            "function _gridPackChipsForLang(",
            "function syncHeroPackChips(",
            "function _appendAuthorSpan(",
            "function _addAuthorLine(",
            "function _paintHeroFeatureCard(",
            "function buildHeroPackChips(",
        )
    )
    script = _GRID_SCRIPT.format(
        stub=json.dumps(str(_STUB)),
        i18n=json.dumps(str(_I18N)),
        i18njs=json.dumps(str(_JS / "i18n.js")),
        chips=json.dumps(chips),
        prelude=NODE_PRELUDE,
        fns=fns,
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


@_NEEDS_NODE
def test_a_credited_tile_reads_von_name_and_others_stay_as_they_were() -> None:
    tiles = {t["value"]: t for t in _run_grid()["tiles"]}
    assert tiles["community-tratsch"]["author"] == "von Sabine K."
    assert tiles["community-tratsch"]["title"] == "Sabine K."
    assert tiles["geographie"]["author"] is None
    assert tiles["mixed"]["author"] is None


@_NEEDS_NODE
def test_the_recommended_card_shows_count_dot_author() -> None:
    out = _run_grid()
    assert out["desc"] == "144 Fragen \u00b7 von Sabine K."
    assert out["plainDesc"] == "159 Fragen"


@_NEEDS_NODE
def test_the_by_follows_the_ui_language() -> None:
    assert _run_grid()["english"] == "by Sabine K."


def test_the_author_line_is_one_muted_line_with_ellipsis() -> None:
    css = (_WWW / "css" / "styles.css").read_text("utf-8")
    rule = css[css.index(".hct-author {") :]
    rule = rule[: rule.index("}")]
    for decl in (
        "white-space: nowrap",
        "text-overflow: ellipsis",
        "overflow: hidden",
        "color: var(--color-text-muted)",
    ):
        assert decl in rule


def test_a_broken_tile_never_shows_an_author(tmp_path: Path) -> None:
    """#1562 + #1565: a pack that cannot load shows its reason in the tile's
    third line, never a credit, even when the file carries an ``author``."""
    from custom_components.quizify.server import views

    bank = _bank_with(
        tmp_path, {"kaputt.json": {"author": "Sabine K.", "questions": []}}
    )
    broken = bank.get_broken_packs()
    assert [e["file"] for e in broken] == ["kaputt.json"]
    assert "author" not in json.dumps(broken)
    shipped = json.loads(
        views._render_broken_packs([dict(broken[0], author="Sabine K.")])
    )
    assert "author" not in shipped[0]
    source = ADMIN_SOURCES.read_text(encoding="utf-8")
    tile_fn = _js_function(source, "function _brokenPackTile(")
    assert "author" not in tile_fn.lower()
    append_fn = _js_function(source, "function appendBrokenPackTiles(")
    assert "_addAuthorLine" not in append_fn
