"""All of the host page's source, for tests that read it as text (#1344).

``admin.js`` used to hold the whole host page. The panels now live beside it in
``www/js/admin/`` (see ``scripts/build_bundle.py``), so a test that greps
``admin.js`` alone would quietly stop looking at everything that moved.
Every such test reads ``ADMIN_SOURCES`` instead: the core first, then each file
in ``js/admin/`` in name order, joined by a newline. A ``not in`` check
therefore covers all of it, and an ``in`` check finds the code wherever it
lives.
"""

from __future__ import annotations

from pathlib import Path

_JS = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www" / "js"
CORE = _JS / "admin.js"
PANELS_DIR = _JS / "admin"


def admin_files() -> list[Path]:
    """admin.js followed by every panel module, in a stable order."""
    return [CORE, *sorted(PANELS_DIR.glob("*.js"))]


class AdminSources:
    """Quacks like the ``admin.js`` Path for the one thing tests do with it."""

    def read_text(self, encoding: str = "utf-8", errors: str | None = None) -> str:
        return "\n".join(p.read_text(encoding=encoding, errors=errors) for p in admin_files())

    name = "admin.js (+ js/admin/*.js)"

    def exists(self) -> bool:
        return all(p.exists() for p in admin_files())

    def __str__(self) -> str:
        return "admin.js + js/admin/*.js"


ADMIN_SOURCES = AdminSources()


def read_js(name: str) -> str:
    """``js/<name>`` as text; ``admin.js`` means the core plus every panel."""
    if name == "admin.js":
        return ADMIN_SOURCES.read_text()
    return (_JS / name).read_text(encoding="utf-8")


#: For the node harnesses that lift functions out of the page and run them
#: against stand-in globals. A panel reads the core's state through
#: ``_c.<name>`` and another panel's through ``window.QuizifyAdmin<Panel>.<name>``;
#: this maps both back onto the harness's own globals (``var currentPhase``,
#: ``var _houseEls`` ...), which is what the page's single closure used to be.
NODE_PRELUDE = r"""
// `new Function` runs in the global scope, so it sees the harness's top-level
// `let` / `const` as well as its `var` and function declarations.
var _c = new Proxy({}, {
    get: function (_t, k) {
        if (typeof k !== 'string') return undefined;
        try { return (new Function('return ' + k))(); } catch (e) { return undefined; }
    },
    set: function (_t, k, v) { (new Function('v', k + ' = v;'))(v); return true; }
});
if (typeof window === 'undefined') { global.window = global; }
window.QuizifyAdminCast = window.QuizifyAdminSetup = window.QuizifyAdminHouse =
    window.QuizifyAdminLiveControl = window.QuizifyAdminKickUndo = _c;
// #1585: the lobby roster asks the kick-undo panel whether a guest is inside
// their undo window. No harness kicks anyone unless it lifts the real ones.
function pendingKickName() { return null; }
function dropPendingKick() {}
function flushPendingKick() {}
// The TV button is only there with Home Assistant Cast; no harness has one.
function renderCastButton() {}
function checkCastAvailable() {}
"""
