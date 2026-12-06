"""#1341: restart-pending notice on the host page.

After a HACS update without a Home Assistant restart the pages (from disk)
run against the old game server in memory. admin.js compares the
quizify-version tag stamped into the page with /api/quizify/status and shows
a notice above setup. These tests read the built files and the endpoint.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from tests.admin_sources import ADMIN_SOURCES

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

import custom_components.quizify.server.views as _views  # noqa: E402
from custom_components.quizify.server.views import admin_view, status_view  # noqa: E402
from tests.test_version_cachebuster import _fake_request  # noqa: E402

_WWW = _REPO_ROOT / "custom_components" / "quizify" / "www"
_ADMIN_JS = ADMIN_SOURCES.read_text(encoding="utf-8")
_ADMIN_HTML = (_WWW / "admin.html").read_text(encoding="utf-8")
_KEYS = (
    "updatePendingTitle",
    "updatePendingBody",
    "updatePendingHowTo",
    "updatePendingSteps",
    "updatePendingOpenSettings",
)


def _fn(name: str) -> str:
    m = re.search(r"function " + name + r"\(.*?\n    }\n", _ADMIN_JS, re.S)
    assert m, name
    return m.group(0)


def test_notice_markup_reuses_lobby_notice_and_links_to_system_settings():
    m = re.search(r'<div id="setup-update-pending"[^>]*>', _ADMIN_HTML)
    assert m
    assert "lobby-e-notice" in m.group(0)
    assert "hidden" in m.group(0)  # off by default
    assert 'href="/config/system"' in _ADMIN_HTML
    assert 'id="setup-update-howto-btn"' in _ADMIN_HTML
    # Above the hero, inside the setup screen.
    assert _ADMIN_HTML.index("setup-update-pending") < _ADMIN_HTML.index(
        'id="setup-hero"'
    )


def test_notice_is_host_page_only():
    for page in ("player.html", "dashboard.html", "launcher.html"):
        assert "update-pending" not in (_WWW / page).read_text(encoding="utf-8")
    for js in ("player-core.js", "dashboard.js"):
        assert "status" not in "".join(
            re.findall(r"/api/quizify/status", (_WWW / "js" / js).read_text("utf-8"))
        )


def test_check_compares_page_tag_with_status_and_fails_quiet():
    src = _fn("checkRestartPending")
    assert "/api/quizify/status" in src
    assert "loaded !== page" in src
    assert ".catch(" in src  # failed fetch: no notice
    assert "r.ok" in src
    # Unknown (empty) on either side never counts as a mismatch.
    assert "!!loaded &&" in src
    assert "if (!page) return" in src
    # Both sides are normalised the same way.
    assert "_normVersion(data && data.version)" in src
    assert "_normVersion(m && m.getAttribute('content'))" in _fn("_pageVersion")
    assert "{{" in _fn("_pageVersion")  # unresolved template token ignored


def test_notice_waits_for_quiet_screen_and_rechecks_on_reconnect():
    assert "quizifyIsIdleForReload()" in _fn("_renderRestartPending")
    assert "setInterval(_renderRestartPending" in _fn("initRestartPending")
    on_open = _ADMIN_JS[_ADMIN_JS.index("onOpen: function") :][:900]
    assert "checkRestartPending()" in on_open
    assert "initRestartPending();" in _ADMIN_JS


def test_start_is_not_blocked():
    assert "start-game-btn" not in _fn("_renderRestartPending")
    assert "disabled" not in _fn("_renderRestartPending")


@pytest.mark.parametrize("lang", ["en", "de", "es", "fr"])
def test_i18n_keys_in_every_locale(lang):
    setup = json.loads((_WWW / "i18n" / f"{lang}.json").read_text("utf-8"))["setup"]
    for key in _KEYS:
        assert setup.get(key), (lang, key)
    if lang != "en":
        en = json.loads((_WWW / "i18n" / "en.json").read_text("utf-8"))["setup"]
        assert setup["updatePendingTitle"] != en["updatePendingTitle"]


@pytest.mark.asyncio
async def test_page_tag_and_status_version_match_when_not_stale(monkeypatch):
    monkeypatch.setattr(_views, "_get_live_version", lambda fallback: fallback)
    req = _fake_request("9.9.9-test", ha_language="en")
    page = await admin_view(req)
    tag = re.search(r'name="quizify-version" content="([^"]*)"', page.text).group(1)
    status = json.loads((await status_view(req)).body)
    assert tag == status["version"]  # no false positive in the normal case


@pytest.mark.asyncio
async def test_stale_memory_reports_old_version_while_page_shows_disk(monkeypatch):
    monkeypatch.setattr(_views, "_get_live_version", lambda fallback: "2.0.0")
    req = _fake_request("1.9.0", ha_language="en")
    page = await admin_view(req)
    tag = re.search(r'name="quizify-version" content="([^"]*)"', page.text).group(1)
    status = json.loads((await status_view(req)).body)
    assert (tag, status["version"]) == ("2.0.0", "1.9.0")


def test_status_route_documents_its_consumer():
    src = (_REPO_ROOT / "custom_components/quizify/server/views.py").read_text("utf-8")
    assert "#1341" in src[src.index("async def status_view") :][:500]
