"""The sidebar launcher shows that pairing is in progress (#1448).

On the Android Companion the Open button waits (up to 5 s) for the pairing
before it navigates; it used to sit there unchanged. It now pulses with
"Opening…" while waiting, and when pairing resolved to nothing a one-line hint
under the button says the host could not be confirmed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"
HTML = (WWW / "launcher.html").read_text(encoding="utf-8")
LOCALES = ("en", "de", "fr", "es", "nl")

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_SCRIPT = r"""
global.window = global;
const make = () => ({ classList: { _s: new Set(),
    add(c) { this._s.add(c); }, contains(c) { return this._s.has(c); } },
    attrs: {}, textContent: '', handlers: {},
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(e, fn) { this.handlers[e] = fn; } });
const els = { openBtn: make(), openLabel: make(), hint: make(),
              embeddedBtn: make(), embeddedLabel: make() };
els.openLabel.textContent = 'Open Quizify';
global.document = { getElementById: id => els[id] || null };
let loadHandler = null;
global.addEventListener = (e, fn) => { if (e === 'load') loadHandler = fn; };
Object.defineProperty(global, 'navigator', {
    value: { userAgent: __UA__ }, configurable: true });
const location = { href: '' };
global.location = location;
let resolvePairing;
window.QuizifyUtils = { pairAdmin: () => new Promise(r => { resolvePairing = r; }) };
window.QuizifyI18n = {
    init: async () => {}, initPageTranslations() {},
    getPreferredLanguage: () => 'en',
    t: k => ({ 'launcher.opening': 'Opening…',
               'launcher.pairingFailed': 'FAILED-HINT' }[k] || k) };
global.setTimeout = (fn, ms) => 0;
SCRIPT_BODY
const tick = () => new Promise(r => setImmediate(r));
(async () => {
    const out = {};
    await loadHandler();
    out.before = { cls: els.openBtn.classList.contains('opening'),
                   label: els.openLabel.textContent, hint: els.hint.textContent };
    const evt = { prevented: false, preventDefault() { this.prevented = true; } };
    els.__BUTTON__.handlers.click(evt);
    out.waiting = { cls: els.openBtn.classList.contains('opening'),
                    label: els.openLabel.textContent,
                    busy: els.openBtn.attrs['aria-busy'], prevented: evt.prevented,
                    navigated: location.href };
    resolvePairing(null);
    await tick(); await tick();
    out.after = { navigated: location.href, hint: els.hint.textContent };
    console.log(JSON.stringify(out));
})();
"""


def _script_body() -> str:
    scripts = re.findall(r"<script>(.*?)</script>", HTML, re.S)
    assert len(scripts) == 1
    return scripts[0]


def _run(ua: str, button: str = "openBtn") -> dict:
    script = (
        _SCRIPT.replace("__BUTTON__", button)
        .replace("SCRIPT_BODY", _script_body())
        .replace("__UA__", json.dumps(ua))
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, encoding="utf-8", check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


ANDROID = "Mozilla/5.0 (Linux; Android 14) Home Assistant/2024.12"
DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X) Safari/605"


def test_embedded_admin_waits_for_pairing_and_navigates_the_panel():
    assert 'id="embeddedBtn" href="/quizify/admin" target="_self"' in HTML
    result = _run(DESKTOP, "embeddedBtn")
    assert result["waiting"]["prevented"]
    assert result["waiting"]["navigated"] == ""
    assert result["after"]["navigated"] == "/quizify/admin"


def test_android_button_pulses_with_opening_while_waiting() -> None:
    r = _run(ANDROID)
    assert r["before"] == {"cls": False, "label": "Open Quizify", "hint": ""}
    assert r["waiting"] == {
        "cls": True,
        "label": "Opening…",
        "busy": "true",
        "prevented": True,
        "navigated": "",
    }


def test_a_pairing_that_resolved_to_null_shows_one_hint_line() -> None:
    r = _run(ANDROID)
    assert r["after"] == {"navigated": "/quizify/admin", "hint": "FAILED-HINT"}


def test_other_browsers_keep_the_native_link() -> None:
    r = _run(DESKTOP)
    assert r["waiting"]["cls"] is False
    assert r["waiting"]["prevented"] is False
    assert r["waiting"]["label"] == "Open Quizify"


def test_the_pulse_class_is_the_existing_one() -> None:
    assert re.search(r"\.opening\s*\{\s*animation: pulse", HTML)
    assert 'id="hint"' in HTML


@pytest.mark.parametrize("locale", LOCALES)
def test_new_strings_in_every_locale(locale: str) -> None:
    data = json.loads((WWW / "i18n" / f"{locale}.json").read_text("utf-8"))
    assert data["launcher"]["opening"].endswith("…")
    assert data["launcher"]["pairingFailed"]
    assert data["launcher"]["openEmbedded"]
