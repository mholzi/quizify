"""admin.bundle.js loads in file order without a ReferenceError (#1344).

The host page is not a module system: ``admin.html`` loads one plain script, so
a panel that references something defined later, or something that only exists
inside ``admin.js``, fails nowhere but in the browser, where no Python test
looks. This evaluates the built bundle top to bottom under node against a
forgiving DOM stub and checks:

* the bundle evaluates to the end without an exception (ReferenceError and
  friends are what concatenation order produces);
* every panel's ``window.QuizifyAdmin*`` namespace exists afterwards;
* each panel, evaluated alone in an empty context, loads: it must not need
  admin.js at load time;
* the page loads the bundle, not the individual files, and the service worker
  precaches the same file.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_WWW = _REPO / "custom_components" / "quizify" / "www"
_JS = _WWW / "js"
_SMOKE = Path(__file__).resolve().parent / "fixtures" / "admin_bundle_smoke.js"

sys.path.insert(0, str(_REPO / "scripts"))
import build_bundle  # noqa: E402

#: Panel module -> the namespace it publishes. Add a row with each new panel.
PANELS = {
    "admin/pack-news.js": "QuizifyAdminPackNews",
    "admin/house.js": "QuizifyAdminHouse",
    "admin/live-control.js": "QuizifyAdminLiveControl",
}

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)


def _load() -> dict:
    panels = [str(_JS / rel) for rel in PANELS]
    res = subprocess.run(
        ["node", str(_SMOKE), str(_JS / "admin.bundle.js"), *panels],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_every_panel_is_listed_in_the_bundle_before_the_core() -> None:
    mods = build_bundle.ADMIN_MODULES
    assert mods[-1] == "admin.js", "the core goes last: it calls the panels at init"
    for rel in PANELS:
        assert rel in mods, f"{rel} is not bundled — the host page would never load it"
        assert mods.index(rel) < mods.index("admin.js"), f"{rel} must load before admin.js"
    on_disk = {
        f"admin/{p.name}" for p in (_JS / "admin").glob("*.js")
    }
    assert on_disk == set(PANELS), (
        "panel files and PANELS (this test) disagree — a new panel needs a row "
        f"here: {sorted(on_disk ^ set(PANELS))}"
    )


@_NEEDS_NODE
def test_bundle_evaluates_without_error_and_publishes_every_namespace() -> None:
    report = _load()
    assert "preload" not in report, f"icons.js/utils.js failed in the stub: {report['preload']}"
    assert report["error"] is None, f"admin.bundle.js threw on load: {report['error']}"
    for ns in PANELS.values():
        assert ns in report["namespaces"], f"window.{ns} missing after load"


@_NEEDS_NODE
def test_each_panel_loads_on_its_own() -> None:
    report = _load()
    for rel, err in report["modules"].items():
        assert err is None, f"{rel} needs something from outside itself at load: {err}"


@_NEEDS_NODE
def test_smoke_would_catch_a_reference_to_a_later_definition(tmp_path: Path) -> None:
    """The harness is only worth having if it fails on the bug it is for."""
    bad = tmp_path / "bad.bundle.js"
    bad.write_text(
        "(function () { window.QuizifyAdminX = { go: laterDefined() }; })();\n"
        "function laterDefined() { return notDeclaredAnywhere; }\n",
        "utf-8",
    )
    res = subprocess.run(
        ["node", str(_SMOKE), str(bad)], capture_output=True, text=True, check=False
    )
    report = json.loads(res.stdout)
    assert report["error"] and report["error"]["name"] == "ReferenceError"


def test_admin_page_loads_the_bundle_not_the_sources() -> None:
    html = (_WWW / "admin.html").read_text("utf-8")
    scripts = re.findall(r'<script src="/quizify/static/js/([^"?]+)', html)
    assert "admin.bundle.js" in scripts
    assert "admin.js" not in scripts
    assert not any(s.startswith("admin/") for s in scripts)
    assert scripts.index("common.bundle.js") < scripts.index("admin.bundle.js")


def test_service_worker_precaches_the_bundle_the_page_loads() -> None:
    sw = (_WWW / "sw.js").read_text("utf-8")
    assert "js/admin.bundle.js?v={{ASSET_VER}}" in sw
    assert "js/admin.js?" not in sw
