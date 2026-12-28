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
    "admin/not-host.js": "QuizifyAdminNotHost",
    "admin/setup.js": "QuizifyAdminSetup",
    "admin/cast.js": "QuizifyAdminCast",
    "admin/house.js": "QuizifyAdminHouse",
    "admin/live-control.js": "QuizifyAdminLiveControl",
    "admin/kick-undo.js": "QuizifyAdminKickUndo",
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


@_NEEDS_NODE
def test_cast_cancel_closes_the_tv_dialog():
    report = _load()
    assert report.get("castOpened")
    assert report.get("castClosed")
    assert report.get("castFocusRestored")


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
def test_every_panel_that_takes_the_core_exposes_bind_and_its_run_steps() -> None:
    """admin.js hands a panel its helpers through ``bind`` and calls ``run<N>``
    where the code used to run inline. Both must exist on the namespace, or
    the core would call something that is not there."""
    api = _load()["api"]
    core = (_JS / "admin.js").read_text("utf-8")
    for ns in PANELS.values():
        # standalone: they take nothing from the core
        if ns in ("QuizifyAdminPackNews", "QuizifyAdminNotHost"):
            continue
        assert api[ns].get("bind") == "function", f"window.{ns}.bind missing"
        runs = re.findall(rf"window\.{ns}\.(run\d+)\(\);", core)
        defined = {k for k in api[ns] if re.fullmatch(r"run\d+", k)}
        assert set(runs) == defined, (
            f"{ns} has init steps {sorted(defined)}, admin.js calls {sorted(set(runs))}: "
            "a step nobody calls is init code that silently never runs"
        )
        for name in runs:
            assert api[ns][name] == "function", f"window.{ns}.{name} missing"
        # The panel is wired before any of its init runs.
        if runs:
            assert core.index(f"window.{ns}.bind(") < core.index(f"window.{ns}.{runs[0]}("), ns


def test_what_admin_js_binds_is_what_each_panel_reads() -> None:
    """The panel keeps ``var x;`` aliases and fills them in ``bind(core)``; the
    core's context object is where they come from. A name read in the panel and
    missing from the context is ``undefined`` until the day it is called, so
    check both sides here, plus every cross-panel reference."""
    core = (_JS / "admin.js").read_text("utf-8")
    texts = {ns: (_JS / rel).read_text("utf-8") for rel, ns in PANELS.items()}
    exported = {}
    for ns, text in texts.items():
        body = text[text.index(f"window.{ns} = {{") :]
        exported[ns] = set(re.findall(r"^\s+(?:get |set )?(\w+)\s*(?::|\()", body, re.M))
    for ns, text in texts.items():
        if "function bind(core)" not in text:
            continue
        bind = text[text.index("function bind(core)") :]
        bind = bind[: bind.index("\n    }\n")]
        ctx = core[core.index(f"window.{ns}.bind({{") :]
        ctx = ctx[: ctx.index("\n    });")]
        provided = set(re.findall(r"^\s+(?:get )?(\w+)\s*(?::|\()", ctx, re.M))
        wanted = set(re.findall(r"core\.(\w+)", bind)) | set(re.findall(r"_c\.(\w+)", text))
        assert wanted <= provided, f"{ns} reads {sorted(wanted - provided)} that admin.js does not hand it"
    sources = {"admin.js": core, **{ns: t for ns, t in texts.items()}}
    for where, text in sources.items():
        for ns, name in re.findall(r"window\.(QuizifyAdmin\w+)\.(\w+)", text):
            if ns in exported and name != "bind":
                assert name in exported[ns], f"{where} reads window.{ns}.{name}, which it does not export"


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


@_NEEDS_NODE
def test_party_lights_remain_editable_after_loading_with_effects_off():
    script = r"""
require(process.argv[1]);
const assert = require('node:assert/strict');
QZ.els(['house-enable-toggle', 'house-light-list']);
QZ.load(process.argv[2]);
const house = window.QuizifyAdminHouse;
let saved;
house.bind({
    on: (el, event, fn) => el.addEventListener(event, fn),
    _sendLobbyPush: (key, cfg) => { saved = cfg; },
    _t: key => key
});
house.run1();
house._populateHouseEntities({lights:[{entity_id:'light.desk'}]}, house._readHouseConfig());
const {enable, lightList} = house._houseEls;
const cb = lightList.children[0].children[0];
// The DOM stub supports attribute selectors but not input[type=checkbox].
lightList.querySelectorAll = () => [cb];
assert.equal(enable.checked, false);
assert.ok(!cb.disabled);
cb.checked = true;
cb.dispatch('change');
assert.equal(saved.enabled, false);
assert.deepEqual(saved.light_entities, ['light.desk']);
enable.checked = true;
enable.dispatch('change');
assert.ok(!cb.disabled);
cb.checked = false;
cb.dispatch('change');
assert.equal(saved.enabled, true);
assert.deepEqual(saved.light_entities, []);
"""
    result = subprocess.run(
        ["node", "-e", script, str(_SMOKE.parent / "dom_stub.js"), str(_JS / "admin" / "house.js")],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr


@_NEEDS_NODE
def test_setup_bind_checks_its_context_and_guards_calls_before_bind() -> None:
    """#1503: setup.js takes one context object. A missing collaborator is named
    at bind() time, and a public function called before bind() fails with a
    clear error rather than a TypeError deep inside."""
    script = f"""
require({json.dumps(str(Path(__file__).parent / "fixtures" / "dom_stub.js"))});
QZ.load({json.dumps(str(_JS / "icons.js"))});
QZ.load({json.dumps(str(_JS / "utils.js"))});
QZ.load({json.dumps(str(_JS / "admin" / "setup.js"))});
var S = window.QuizifyAdminSetup, out = {{}};
function msg(fn) {{ try {{ fn(); return null; }} catch (e) {{ return String(e.message); }} }}
out.before = msg(function () {{ S.run1(); }});
out.empty = msg(function () {{ S.bind({{}}); }});
var ctx = {{}};
['els','_t','_adminFetch','_applyLanguage','openConfirmModal','closeConfirmModal',
 'showErrorToast','_pushDifficulty','_sendLobbyPush','on','kickWithUndo',
 'pendingKickName','dropPendingKick','flushPendingKick','house',
 'send','redirectToPlayer'].forEach(function (k) {{ ctx[k] = function () {{}}; }});
delete ctx.kickWithUndo;
out.partial = msg(function () {{ S.bind(ctx); }});
console.log(JSON.stringify(out));
"""
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert "before bind" in out["before"]
    assert "els" in out["empty"] and "redirectToPlayer" in out["empty"]
    assert "kickWithUndo" in out["partial"] and "els" not in out["partial"]
