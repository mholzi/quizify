# ruff: noqa: E501
"""The leaderboard FLIP loops read every layout value before writing any (#1439).

Interleaving ``getBoundingClientRect`` (read) with ``style.transform`` (write)
and ``offsetWidth`` (second read) forced a synchronous layout per row on the
TV and one per row on phones. The TV loop is run for real under node with rows
that log every read and write; the phone loop is a function inside a big module
so its source is checked for the same two-pass shape.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_JS = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "quizify"
    / "www"
    / "js"
)

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)


def _flip_rows_source() -> str:
    source = (_JS / "dashboard.js").read_text("utf-8")
    start = source.index("    function flipRows(")
    end = source.index("\n    }\n", start) + len("\n    }\n")
    return source[start:end]


_SCRIPT = """
var log = [];
var timeouts = [];
function makeRow(name, top) {
    var cls = {};
    return {
        classList: {
            add: function () { for (var i = 0; i < arguments.length; i++) cls[arguments[i]] = 1; },
            remove: function () { for (var i = 0; i < arguments.length; i++) delete cls[arguments[i]]; },
            has: function (c) { return !!cls[c]; }
        },
        style: {
            set transform(v) { log.push('write:' + name); this._t = v; },
            get transform() { return this._t || ''; }
        },
        getBoundingClientRect: function () { log.push('read:' + name); return { top: top }; },
        get offsetWidth() { log.push('force:' + name); return 10; }
    };
}
var window = { QuizifyRenderShared: { prefersReducedMotion: function () { return false; } } };
var setTimeout = function (fn) { timeouts.push(fn); };
%(flip)s
var rows = [makeRow('a', 0), makeRow('b', 50), makeRow('c', 100)];
var oldTop = { a: 100, b: 0, c: 50 };
flipRows(rows, ['a', 'b', 'c'], oldTop, ['b', 'c', 'a'], false);
console.log(JSON.stringify({
    log: log,
    flipping: rows.map(function (r) { return r.classList.has('is-flipping'); }),
    movedUp: rows.map(function (r) { return r.classList.has('moved-up'); }),
    cleared: rows.map(function (r) { return r.style.transform; })
}));
"""


@_NEEDS_NODE
def test_tv_flip_reads_all_rows_then_writes_all_rows_with_one_forced_layout() -> None:
    script = _SCRIPT % {"flip": _flip_rows_source()}
    out = json.loads(
        subprocess.run(
            ["node", "-e", script], capture_output=True, text=True, check=True
        )
        .stdout.strip()
        .splitlines()[-1]
    )
    log = out["log"]
    assert log.count("force:a") + log.count("force:b") + log.count("force:c") == 1
    last_read = max(i for i, e in enumerate(log) if e.startswith("read:"))
    first_write = min(i for i, e in enumerate(log) if e.startswith("write:"))
    force = next(i for i, e in enumerate(log) if e.startswith("force:"))
    assert last_read < first_write < force, log
    # Same visual result: every row moved, the ones that gained a place are tinted.
    assert out["flipping"] == [True, True, True]
    assert out["movedUp"] == [True, False, False]
    assert out["cleared"] == ["", "", ""]


def test_phone_flip_has_a_pure_read_pass_before_any_write() -> None:
    source = (_JS / "player-game.js").read_text("utf-8")
    block = source[source.index("// FLIP: animate from old positions to new") :]
    block = block[: block.index("if (ghosts.length) RS.slideRemoved")]
    first_write = block.index("moves.forEach")
    read_pass = block[:first_write]
    assert "getBoundingClientRect" in read_pass
    assert ".style." not in read_pass, (
        "layout reads and style writes are interleaved again"
    )
    assert block.count("getBoundingClientRect") == 1
