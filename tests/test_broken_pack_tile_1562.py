"""#1562 — an invalid host pack was skipped silently.

``_load_community_dir`` skipped a malformed pack in ``<config>/quizify/packs``
with a log line only, so a host who dropped in (or composed) their own pack saw
it missing from the picker with no hint why. Approved design (variant A): the
broken file stands as a dashed, brick-red tile at the end of the pack grid,
right before "Ask for a pack", reads "Can't be loaded", is never selectable,
and a tap opens it across both columns with the full reason and the folder.

Covered here:
  * the bank records every skip reason for the host folder (code + params),
    nothing for a good pack, nothing for the in-integration example folder;
  * a fixed file is back after a reload of the bank, which is what both the
    Quizify integration reload and the ``quizify.reload_packs`` service do —
    the hint text says so, and the grid is server-rendered, so the page has to
    be reloaded as well;
  * the page gets the list through ``{{BROKEN_PACKS}}`` and a file name cannot
    break out of the ``<script>`` element it lands in;
  * the real setup.js builds the tile, keeps it unselectable, and opens it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from custom_components.quizify.game.questions import QuestionBank
from custom_components.quizify.server import views
from tests.admin_sources import ADMIN_SOURCES, NODE_PRELUDE

_REPO = Path(__file__).resolve().parent.parent
_WWW = _REPO / "custom_components" / "quizify" / "www"
_JS = _WWW / "js"
_I18N = _WWW / "i18n"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_GOOD_QUESTION = {
    "id": "q1",
    "question": "Wie viele Beine hat eine Spinne?",
    "answers": [
        {"text": "6", "correct": False},
        {"text": "8", "correct": True},
        {"text": "10", "correct": False},
    ],
    "difficulty": "easy",
}


def _good_pack(name: str = "Familienquiz") -> dict:
    return {"name": name, "language": "de", "questions": [dict(_GOOD_QUESTION)]}


def _bank(tmp_path: Path) -> tuple[QuestionBank, Path]:
    questions_dir = tmp_path / "questions"
    questions_dir.mkdir()
    host = tmp_path / "config" / "quizify" / "packs"
    host.mkdir(parents=True)
    return QuestionBank(questions_dir=questions_dir, community_dir=host), host


def _by_file(bank: QuestionBank) -> dict[str, dict]:
    return {entry["file"]: entry for entry in bank.get_broken_packs()}


# --------------------------------------------------------------------------
# The bank
# --------------------------------------------------------------------------


def test_every_skip_reason_is_recorded_for_the_host_folder(tmp_path: Path) -> None:
    bank, host = _bank(tmp_path)
    (host / "ok.json").write_text(json.dumps(_good_pack()), encoding="utf-8")
    (host / "json.json").write_text(
        '{\n  "name": "X"\n  "questions": []\n}', encoding="utf-8"
    )
    (host / "list.json").write_text("[]", encoding="utf-8")
    (host / "empty.json").write_text(
        json.dumps({"name": "X", "questions": []}), encoding="utf-8"
    )
    (host / "noname.json").write_text(
        json.dumps({"questions": [dict(_GOOD_QUESTION)]}), encoding="utf-8"
    )
    (host / "invalid.json").write_text(
        json.dumps({"name": "X", "questions": [{"id": "a"}, {"id": "b"}, "x"]}),
        encoding="utf-8",
    )
    (host / "big.json").write_text(" " * (1024 * 1024 + 1), encoding="utf-8")
    (host / "latin.json").write_bytes(b'{"name": "\xe4"}')

    bank.load_all_categories()
    broken = _by_file(bank)

    assert "ok.json" not in broken
    assert "community-ok" in bank.get_pack_versions()
    assert broken["json.json"]["code"] == "invalid_json"
    assert broken["json.json"]["params"] == {"line": 3, "column": 3}
    assert broken["list.json"]["code"] == "not_object"
    assert broken["empty.json"]["code"] == "no_questions"
    assert broken["noname.json"]["code"] == "no_name"
    assert broken["invalid.json"]["code"] == "no_valid_questions"
    assert broken["invalid.json"]["params"] == {"count": 3}
    assert broken["big.json"]["code"] == "too_large"
    assert broken["latin.json"]["code"] == "unreadable"
    assert {entry["folder"] for entry in broken.values()} == {str(host)}


def test_the_in_integration_example_folder_is_not_reported(tmp_path: Path) -> None:
    """The old in-integration folder keeps a copy only when the host folder
    already has a file of that name (the migration leaves it alone); the
    host's file is the one that loads, so the leftover is no news to the host.
    """
    bank, host = _bank(tmp_path)
    legacy = bank.legacy_community_dir
    legacy.mkdir(parents=True)
    (host / "quiz.json").write_text(json.dumps(_good_pack()), encoding="utf-8")
    (legacy / "quiz.json").write_text("not json", encoding="utf-8")
    (legacy / "other.json").write_text("[]", encoding="utf-8")
    bank._migrate_legacy_community_packs = lambda: None  # keep both copies
    bank.load_all_categories()
    assert "community-quiz" in bank.get_pack_versions()
    assert bank.get_broken_packs() == []


def test_a_fixed_file_is_back_after_a_reload(tmp_path: Path) -> None:
    """Answers the open question of the design: no Home Assistant restart.

    A reload re-reads the folder (``reload_categories`` is what the
    ``quizify.reload_packs`` service runs; reloading the integration builds a
    fresh bank that does the same first load), so the hint can say "reload
    Quizify". The broken list is rebuilt, not appended to.
    """
    bank, host = _bank(tmp_path)
    pack = host / "familienquiz.json"
    pack.write_text('{"name": "Familienquiz" "questions": []}', encoding="utf-8")
    bank.load_all_categories()
    assert [e["file"] for e in bank.get_broken_packs()] == ["familienquiz.json"]

    bank.reload_categories()
    assert [e["file"] for e in bank.get_broken_packs()] == ["familienquiz.json"]

    pack.write_text(json.dumps(_good_pack()), encoding="utf-8")
    bank.reload_categories()
    assert bank.get_broken_packs() == []
    assert "community-familienquiz" in bank.get_pack_versions()


def test_the_reload_hint_tells_the_host_to_reload_quizify_and_the_page() -> None:
    de = json.loads((_I18N / "de.json").read_text("utf-8"))["brokenPack"]
    en = json.loads((_I18N / "en.json").read_text("utf-8"))["brokenPack"]
    assert "Quizify in Home Assistant neu laden" in de["fix"]
    assert "Seite" in de["fix"]
    assert "reload Quizify in Home Assistant" in en["fix"]
    assert de["tile"] == "Lässt sich nicht laden"
    assert en["tile"] == "Can't be loaded"


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------


def test_admin_html_carries_the_token_inside_a_json_script() -> None:
    html = (_WWW / "admin.html").read_text("utf-8")
    assert (
        '<script type="application/json" id="broken-packs-data">'
        "{{BROKEN_PACKS}}</script>" in html
    )


def test_the_token_is_replaced_with_the_banks_list(tmp_path: Path) -> None:
    bank, host = _bank(tmp_path)
    (host / "x.json").write_text("[]", encoding="utf-8")
    bank.load_all_categories()

    class _Game:
        question_bank = bank

    class _Ctx:
        ha_language = "de"
        game = _Game()

    out = views._apply_admin_chip_tokens(_Ctx(), "<i>{{BROKEN_PACKS}}</i>")
    data = json.loads(out[3:-4])
    assert data == [
        {"file": "x.json", "folder": str(host), "code": "not_object", "params": {}}
    ]


def test_a_file_name_cannot_close_the_script_element() -> None:
    out = views._render_broken_packs(
        [
            {
                "file": "</script><b>&.json",
                "folder": "/c",
                "code": "no_name",
                "params": {},
            }
        ]
    )
    assert "<" not in out and ">" not in out and "&" not in out
    assert json.loads(out)[0]["file"] == "</script><b>&.json"


def test_no_bank_renders_an_empty_list() -> None:
    class _Ctx:
        ha_language = "en"
        game = None

    assert views._apply_admin_chip_tokens(_Ctx(), "{{BROKEN_PACKS}}") == "[]"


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


def _js_var(source: str, name: str) -> str:
    start = source.index(f"var {name} =")
    return source[start : source.index(";\n", start) + 1]


_SCRIPT = """
require({stub});
QZ.serveI18n({i18n});
QZ.load({i18njs});

var data = QZ.el('broken-packs-data');
data.textContent = {payload};
var grid = QZ.el('hero-pack-chips');

{prelude}
function _t(key, params) {{ return window.QuizifyI18n.t(key, params); }}
{reasons}
{icon}
{fns}

(async function () {{
    await window.QuizifyI18n.init({lang});
    appendBrokenPackTiles(grid);
    window.QuizifyI18n.initPageTranslations();
    var tiles = grid.querySelectorAll('.hero-broken-tile');
    function state(t) {{
        return {{
            name: t.querySelector('.hct-name').textContent,
            why: t.querySelector('.hct-why').textContent,
            full: t.querySelector('.hct-full').textContent,
            fullHidden: t.querySelector('.hct-full').getAttribute('hidden') !== null,
            open: t.classList.contains('open'),
            expanded: t.getAttribute('aria-expanded'),
            disabled: t.getAttribute('aria-disabled'),
            value: t.dataset.value === undefined ? null : t.dataset.value,
            active: t.classList.contains('active')
        }};
    }}
    var before = tiles.map(state);
    tiles[0].click();
    var opened = state(tiles[0]);
    tiles[0].click();
    var closed = state(tiles[0]);
    console.log(JSON.stringify({{ before: before, opened: opened, closed: closed }}));
}})();
"""


def _run(payload: list[dict], lang: str = "de") -> dict:
    source = ADMIN_SOURCES.read_text(encoding="utf-8")
    fns = "\n".join(
        _js_function(source, sig)
        for sig in (
            "function _brokenPacks(",
            "function _setI18nText(",
            "function _brokenPackReason(",
            "function _setBrokenTileOpen(",
            "function _brokenPackTile(",
            "function appendBrokenPackTiles(",
        )
    )
    script = _SCRIPT.format(
        stub=json.dumps(str(_STUB)),
        i18n=json.dumps(str(_I18N)),
        i18njs=json.dumps(str(_JS / "i18n.js")),
        payload=json.dumps(views._render_broken_packs(payload)),
        prelude=NODE_PRELUDE,
        reasons=_js_var(source, "_BROKEN_REASON_KEYS"),
        icon=_js_var(source, "_BROKEN_ICON_SVG"),
        fns=fns,
        lang=json.dumps(lang),
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


_JSON_BROKEN = {
    "file": "familienquiz.json",
    "folder": "/config/quizify/packs",
    "code": "invalid_json",
    "params": {"line": 14, "column": 9},
}


@_NEEDS_NODE
def test_the_tile_reads_cant_be_loaded_and_is_not_selectable() -> None:
    result = _run([_JSON_BROKEN])
    (tile,) = result["before"]
    assert tile["name"] == "familienquiz.json"
    assert tile["why"] == "Lässt sich nicht laden"
    assert tile["disabled"] == "true"
    assert tile["expanded"] == "false"
    assert tile["fullHidden"] is True
    assert tile["value"] is None, "a broken tile must never proxy a pack chip"
    assert tile["active"] is False


@_NEEDS_NODE
def test_a_tap_opens_the_full_reason_and_the_folder() -> None:
    opened = _run([_JSON_BROKEN])["opened"]
    assert opened["open"] is True and opened["expanded"] == "true"
    assert opened["fullHidden"] is False
    assert opened["why"] == "Kein gültiges JSON in Zeile 14, Spalte 9."
    assert "Meist fehlt ein Komma oder eine Klammer." in opened["full"]
    assert "Quizify in Home Assistant neu laden" in opened["full"]
    assert "/config/quizify/packs/" in opened["full"]
    assert opened["active"] is False


@_NEEDS_NODE
def test_a_second_tap_closes_it_again() -> None:
    closed = _run([_JSON_BROKEN])["closed"]
    assert closed["open"] is False and closed["fullHidden"] is True
    assert closed["why"] == "Lässt sich nicht laden"


@_NEEDS_NODE
def test_other_reasons_have_their_own_text_and_no_json_hint() -> None:
    entry = dict(_JSON_BROKEN, file="opa.json", code="no_name", params={})
    opened = _run([entry], lang="en")["opened"]
    assert opened["why"] == "The pack name is missing ('name')."
    assert "comma" not in opened["full"]


@_NEEDS_NODE
def test_one_tile_per_broken_file_and_none_without() -> None:
    two = _run([_JSON_BROKEN, dict(_JSON_BROKEN, file="b.json")])["before"]
    assert [t["name"] for t in two] == ["familienquiz.json", "b.json"]


def test_the_grid_puts_broken_tiles_right_before_the_wish_tile() -> None:
    source = ADMIN_SOURCES.read_text(encoding="utf-8")
    build = _js_function(source, "function buildHeroPackChips(")
    broken_at = build.index("appendBrokenPackTiles(_c.els.heroPackChips)")
    wish_at = build.index("appendWishTile(_c.els.heroPackChips)")
    assert broken_at < wish_at
    # Last thing before the wish tile: after every pack tile has been added.
    assert build.index("seasonTiles.concat(otherTiles)") < broken_at
