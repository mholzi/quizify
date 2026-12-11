"""The not-host page says why pairing failed and offers a retry (#1443).

Three parts, all under node against the real sources:

* ``utils.js`` ``pairAdmin`` records *why* a pairing came back empty
  (``lastPairReason``): not signed in, signed in but not an administrator
  (the 401 body's ``reason``), sign-in expired, Home Assistant didn't answer;
* ``admin.js`` shows "Checking your Home Assistant sign-in..." instead of the
  verdict while the first pairing is in flight, then the verdict plus one
  matching reason line, and "Try again" runs one more pairing and presents
  its token;
* the server's 401 carries the ``reason`` (tests/test_admin_pairing_ha_signin).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.admin_sources import ADMIN_SOURCES
from tests.test_not_host_page_1053 import _block

REPO = Path(__file__).resolve().parent.parent
WWW = REPO / "custom_components" / "quizify" / "www"
UTILS = WWW / "js" / "utils.js"
LOCALES = ("en", "de", "fr", "es")

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_UTILS_SCRIPT = r"""
const fs = require('fs');
global.window = global;
let store = {};
global.localStorage = { getItem: k => (k in store ? store[k] : null),
                        setItem: (k, v) => { store[k] = String(v); } };
global.sessionStorage = { getItem: () => null };
global.setTimeout = (fn, ms, v) => { return 0; };
let respond = null;
global.fetch = () => respond();
eval(fs.readFileSync(%(utils)s, 'utf8'));
const U = window.QuizifyUtils;
const json = (status, body) => () => Promise.resolve({
    ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
async function run(setup) {
    store = {};
    window.parent = window;                 // a tab of its own
    window.hassConnection = undefined;
    setup();
    const tok = await U.pairAdmin();
    return { tok: tok, reason: U.lastPairReason() };
}
(async () => {
    const out = {};
    out.notSignedIn = await run(() => {});
    out.expired = await run(() => {
        store.hassTokens = JSON.stringify({ access_token: 'x', expires: 1 }); });
    const signedIn = () => { store.hassTokens = JSON.stringify({
        access_token: 'ha', expires: Date.now() + 3600000 }); };
    out.notAdmin = await run(() => { signedIn();
        respond = json(401, { error: 'unauthorized', reason: 'not_admin' }); });
    out.invalid = await run(() => { signedIn();
        respond = json(401, { error: 'unauthorized', reason: 'invalid_token' }); });
    out.noBody = await run(() => { signedIn(); respond = () => Promise.resolve({
        ok: false, status: 401, json: () => Promise.reject(new Error('x')) }); });
    out.unavailable = await run(() => { signedIn();
        respond = json(503, { error: 'token_store_unreadable' }); });
    out.network = await run(() => { signedIn();
        respond = () => Promise.reject(new TypeError('Failed to fetch')); });
    out.ok = await run(() => { signedIn();
        respond = json(200, { admin_session_token: 'tok-1' }); });
    out.stored = store.quizify_admin_token || null;
    // inside the Home Assistant frame, the connection never delivered a token
    store = {};
    window.parent = { hassConnection: undefined,
                      document: { querySelector: () => null } };
    out.inFrame = { tok: await U.pairAdmin(), reason: U.lastPairReason() };
    console.log(JSON.stringify(out));
})();
"""


def _node(script: str) -> dict:
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def pairing() -> dict:
    return _node(_UTILS_SCRIPT % {"utils": json.dumps(str(UTILS))})


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("notSignedIn", "not_signed_in"),
        ("expired", "expired"),
        ("notAdmin", "not_admin"),
        ("invalid", "expired"),
        ("noBody", "expired"),
        ("unavailable", "no_answer"),
        ("network", "no_answer"),
        ("inFrame", "no_answer"),
    ],
)
def test_pair_admin_records_why_it_failed(
    pairing: dict, case: str, reason: str
) -> None:
    assert pairing[case] == {"tok": None, "reason": reason}


def test_a_successful_pairing_has_no_reason(pairing: dict) -> None:
    assert pairing["ok"] == {"tok": "tok-1", "reason": None}


# ---------------------------------------------------------------- the page

_PAGE_SCRIPT = r"""
global.window = global;
function el(extra) { return Object.assign({ hidden: false, dataset: {} }, extra); }
const checking = el(), hero = el();
const spans = ['not_signed_in', 'not_admin', 'expired', 'no_answer'].map(
    r => el({ dataset: { reason: r }, hidden: true }));
const line = el({ hidden: true, querySelectorAll: () => spans });
let clickRetry = null;
const retry = el({ addEventListener: (_e, fn) => { clickRetry = fn; } });
const byId = { 'not-host-checking': checking, 'not-host-hero': hero,
               'not-host-reason': line, 'not-host-retry': retry };
global.document = { getElementById: id => byId[id] || null };
var pending = [], WATCH = [], REASON = null, WIRE = [];
window.QuizifyUtils = {
    pairAdmin: () => new Promise(res => pending.push(res)),
    lastPairReason: () => REASON,
    watchAdminPairing: cb => { WATCH.push(cb); },
};
%(module)s
const present = tok => WIRE.push(tok);
function shown() {
    return { checking: !checking.hidden, hero: !hero.hidden, line: !line.hidden,
             reasons: spans.filter(s => !s.hidden).map(s => s.dataset.reason) };
}
const tick = () => new Promise(r => setImmediate(r));
(async () => {
    const out = {};
    window.QuizifyAdminNotHost.enter(present);
    out.pending = shown();
    out.watchers = WATCH.length;
    REASON = 'not_admin';
    pending.shift()(null);
    await tick();
    out.failed = shown();
    out.firstVisitPresented = WIRE.slice();   // the watcher presents its own
    clickRetry({ preventDefault() {} });      // "Try again"
    out.retrying = shown();
    pending.shift()('tok-2');
    await tick();
    out.retryPresented = WIRE.slice();
    // unknown reason falls back to "didn't answer"
    clickRetry({ preventDefault() {} });
    REASON = null;
    pending.shift()(null);
    await tick();
    out.unknown = shown();
    console.log(JSON.stringify(out));
})();
"""


def _page() -> dict:
    module = (WWW / "js" / "admin" / "not-host.js").read_text(encoding="utf-8")
    return _node(_PAGE_SCRIPT % {"module": module})


@pytest.fixture(scope="module")
def page() -> dict:
    return _page()


def test_the_first_pairing_shows_checking_instead_of_the_verdict(page: dict) -> None:
    assert page["pending"] == {
        "checking": True,
        "hero": False,
        "line": False,
        "reasons": [],
    }


def test_a_failed_pairing_shows_the_verdict_and_one_reason_line(page: dict) -> None:
    assert page["failed"] == {
        "checking": False,
        "hero": True,
        "line": True,
        "reasons": ["not_admin"],
    }


def test_try_again_checks_again_and_presents_a_new_token(page: dict) -> None:
    assert page["retrying"]["checking"] is True
    assert page["retrying"]["line"] is False
    assert page["firstVisitPresented"] == []
    assert page["retryPresented"] == ["tok-2"]
    assert page["watchers"] == 1


def test_an_unknown_reason_says_home_assistant_did_not_answer(page: dict) -> None:
    assert page["unknown"]["reasons"] == ["no_answer"]
    assert page["unknown"]["line"] is True


def test_admin_js_hands_the_pairing_to_the_module() -> None:
    src = ADMIN_SOURCES.read_text(encoding="utf-8")
    assert "window.QuizifyAdminNotHost.enter(" in _block(
        src, "function enterNotHost() {"
    )


@pytest.mark.parametrize("locale", LOCALES)
def test_new_strings_in_every_locale(locale: str) -> None:
    data = json.loads((WWW / "i18n" / f"{locale}.json").read_text("utf-8"))
    for key in (
        "checking",
        "retry",
        "reasonNotSignedIn",
        "reasonNotAdmin",
        "reasonExpired",
        "reasonNoAnswer",
    ):
        assert data["notHost"][key]
