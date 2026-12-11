"""The served HTML pages may be framed by their own origin only (#1419).

/quizify/admin, /quizify/launcher and /quizify/player could be framed by any
site. The admin page holds the admin token in localStorage on the HA origin
and the launcher pairs on load, so a framing page could clickjack host
actions. Every page ``_serve_html`` serves now carries
``Content-Security-Policy: frame-ancestors 'self'`` and
``X-Frame-Options: SAMEORIGIN``. Home Assistant's sidebar panel embeds
/quizify/launcher in an iframe on the same origin, which 'self' allows.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

import custom_components.quizify.server.views as _views  # noqa: E402
from custom_components.quizify.server.context import (  # noqa: E402
    APP_CTX_KEY,
    AppContext,
)

_PAGES = {
    "admin": _views.admin_view,
    "launcher": _views.launcher_view,
    "player": _views.player_view,
    "dashboard": _views.dashboard_view,
    "analytics": _views.analytics_view,
}


@pytest.fixture(autouse=True)
def _stub_live_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_views, "_get_live_version", lambda fallback: fallback)


def _request() -> web.Request:
    runtime = MagicMock()

    async def _run_in_executor(func, *args):  # noqa: ANN001, ANN002, ANN202
        return func(*args)

    runtime.run_in_executor = AsyncMock(side_effect=_run_in_executor)
    ctx = AppContext(
        runtime=runtime,
        game=MagicMock(),
        analytics=MagicMock(),
        ws_handler=MagicMock(),
        question_stats=None,
        version="9.9.9-test",
        ha_language="en",
    )
    req = MagicMock(spec=web.Request)
    req.app = {APP_CTX_KEY: ctx}
    return req


@pytest.mark.asyncio
@pytest.mark.parametrize("page", sorted(_PAGES))
async def test_every_html_page_forbids_foreign_framing(page: str) -> None:
    resp = await _PAGES[page](_request())

    assert resp.status == 200
    assert resp.content_type == "text/html"
    assert resp.headers.get("Content-Security-Policy") == "frame-ancestors 'self'"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"


@pytest.mark.asyncio
async def test_the_pages_stay_uncached() -> None:
    """The frame headers ride beside the no-cache set, not instead of it."""
    resp = await _views.launcher_view(_request())

    assert resp.headers.get("Cache-Control") == "no-cache, no-store, must-revalidate"


@pytest.mark.asyncio
async def test_the_policy_allows_the_sidebar_panel() -> None:
    """HA's sidebar iframe loads /quizify/launcher from the HA origin itself, so
    the policy must allow 'self' and must not be 'none'."""
    resp = await _views.launcher_view(_request())
    policy = resp.headers["Content-Security-Policy"]

    assert "'self'" in policy
    assert "'none'" not in policy
