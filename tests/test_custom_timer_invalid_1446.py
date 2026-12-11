"""#1446 - the custom timer field flags an out-of-range number while typing."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.admin_sources import ADMIN_SOURCES
from tests.test_mixed_tile_language_866 import _js_function

_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

_SCRIPT = """
var TIMER_MIN = 5;
var TIMER_MAX = 300;
{func}
function field(v) {{
    var cls = {{}};
    var attrs = {{}};
    return {{
        value: v,
        classList: {{ toggle: function (c, on) {{ cls[c] = !!on; }} }},
        setAttribute: function (k, val) {{ attrs[k] = val; }},
        state: function () {{ return {{ invalid: !!cls.invalid, aria: attrs['aria-invalid'] }}; }}
    }};
}}
var out = {{}};
['3', '4', '5', '30', '300', '301', '500', '', 'abc'].forEach(function (v) {{
    var f = field(v);
    _flagTimerRange(f);
    out[v] = f.state();
}});
console.log(JSON.stringify(out));
"""


def _run() -> dict:
    source = ADMIN_SOURCES.read_text(encoding="utf-8")
    script = _SCRIPT.format(func=_js_function(source, "function _flagTimerRange("))
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


@_NEEDS_NODE
@pytest.mark.parametrize("typed", ["3", "4", "301", "500", "abc"])
def test_out_of_range_input_is_flagged(typed: str) -> None:
    assert _run()[typed] == {"invalid": True, "aria": "true"}


@_NEEDS_NODE
@pytest.mark.parametrize("typed", ["5", "30", "300", ""])
def test_in_range_or_empty_input_is_not_flagged(typed: str) -> None:
    assert _run()[typed] == {"invalid": False, "aria": "false"}


def test_the_input_and_change_handlers_both_use_it() -> None:
    source = ADMIN_SOURCES.read_text(encoding="utf-8")
    handlers = source.split("if (timerCustomInput) {")[1].split("if (lightningToggle)")[0]
    assert handlers.count("_flagTimerRange(timerCustomInput)") == 2


def test_the_invalid_state_has_a_style() -> None:
    css = (
        Path(__file__).resolve().parent.parent
        / "custom_components/quizify/www/css/styles.css"
    ).read_text(encoding="utf-8")
    assert ".timer-custom-input.invalid" in css
