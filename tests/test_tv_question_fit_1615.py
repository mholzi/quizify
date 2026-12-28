"""Long questions and answers are sized to the space the TV column has left."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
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


# Runs in its own interpreter: the suite's event loop and socket guard stay
# out of the browser's way.
_BROWSER = r"""
import re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

www = Path(sys.argv[1])
js = (www / "js" / "dashboard.js").read_text(encoding="utf-8")
fit = js[js.index("function fitTVQuestion("):js.index("// End TV question fitting")]
page_html = (www / "dashboard.html").read_text(encoding="utf-8")
page_html = re.sub(r"<script\b.*?</script>|<link\b[^>]*>", "", page_html, flags=re.S)
css = (www / "css" / "tv.css").read_text(encoding="utf-8")

FILL = '''() => {
  const view = document.getElementById('question-view');
  view.classList.add('active');
  const long = 'Which of these rather long descriptions is the correct one? ';
  document.getElementById('question-text').textContent = long.repeat(4);
  document.getElementById('answers-grid').innerHTML = [1, 2, 3].map(() =>
    '<div class="dashboard-answer"><span class="answer-label">A</span>' +
    '<span class="answer-text">' + long.repeat(2) + '</span></div>').join('');
}'''

with sync_playwright() as p:
    try:
        browser = p.chromium.launch()
    except Exception as err:
        print(err)
        sys.exit(77)
    for width, height in ((1920, 1080), (1280, 720)):
        sizes = {}
        for motion in ("no-preference", "reduce"):
            page = browser.new_page(
                viewport={"width": width, "height": height}, reduced_motion=motion
            )
            page.set_content(page_html)
            page.add_style_tag(content=css)
            page.evaluate(FILL)
            page.wait_for_timeout(1000)
            sizes[motion] = page.evaluate(
                "() => { " + fit + "const left = document.getElementById("
                "'dashboard-left'); fitTVQuestion(left); return parseInt("
                "document.getElementById('question-body').style"
                ".getPropertyValue('--question-unit') || '0', 10); }"
            )
            page.close()
        print(width, height, sizes)
        assert sizes["reduce"] == sizes["no-preference"] > 10, sizes
    browser.close()
"""


def test_reduced_motion_fits_like_normal_motion() -> None:
    pytest.importorskip("playwright")
    result = subprocess.run(
        [sys.executable, "-c", _BROWSER, str(WWW)],
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )
    if result.returncode == 77:
        pytest.skip("no Chromium for Playwright")
    assert result.returncode == 0, result.stdout + result.stderr


def test_reduced_motion_switches_transitions_off_in_the_fitted_columns() -> None:
    css = (WWW / "css" / "tv.css").read_text(encoding="utf-8")
    assert re.search(
        r":is\(#question-view, #lightning-view\) \.dashboard-left \*::after \{\s*"
        r"transition: none !important;",
        css,
    )
