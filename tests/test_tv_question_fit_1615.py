"""Long questions and answers are sized to the space the TV column has left."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"
JS = (WWW / "js" / "dashboard.js").read_text(encoding="utf-8")

_SCRIPT = r"""
const assert = require('node:assert/strict');
let unit = null;
const window = { innerWidth: 1920, innerHeight: 1080 };
const prompt = { offsetHeight: 50 };
// The body grows with the type size: 20 px of height per px of unit.
const body = {
    style: {
        setProperty: (k, v) => { unit = parseInt(v, 10); },
        removeProperty: () => { unit = null; },
    },
    querySelector: () => prompt,
    get offsetHeight() { return unit * 20; },
    scrollWidth: 100,
    clientWidth: 100,
};
const left = { clientHeight: 2000, querySelector: () => body };
FIT_FUNCTION

fitTVQuestion(left);
assert.equal(unit, 39);          // short content: the largest size
left.clientHeight = 502;
fitTVQuestion(left);
assert.equal(unit, 25);          // long content: the largest size that fits
prompt.offsetHeight = 0;
fitTVQuestion(left);
assert.equal(unit, null);        // nothing on screen: no leftover size
prompt.offsetHeight = 50;
window.innerWidth = 768;
fitTVQuestion(left);
assert.equal(unit, null);        // narrow screens keep the stylesheet sizes
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_fit_picks_the_largest_size_that_fits() -> None:
    start = JS.index("function fitTVQuestion(")
    fit = JS[start : JS.index("// End TV question fitting")]
    result = subprocess.run(
        ["node", "-e", _SCRIPT.replace("FIT_FUNCTION", fit)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_question_and_lightning_columns_are_watched() -> None:
    for view in ("question-view", "lightning-view"):
        assert (
            f"watchTVQuestion(document.querySelector('#{view} .dashboard-left'))" in JS
        )
    css = (WWW / "css" / "tv.css").read_text(encoding="utf-8")
    assert "font-size: calc(var(--question-unit, 3vh) * 1.52)" in css
