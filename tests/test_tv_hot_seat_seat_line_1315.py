"""#1315 - the TV names the seat holder while the chair's question runs."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_WWW = _REPO / "custom_components" / "quizify" / "www"
_DASHBOARD = _WWW / "js" / "dashboard.js"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"
_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="no node")


def _fn(source: str, signature: str) -> str:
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
    raise AssertionError(signature)


def _run(msg: dict, then: str = "") -> dict:
    source = _DASHBOARD.read_text(encoding="utf-8")
    block = source[source.index("var els = {") :]
    block = block[: block.index("};") + 2]
    ids = sorted(set(re.findall(r"getElementById\('([^']+)'\)", block)))
    bodies = "\n".join(
        _fn(source, s)
        for s in (
            "function hotSeatT(key, vars, fallback)",
            "function hotSeatFrame(round, total)",
            "function handleHotSeatQuestion(msg)",
            "function handleHotSeatAwarded(msg)",
        )
    )
    script = f"""
'use strict';
require({json.dumps(str(_STUB))});
QZ.els({json.dumps(ids)});
function showView() {{}}
function renderQuestionImage() {{}}
var currentPhase = '';
var QuizifyI18n;
window.QuizifyRenderShared = {{ hotSeatAward: function () {{ return {{ text: 'x' }}; }} }};
window.QuizifyI18n = {{ t: function (k, v) {{
    return k === 'hotSeat.tvSeatLine' ? 'SEAT ' + v.name : k; }} }};
{block}
// the real handleQuestionStarted clears the line first; model that
function handleQuestionStarted(m) {{
    els.questionCategory.textContent = m.category || '';
    els.questionCategory.classList.remove('dashboard-category--hot-seat');
}}
{bodies}
handleHotSeatQuestion({json.dumps(msg)});
var out = {{ text: els.questionCategory.textContent,
    hot: els.questionCategory.classList.contains('dashboard-category--hot-seat') }};
{then}
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(r.stdout.strip().splitlines()[-1])


@_NEEDS_NODE
def test_seat_holder_named_above_question() -> None:
    out = _run({"question": "Q?", "answers": [], "winner": "Anna", "category": "Geo"})
    assert out == {"text": "SEAT Anna", "hot": True}


@_NEEDS_NODE
def test_name_is_text_not_html() -> None:
    out = _run({"question": "Q?", "winner": "<b>x</b>"})
    assert out["text"] == "SEAT <b>x</b>"


@_NEEDS_NODE
def test_no_winner_keeps_plain_category() -> None:
    out = _run({"question": "Q?", "category": "Geo"})
    assert out == {"text": "Geo", "hot": False}


@_NEEDS_NODE
def test_awarded_frame_clears_modifier() -> None:
    out = _run(
        {"question": "Q?", "winner": "Anna"},
        "handleHotSeatAwarded({}); out.after = els.questionCategory.classList"
        ".contains('dashboard-category--hot-seat');",
    )
    assert out["after"] is False


def test_every_category_write_resets_the_modifier() -> None:
    src = _DASHBOARD.read_text(encoding="utf-8")
    lines = src.splitlines()
    for i, line in enumerate(lines):
        if "els.questionCategory.textContent =" in line and "hotSeatT" not in line:
            if "tvSeatLine" in lines[i + 1] if i + 1 < len(lines) else False:
                continue
            assert "dashboard-category--hot-seat" in lines[i + 1], i + 1


def test_snapshot_path_forwards_winner() -> None:
    src = _fn(
        _DASHBOARD.read_text(encoding="utf-8"),
        "function renderHotSeatFromSnapshot(hs, round, total)",
    )
    assert "winner: hs.winner" in src


@pytest.mark.parametrize("lang", ["en", "de", "es", "fr"])
def test_i18n_key_in_every_locale(lang: str) -> None:
    data = json.loads((_WWW / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
    assert "{name}" in data["hotSeat"]["tvSeatLine"]


def test_css_modifier_uses_token() -> None:
    css = (_WWW / "css" / "src" / "10-tv.css").read_text(encoding="utf-8")
    m = re.search(r"\.dashboard-category--hot-seat \{([^}]*)\}", css)
    assert m and "var(--coral-ink)" in m.group(1)
