"""HTTP handlers for Quizify (plain aiohttp, no Home Assistant coupling).

The HA integration and the standalone dev server both register the same
handlers — only the static-asset registration differs (HA uses
``async_register_static_paths``; standalone uses aiohttp's ``add_static``).
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import html as _html
import json
import logging
import os
import re
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from ..const import SUPPORTED_LANGUAGES
from ..game.seasons import is_in_season, parse_season, pick_active_season
from .context import require_ctx
from .flag_store import REVIEW_ACTIONS, FlagStore
from .ha_auth import bearer_token, ha_refusal_reason, ha_user_for_token
from .origin import check_unauthenticated_post, reject_cross_origin
from .pack_news import PackNewsStore
from .pack_submission import (
    PackSubmissionStore,
    request_pack_view,
    submissions_list_view,
    submit_config_view,
    submit_pack_view,
)
from .preset_store import PresetStore, PresetValidationError
from .rate_limit import SlidingWindowLimiter
from .serializers import (
    snapshot_house_entities,
    snapshot_tts_entities,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from ..runtime import Runtime
    from .context import AppContext

    # aiohttp request handler shape, matching what `UrlDispatcher.add_route`
    # accepts. Used to type the ROUTES table precisely instead of `object`.
    _RouteHandler = Callable[[web.Request], Awaitable[web.StreamResponse]]


_LOGGER = logging.getLogger(__name__)

_NO_CACHE_HEADERS = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}

# The served HTML pages may be framed by their own origin only (#1419). The
# admin page holds the admin token and the launcher pairs on load, so a foreign
# page framing either could clickjack host actions. Home Assistant's sidebar
# panel embeds /quizify/launcher in an iframe on the same origin, which 'self'
# keeps working. HA's own middleware adds X-Frame-Options: SAMEORIGIN unless
# ``http: use_x_frame_options: false`` is set; sending both headers here keeps
# the pages covered on such an install too (and on the standalone dev server).
_HTML_HEADERS = {
    **_NO_CACHE_HEADERS,
    "Content-Security-Policy": "frame-ancestors 'self'",
    "X-Frame-Options": "SAMEORIGIN",
}

_WWW_DIR = Path(__file__).parent.parent / "www"
_MANIFEST_PATH = Path(__file__).parent.parent / "manifest.json"

# Single placeholder substituted at serve time. Used in HTML asset URLs
# (``?v={{VERSION}}``), the ``meta[name="quizify-version"]`` tag, and the
# service worker's ``CACHE_VERSION``. Bumping manifest.json propagates
# everywhere — no more drift between admin.html / player.html / sw.js.
_VERSION_TOKEN = "{{VERSION}}"

# Substituted in served HTML with Home Assistant's configured language
# (``ctx.ha_language``). Empty string on the standalone dev server, where
# there's no hass — admin.js then falls back to browser locale. Replacing
# it unconditionally means the raw token never leaks into the page.
_HA_LANG_TOKEN = "{{HA_LANG}}"

# Cache-buster token for the ``?v=`` asset query strings and the service
# worker's ``CACHE_VERSION``. Distinct from {{VERSION}} (which stays the clean
# semantic version for the meta tag) — this one is ``<version>-<fingerprint>``
# where the fingerprint is a short hash of the served asset files. Because it
# changes whenever ANY css/js/i18n file changes, cache-busting no longer
# depends on remembering to bump manifest.json. That manual dependency was the
# recurring failure (#147, and 1.2.0 being built twice under one version): a
# reused version left ?v= unchanged, so HA's immutable static cache_headers
# kept serving stale assets.
_ASSET_VER_TOKEN = "{{ASSET_VER}}"

# sw.js only. The service worker precaches the fallback bundle (en.json) plus
# the language this install actually renders in, instead of every bundle that
# ships (#791).
_DEFAULT_LANG_TOKEN = "{{DEFAULT_LANG}}"

# Subdirs under www/ that hold the ?v=-busted assets.
_ASSET_SUBDIRS = ("css", "js", "i18n")

# Recompute the fingerprint at most this often — a small dir walk, bounded so
# a burst of player.html loads at game start doesn't re-walk per request.
_ASSET_FP_TTL_NS = 5 * 1_000_000_000  # 5s
_ASSET_FP_CACHE: tuple[int, str] | None = None  # (monotonic_ns, fingerprint)

# mtime-keyed cache for the live manifest version. Without this the
# integration would re-parse manifest.json on every refresh; with it we
# only re-read when the file actually changed (which means a deploy
# happened). Tuple of (mtime_ns, version).
_MANIFEST_CACHE: tuple[int, str] | None = None

# Pure in-memory "live" manifest version served on the HTML request hot path.
# Refreshed OFF the event loop by ``refresh_live_version`` (a background
# ``async_track_time_interval`` on the HA path, see __init__.py). The request
# handler reads this with zero ``os.stat``/``read_text`` on the loop (#343),
# so HA's loop-watcher no longer flags the launcher serve. ``None`` until the
# first refresh runs — until then the request path falls back to
# ``ctx.version`` (the value read off the loop at setup). A direct-rsync deploy
# (manifest bumped on disk without an integration reload) is still picked up:
# the background refresh re-reads the file on its next mtime-changed tick, so
# the asset cache-buster updates without a full HA restart (the v1.1.43
# mechanism), just without blocking the loop.
_LIVE_VERSION: str | None = None


def _refresh_live_version() -> str | None:
    """Re-read manifest.json from disk and update the in-memory live version.

    BLOCKING (``os.stat`` + ``read_text``) — must run OFF the event loop (in an
    executor thread, or in the standalone dev server which has no HA loop, or
    in tests). Returns the resolved version, or ``None`` if the file is missing
    or unreadable (the caller then keeps the previous in-memory value / the
    setup-time fallback). The mtime cache means an unchanged file is a single
    ``stat`` with no re-parse.
    """
    global _MANIFEST_CACHE, _LIVE_VERSION
    try:
        mtime_ns = os.stat(_MANIFEST_PATH).st_mtime_ns
        if _MANIFEST_CACHE is not None and _MANIFEST_CACHE[0] == mtime_ns:
            _LIVE_VERSION = _MANIFEST_CACHE[1]
            return _LIVE_VERSION
        data = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
        version = str(data["version"])
        _MANIFEST_CACHE = (mtime_ns, version)
        _LIVE_VERSION = version
        return version
    except (OSError, ValueError, KeyError) as exc:
        _LOGGER.debug("Could not read live version from manifest: %s", exc)
        return None


async def refresh_live_version(runtime: Runtime) -> None:
    """Refresh the in-memory live manifest version off the event loop.

    Wired as a periodic ``async_track_time_interval`` callback on the HA path
    (see ``async_setup_entry``) and called once at setup. Runs the blocking
    re-read in an executor thread so the loop is never blocked (#343).
    """
    await runtime.run_in_executor(_refresh_live_version)


def _get_ctx(request: web.Request) -> AppContext:
    """The live AppContext, or a 503 while Quizify is not loaded (#1342)."""
    return require_ctx(request.app)


def _cached_store[T](ctx: AppContext, key: str, factory: Callable[[], T]) -> T:
    """One store per (context, key), created on first use.

    The stores serialise read-modify-write behind an ``asyncio.Lock``, so a
    fresh instance per request would lock nothing. Held on the AppContext, not
    the frozen aiohttp app, so they follow the entry's lifetime (#1342).
    """
    stores = getattr(ctx, "stores", None)
    if stores is None:  # stub contexts that predate the field
        stores = ctx.stores = {}
    if key not in stores:
        stores[key] = factory()
    return stores[key]


def _is_admin_authenticated(request: web.Request) -> bool:
    """Validate the admin session token on a host-only data request (#356).

    The sensitive read endpoints (flags, all-time, analytics data, tts-entities,
    question-stats, pack submissions) expose host-only data — player names +
    free-text flag reasons, per-person play history, HA entity ids. They are
    registered on ``hass.http.app.router`` with NO HA auth, so without a gate
    any client that can reach port 8123 (including the internet on a
    port-forwarded install) can read them. Gate them on the admin session token
    the admin page already holds, sent as the ``X-Quizify-Token`` header (the
    ``?token=`` query param is no longer read, #608). Same credential as the
    admin WebSocket; the player/dashboard flow, which needs no sign-in, is
    untouched.
    """
    token = request.headers.get("X-Quizify-Token")
    if not token:
        return False
    conn = getattr(getattr(_get_ctx(request), "ws_handler", None), "conn", None)
    if conn is None:  # pragma: no cover — ws_handler is always wired in prod
        return False
    return conn.validate_admin_token(token)


def _unauthorized() -> web.Response:
    """401 for a request that failed the admin-token gate (#356)."""
    return web.json_response({"error": "unauthorized"}, status=401)


async def admin_pair_view(request: web.Request) -> web.Response:
    """Pair this browser as the host through its Home Assistant sign-in.

    ``POST /api/quizify/admin/pair`` with ``Authorization: Bearer <HA access
    token>``. The launcher in the HA sidebar and the host card call it; both
    run inside the Home Assistant frontend and can read the signed-in user's
    access token. A token that resolves to an active, non-system HA user (see
    :func:`ha_auth.ha_user_for_token`) is answered with the admin session
    token, minted on first use. The browser stores it where the admin page
    reads it, so the host opening Quizify from the sidebar is paired without
    an extra step.

    401 without a valid HA token (the body carries a ``reason``, #1443), 503
    while the admin token store is unreadable (#873). The HA token travels in
    a header, never in the URL.
    """
    ctx = _get_ctx(request)
    if reject_cross_origin(request, ctx.runtime, "admin pairing"):
        return web.json_response({"error": "forbidden_origin"}, status=403)
    hass = getattr(ctx.runtime, "hass", None)
    ha_token = bearer_token(request)
    user = ha_user_for_token(hass, ha_token)
    if user is None:
        _LOGGER.warning(
            "Admin pairing refused: no valid Home Assistant sign-in (ip=%s)",
            request.remote,
        )
        # #1443: say why, so the not-host page can tell a non-administrator
        # from an expired sign-in. A reason is not a secret.
        return web.json_response(
            {
                "error": "unauthorized",
                "reason": ha_refusal_reason(hass, ha_token) or "invalid_token",
            },
            status=401,
        )
    conn = getattr(getattr(ctx, "ws_handler", None), "conn", None)
    if conn is None:  # pragma: no cover — ws_handler is always wired in prod
        return web.json_response({"error": "unavailable"}, status=503)
    token = await conn.async_pair_admin()
    if token is None:
        return web.json_response({"error": "token_store_unreadable"}, status=503)
    _LOGGER.info(
        "Admin paired through Home Assistant sign-in (user=%s, ip=%s)",
        getattr(user, "name", None),
        request.remote,
    )
    return web.json_response(
        {"admin_session_token": token},
        headers={"Cache-Control": "no-store"},
    )


def _get_live_version(fallback: str) -> str:
    """Return the live manifest version — pure in-memory, NO loop I/O (#343).

    The actual disk read happens in ``_refresh_live_version`` (off the loop:
    a background interval on the HA path, an executor refresh, or the
    standalone dev server). This reader just returns the last-refreshed
    in-memory value, falling back to ``fallback`` (typically ``ctx.version``,
    the value read off the loop at setup) until the first refresh has run or
    if the manifest was unreadable. Safe to call on the event loop on every
    HTML request — that's the whole point of moving the read out of here.
    """
    return _LIVE_VERSION if _LIVE_VERSION is not None else fallback


def _compute_asset_fingerprint(www_dir: Path = _WWW_DIR) -> str:
    """Short hash over the served assets' (relative path, mtime, size).

    Changes whenever any css/js/i18n file is added, removed, or edited — so the
    cache-buster moves on any real asset change, with no manifest bump needed.
    Cheap: a handful of ``stat`` calls. Falls back to an empty-tree hash if the
    dirs are missing (defensive — runs on the HTML serve path).
    """
    h = hashlib.md5(usedforsecurity=False)
    for sub in _ASSET_SUBDIRS:
        d = www_dir / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if not p.is_file():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            h.update(str(p.relative_to(www_dir)).encode())
            h.update(str(st.st_mtime_ns).encode())
            h.update(str(st.st_size).encode())
    return h.hexdigest()[:8]


def _cached_fingerprint() -> str | None:
    """Return the cached fingerprint if still within its TTL, else ``None``.

    Cheap, non-blocking — just a monotonic-clock check against the cached
    timestamp. Used to take the fast path without touching the filesystem.
    """
    if _ASSET_FP_CACHE is not None and (
        time.monotonic_ns() - _ASSET_FP_CACHE[0] < _ASSET_FP_TTL_NS
    ):
        return _ASSET_FP_CACHE[1]
    return None


def _refresh_fingerprint() -> str:
    """Recompute the asset fingerprint and refresh the cache.

    Performs the blocking ``rglob``/``stat`` walk over the asset dirs, so it
    must run off the event loop (see ``_get_asset_version_async``). The cache
    write is a single tuple assignment — safe even if two threads race; the
    loser just overwrites with an equivalent value.
    """
    global _ASSET_FP_CACHE
    fingerprint = _compute_asset_fingerprint()
    _ASSET_FP_CACHE = (time.monotonic_ns(), fingerprint)
    return fingerprint


def _get_asset_version(version: str) -> str:
    """Cache-buster value ``<version>-<asset_fingerprint>``.

    The version prefix keeps it readable (which release) and back-compatible
    with assertions that look for ``?v=<version>``; the fingerprint suffix is
    what makes it move on asset changes. Fingerprint recompute is throttled to
    ``_ASSET_FP_TTL_NS``.

    Synchronous variant — only safe to call off the event loop (tests, the
    standalone dev server). The HTML serve path uses
    ``_get_asset_version_async`` so the dir walk never blocks the loop (#213).
    """
    fingerprint = _cached_fingerprint()
    if fingerprint is None:
        fingerprint = _refresh_fingerprint()
    return f"{version}-{fingerprint}"


async def _get_asset_version_async(ctx: AppContext, version: str) -> str:
    """Async cache-buster value, never blocking the event loop (#213).

    Fast path (cache fresh): no filesystem access, returns inline. Slow path
    (TTL expired): the blocking ``rglob``/``stat`` walk runs in an executor
    thread via ``ctx.runtime.run_in_executor`` — the same offload pattern the
    HTML/sw read path already uses — so a burst of page loads at game start
    can't stall the loop.
    """
    fingerprint = _cached_fingerprint()
    if fingerprint is None:
        fingerprint = await ctx.runtime.run_in_executor(_refresh_fingerprint)
    return f"{version}-{fingerprint}"


def _apply_version(text: str, version: str) -> str:
    """Replace every {{VERSION}} token with the live integration version."""
    return text.replace(_VERSION_TOKEN, version)


# mtime-keyed raw-text cache for the served HTML pages + service worker (#452).
# ``_serve_html`` / ``sw_view`` used to do a full executor ``read_text`` on EVERY
# request (player.html is ~52 KB) even though the file only changes on a deploy.
# Cache the RAW file text keyed by path → (mtime_ns, text) and re-read only when
# the mtime changes — same pattern as ``_MANIFEST_CACHE``. The per-request
# {{VERSION}} / {{ASSET_VER}} / {{HA_LANG}} / chip substitutions still run on
# every request (their inputs change without the file mtime), so only the disk
# read is elided; a direct-rsync deploy bumps the mtime and is picked up.
_TEMPLATE_TEXT_CACHE: dict[str, tuple[int, str]] = {}


def _read_template_cached(path: Path) -> str:
    """Return the file's text, re-reading from disk only when its mtime changed.

    BLOCKING (``os.stat`` + ``read_text``) — must run OFF the event loop (in an
    executor thread or the standalone dev server). An unchanged file costs a
    single ``stat`` with no re-read. The cache-write is a plain dict assignment;
    a race between two threads just overwrites with an equivalent value (#452).
    """
    key = str(path)
    mtime_ns = os.stat(path).st_mtime_ns
    cached = _TEMPLATE_TEXT_CACHE.get(key)
    if cached is not None and cached[0] == mtime_ns:
        return cached[1]
    text = path.read_text(encoding="utf-8")
    _TEMPLATE_TEXT_CACHE[key] = (mtime_ns, text)
    return text


async def _serve_html(request: web.Request, filename: str) -> web.Response:
    """Read a file from www/, substitute {{VERSION}}, return as HTML."""
    html_path = _WWW_DIR / filename
    ctx = _get_ctx(request)
    version = _get_live_version(ctx.version)
    # The missing-file ``stat`` happens once, off-loop, inside
    # ``_read_template_cached`` (which raises ``OSError`` on a missing file) —
    # no redundant loop-thread ``path.exists()`` stat on the request path (#475).
    try:
        html_content = await ctx.runtime.run_in_executor(
            _read_template_cached, html_path
        )
    except OSError:
        _LOGGER.error("Page not found: %s", html_path)
        return web.Response(text=f"{filename} not found", status=500)
    html_content = _apply_version(html_content, version)
    asset_version = await _get_asset_version_async(ctx, version)
    html_content = html_content.replace(_ASSET_VER_TOKEN, asset_version)
    html_content = html_content.replace(_HA_LANG_TOKEN, ctx.ha_language or "")
    # Data-driven admin chips (#335): substitute the language + category chip
    # tokens with markup derived from the loaded packs. Only admin.html carries
    # these tokens; ``replace`` is a no-op on every other page, so the guard is
    # just to skip the (cheap) bank read for non-admin pages.
    if (
        _LANGUAGE_CHIPS_TOKEN in html_content
        or _CATEGORY_CHIPS_TOKEN in html_content
        or _BROKEN_PACKS_TOKEN in html_content
    ):
        html_content = _apply_admin_chip_tokens(ctx, html_content)
    # The player's UI-language picker (#492). Separate guard from the admin
    # chips above: player.html carries only this token, and resolving it needs
    # no question-bank read at all.
    if _UI_LANGUAGE_CHIPS_TOKEN in html_content:
        html_content = html_content.replace(
            _UI_LANGUAGE_CHIPS_TOKEN,
            _render_ui_language_chips(_resolve_default_lang(ctx.ha_language)),
        )
    return web.Response(
        text=html_content, content_type="text/html", headers=_HTML_HEADERS
    )


def _apply_admin_chip_tokens(ctx: AppContext, html_content: str) -> str:
    """Substitute the {{LANGUAGE_CHIPS}} / {{CATEGORY_CHIPS}} tokens in-place.

    Reads the already-loaded pack metadata (same in-memory source the
    featured-pack endpoint uses — no blocking re-load on the HTML hot path).
    If the bank is unavailable (standalone dev server before any game state),
    the language token degrades to a static DE/EN pair and the category token
    to just the Mixed tile so the page still renders something sane.
    """
    default_lang = _resolve_default_lang(ctx.ha_language)
    bank = ctx.game.question_bank if ctx.game else None
    pack_versions = bank.get_pack_versions() if bank is not None else {}
    html_content = html_content.replace(
        _LANGUAGE_CHIPS_TOKEN, _render_language_chips(pack_versions, default_lang)
    )
    html_content = html_content.replace(
        _CATEGORY_CHIPS_TOKEN, _render_category_chips(pack_versions, default_lang)
    )
    broken = bank.get_broken_packs() if bank is not None else []
    html_content = html_content.replace(
        _BROKEN_PACKS_TOKEN, _render_broken_packs(broken)
    )
    return html_content


def _render_broken_packs(broken: list[dict]) -> str:
    """The skipped host packs as JSON for the page (#1562).

    Lands inside a ``<script type="application/json">``, so a ``<`` in a file
    name must not be able to close that element: every ``<``, ``>`` and ``&``
    is written as a ``\\u`` escape, which ``JSON.parse`` reads back unchanged.
    """
    entries = [
        {
            "file": str(entry.get("file", "")),
            "folder": str(entry.get("folder", "")),
            "code": str(entry.get("code", "")),
            "params": dict(entry.get("params") or {}),
        }
        for entry in broken
    ]
    return (
        json.dumps(entries, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


async def sw_view(request: web.Request) -> web.Response:
    """Serve the service worker with {{VERSION}} substituted.

    Registered ahead of the static file handler so the templated copy
    wins over the raw file on disk. Served with no-cache headers so
    browsers always revalidate — a stale SW can't keep serving stale
    asset caches.

    Also substitutes {{DEFAULT_LANG}} so the precache carries the one i18n
    bundle this install renders in rather than all of them (#791).
    """
    sw_path = _WWW_DIR / "sw.js"
    ctx = _get_ctx(request)
    version = _get_live_version(ctx.version)
    # The missing-file ``stat`` happens once, off-loop, inside
    # ``_read_template_cached`` (raises ``OSError``) — no loop-thread
    # ``path.exists()`` stat on the request path (#475).
    try:
        body = await ctx.runtime.run_in_executor(_read_template_cached, sw_path)
    except OSError:
        return web.Response(text="sw.js not found", status=404)
    body = _apply_version(body, version)
    body = body.replace(_ASSET_VER_TOKEN, await _get_asset_version_async(ctx, version))
    body = body.replace(_DEFAULT_LANG_TOKEN, _resolve_default_lang(ctx.ha_language))
    # The SW is served from /quizify/static/sw.js but must control /quizify/*
    # (the actual pages). A worker can only claim a scope above its own path
    # if the response carries Service-Worker-Allowed for that wider scope —
    # without it the browser rejects the {scope: '/quizify/'} registration
    # and the worker controls nothing (#291).
    headers = {**_NO_CACHE_HEADERS, "Service-Worker-Allowed": "/quizify/"}
    return web.Response(
        text=body, content_type="application/javascript", headers=headers
    )


async def admin_view(request: web.Request) -> web.Response:
    """Serve the admin HTML page."""
    return await _serve_html(request, "admin.html")


async def launcher_view(request: web.Request) -> web.Response:
    """Serve the launcher HTML page."""
    return await _serve_html(request, "launcher.html")


async def player_view(request: web.Request) -> web.Response:
    """Serve the player HTML page."""
    return await _serve_html(request, "player.html")


async def dashboard_view(request: web.Request) -> web.Response:
    """Serve the dashboard HTML page."""
    response = await _serve_html(request, "dashboard.html")
    if request.query.get("cast") == "1":
        # Enforced frame-ancestors takes precedence over HA's default XFO.
        response.headers["Content-Security-Policy"] = (
            "frame-ancestors 'self' https://cast.home-assistant.io"
        )
    return response


async def cast_view(request: web.Request) -> web.Response:
    """List displays or start a cast using the signed-in HA admin's context."""
    ctx = _get_ctx(request)
    if reject_cross_origin(request, ctx.runtime, "cast"):
        return web.json_response({"error": "forbidden_origin"}, status=403)
    hass = getattr(ctx.runtime, "hass", None)
    user = ha_user_for_token(hass, bearer_token(request))
    if hass is None or user is None:
        return _unauthorized()
    tv = hass.data.get("quizify_cast")
    if not tv or not hass.services.has_service("cast", "show_lovelace_view"):
        return web.json_response({"status": "unavailable"}, status=503)
    if request.method == "GET":
        return web.json_response({"players": tv.players(user.id)})
    player = request.query.get("entity_id", "")
    action = request.query.get("action", "start")
    if action == "select":
        return web.json_response({"status": await tv.select_player(player, user.id)})
    if action == "zoom":
        try:
            percent = int(request.query.get("percent", ""))
        except ValueError:
            return web.json_response({"status": "unsupported"}, status=400)
        return web.json_response({"status": await tv.set_zoom(player, percent)})
    if action != "start":
        return web.json_response({"status": await tv.control(player, action, user.id)})
    return web.json_response({"status": await tv.launch(player, user.id)})


async def analytics_view(request: web.Request) -> web.Response:
    """Serve the analytics HTML page."""
    return await _serve_html(request, "analytics.html")


async def status_view(request: web.Request) -> web.Response:
    """Return integration status.

    ``version`` is the version of the code loaded in memory (``ctx.version``).
    Consumer: the host page's restart-pending check (#1341, admin.js) compares
    it with the quizify-version tag stamped into the page from disk. Keep it.

    ``cast`` is True while the TV dashboard is registered (Home Assistant Cast
    set up); the host page shows its TV button and picker only then.
    """
    ctx = _get_ctx(request)
    data = getattr(getattr(ctx.runtime, "hass", None), "data", None)
    cast = bool(data and data.get("quizify_cast"))
    return web.json_response({"version": ctx.version, "status": "ok", "cast": cast})


# Theme → emoji map. Mirrors admin.html data-icon attributes.
# Single source of truth; both featured-pack and any future chip-rendering
# helper read from here.
_THEME_ICONS = {
    "geography": "🌍",
    "nature": "🦋",
    "popculture": "🎬",
    "sport": "⚽",
    "music": "🎵",
    "science": "🔬",
    "history": "📜",
    "food": "🍔",
    "tech": "💡",
    "worldcup": "🏆",
    # Picture rounds and estimation (#537, #275) ship ``theme: trivia``.
    # Without an entry they fell back to the generic 🎲, which is also what an
    # unknown theme gets — so a shipped pack was indistinguishable from a
    # broken one.
    "trivia": "🖼️",
}

# Per-pack icon keys (#1435): packs that share one theme (``trivia``) name
# their own glyph in the pack JSON (``"icon": "christmas"``). The emoji is the
# server-rendered stand-in the client swaps for the SVG of the same key
# (www/js/icons.js); an unknown key falls back to the theme's icon.
_PACK_ICONS = {
    "christmas": "🎄",
    "fireworks": "🎆",
    "mask": "🎭",
    "trident": "🔱",
    "pumpkin": "🎃",
    "kid": "🧒",
    "palette": "🎨",
    "gamepad": "🎮",
    "picture": "🖼️",
    "estimate": "📏",
}


def _pack_icon(meta: dict) -> tuple[str, str]:
    """``(icon key, emoji)`` for a pack: its own icon, else its theme's."""
    key = meta.get("icon", "") or ""
    if isinstance(key, str) and key in _PACK_ICONS:
        return key, _PACK_ICONS[key]
    theme = meta.get("theme", "") or ""
    if not isinstance(theme, str):
        theme = ""
    return "", _THEME_ICONS.get(theme, "🎲")

# ---------------------------------------------------------------------------
# Data-driven admin chips (#335). The language selector and the category/pack
# grid in admin.html are no longer hand-maintained HTML — they are rendered
# server-side from the languages + packs actually loaded in the question bank,
# so adding a new-language pack (e.g. a Spanish pack) needs zero HTML edits.
# Two tokens in admin.html are substituted at serve time:
#   {{LANGUAGE_CHIPS}}  → flag-only language chips (Selector B)
#   {{CATEGORY_CHIPS}}  → the "Mixed" tile + one card per pack (Architecture A)
# The rendered DOM preserves the exact contract admin.js depends on
# (data-value / data-lang / data-theme / data-icon / data-count, .pack-card-*,
# .active) so the existing selection wiring keeps working unchanged.
# ---------------------------------------------------------------------------
_LANGUAGE_CHIPS_TOKEN = "{{LANGUAGE_CHIPS}}"
_CATEGORY_CHIPS_TOKEN = "{{CATEGORY_CHIPS}}"
# #1562: the host packs the bank skipped, as JSON inside a
# ``<script type="application/json">``; setup.js turns each into a tile.
_BROKEN_PACKS_TOKEN = "{{BROKEN_PACKS}}"
# The player's own UI-language picker (#492) uses its own token, because it
# answers a different question than {{LANGUAGE_CHIPS}} above. That one lists
# the languages the host has *packs* for; this one lists the languages the
# *interface* is translated into. On a German-only install those sets differ,
# and the difference is precisely the user this feature exists for: the
# Spanish-speaking guest at a German host's party. Deriving the player picker
# from pack languages would offer them nothing.
_UI_LANGUAGE_CHIPS_TOKEN = "{{UI_LANGUAGE_CHIPS}}"

# Language code → (flag emoji, native display name). Drives the flag-only
# language chips: the flag is the visible glyph, the name is exposed via
# aria-label/title for accessibility. de/en/es are the known set; any other
# language present in a pack falls back to a neutral 🌐 flag + the upper-cased
# code so an unexpected pack language still renders a usable (if generic) chip
# rather than crashing or vanishing.
_LANGUAGE_META = {
    "de": ("🇩🇪", "Deutsch"),
    "en": ("🇬🇧", "English"),
    "es": ("🇪🇸", "Español"),
    "fr": ("🇫🇷", "Français"),
    "nl": ("🇳🇱", "Nederlands"),
}
# Deterministic ordering for the language chips. Known languages first in this
# order; any unknown language code is appended afterwards, alphabetically.
_LANGUAGE_ORDER = list(SUPPORTED_LANGUAGES)
# A bundle file is named for its language: "de", or a region form like "pt-br".
_LANG_CODE_RE = re.compile(r"[a-z]{2}(?:-[a-z]{2})?")

# Per-language unit word for the pack-card question count ("149 Fragen" /
# "150 questions" / "150 preguntas"). The count itself is data-driven; only
# the trailing noun is language-specific. Unknown languages fall back to the
# English unit.
_COUNT_UNITS = {
    "de": "Fragen",
    "en": "questions",
    "es": "preguntas",
    "fr": "questions",
    "nl": "vragen",
}

# Singular unit word, used when the count is exactly 1 ("1 question", not
# "1 questions"). Same fallback rule as _COUNT_UNITS.
_COUNT_UNITS_SINGULAR = {
    "de": "Frage",
    "en": "question",
    "es": "pregunta",
    "fr": "question",
    "nl": "vraag",
}


def _count_unit(lang: str, count: int) -> str:
    """Return the unit word for a pack question count in ``lang``."""
    table = _COUNT_UNITS_SINGULAR if count == 1 else _COUNT_UNITS
    return table.get(lang, table["en"])


def _language_chip_meta(lang: str) -> tuple[str, str]:
    """Return (flag, display-name) for a language code, with a safe fallback."""
    return _LANGUAGE_META.get(lang, ("🌐", lang.upper()))


def _sorted_pack_languages(pack_versions: dict[str, dict]) -> list[str]:
    """Languages present across loaded packs, in stable display order."""
    present = {meta.get("language", "de") for meta in pack_versions.values()}
    known = [code for code in _LANGUAGE_ORDER if code in present]
    extra = sorted(present - set(_LANGUAGE_ORDER))
    return known + extra


def _render_language_chips(pack_versions: dict[str, dict], default_lang: str) -> str:
    """Render flag-only language chips from the languages present in packs.

    Selector B (#335): each chip shows just the flag glyph; the full language
    name lives on ``aria-label`` + ``title`` for screen readers and hover.
    ``default_lang`` gets the ``active`` class so the initial selection matches
    the page's resolved language. Returns the inner HTML for ``#language-chips``.
    """
    langs = _sorted_pack_languages(pack_versions)
    if not langs:
        # No packs loaded (shouldn't happen on the HA path, but be safe):
        # fall back to the historical DE/EN pair so the selector is never empty.
        langs = ["de", "en"]
    # If the resolved default isn't among the present languages, fall back to
    # the first present one so exactly one chip is active.
    active_lang = default_lang if default_lang in langs else langs[0]
    buttons = []
    for code in langs:
        flag, name = _language_chip_meta(code)
        cls = "chip active" if code == active_lang else "chip"
        name_esc = _html.escape(name, quote=True)
        buttons.append(
            f'<button type="button" class="{cls}" data-value="{_html.escape(code)}" '
            f'aria-label="{name_esc}" title="{name_esc}">{flag}</button>'
        )
    return "".join(buttons)


@lru_cache(maxsize=1)
def _available_ui_languages() -> tuple[str, ...]:
    """UI-chrome languages, from the i18n bundles actually shipped.

    Read from disk rather than hard-coded so dropping in a new
    ``www/i18n/<code>.json`` surfaces a chip with no Python edit — the same
    data-driven move #335 made for the admin chips. Cached because this sits
    on the HTML hot path and the bundle set cannot change without a restart.

    Ordered by ``_LANGUAGE_ORDER`` first, unknown codes alphabetically after,
    so the chip row is stable across requests.

    ``tests/test_player_language_picker_492.py`` pins this set against
    ``SUPPORTED_LANGUAGES`` in ``i18n.js``: a bundle the client would refuse to
    load must not get a chip, and a language the client supports must not be
    missing one.
    """
    i18n_dir = Path(__file__).resolve().parent.parent / "www" / "i18n"
    try:
        # Language bundles only: the folder also holds glossary.json, the
        # terminology file scripts/check_i18n.py reads (#1177), which must not
        # turn into a language chip.
        present = {
            p.stem for p in i18n_dir.glob("*.json") if _LANG_CODE_RE.fullmatch(p.stem)
        }
    except OSError:  # pragma: no cover - unreadable www/ is a broken install
        present = set()
    if not present:
        return ("en",)
    known = [code for code in _LANGUAGE_ORDER if code in present]
    extra = sorted(present - set(_LANGUAGE_ORDER))
    return tuple(known + extra)


def prime_ui_languages() -> tuple[str, ...]:
    """Warm :func:`_available_ui_languages` so the request path stays clean.

    BLOCKING (``os.scandir`` via ``glob``) — must run OFF the event loop, i.e.
    in an executor (``__init__.py`` does this at setup), in the standalone dev
    server which has no HA loop, or in tests. Same treatment #343 gave the
    manifest read; the language chips arrived later (#492) and were left on the
    loop, where HA's watcher flagged them on the first player render (#542).

    The lazy path stays intact: an un-primed process still resolves the set on
    first use, it just does the scan wherever it happens to be called.
    """
    return _available_ui_languages()


def _render_ui_language_chips(default_lang: str) -> str:
    """Render the player's UI-language chips (#492).

    Same flag-only Selector-B markup as the admin picker so the two read as one
    family, but sourced from the shipped i18n bundles (see
    ``_available_ui_languages``). No chip is marked ``active`` server-side:
    the player's stored choice lives in ``localStorage`` and only the client
    knows it, so marking one here would paint the wrong flag active for one
    frame on every load. ``player-core.js`` sets the active chip once i18n has
    resolved.
    """
    langs = _available_ui_languages()
    buttons = []
    for code in langs:
        flag, name = _language_chip_meta(code)
        name_esc = _html.escape(name, quote=True)
        buttons.append(
            f'<button type="button" class="chip" data-value="{_html.escape(code)}" '
            f'aria-label="{name_esc}" title="{name_esc}">{flag}</button>'
        )
    return "".join(buttons)


def _render_category_chips(pack_versions: dict[str, dict], default_lang: str) -> str:
    """Render the Mixed tile + one pack card per loaded pack (Architecture A).

    The Mixed tile carries no ``data-lang`` (always visible, "all packs") and is
    ``active`` by default. Each pack card mirrors the old hand-written contract:
    ``data-value`` (pack slug), ``data-lang``, ``data-theme``, ``data-icon``,
    ``data-count`` + the ``.pack-card-icon/name/count`` spans. Names come from
    each pack's own metadata so they are already native to the pack's language;
    the count unit is per-language. Returns the inner HTML for ``#category-chips``.

    Ordering: packs are grouped by language (display order), then by pack name
    within a language, so the grid is stable and readable regardless of bank
    insertion order.
    """
    # Mixed tile — i18n-driven label + count, no data-lang (always shown).
    mixed = (
        '<button type="button" class="chip active" data-value="mixed" data-icon="🎲">'
        '<span class="pack-card-icon">🎲</span>'
        '<span class="pack-card-name" data-i18n="admin.categoryMixed">Mixed</span>'
        '<span class="pack-card-count" data-i18n="admin.mixedAllPacks">All packs</span>'
        "</button>"
    )

    lang_rank = {
        code: i for i, code in enumerate(_sorted_pack_languages(pack_versions))
    }

    def _order_key(item: tuple[str, dict]) -> tuple[int, str]:
        slug, meta = item
        lang = meta.get("language", "de")
        name = str(meta.get("name", slug))
        return (lang_rank.get(lang, len(lang_rank)), name.lower())

    cards = []
    for slug, meta in sorted(pack_versions.items(), key=_order_key):
        lang = str(meta.get("language", "de"))
        name = str(meta.get("name", slug))
        theme = meta.get("theme", "") or ""
        if not isinstance(theme, str):
            theme = ""
        icon_key, icon = _pack_icon(meta)
        count = meta.get("question_count", 0)
        unit = _count_unit(lang, int(count))
        name_esc = _html.escape(name)
        attrs = (
            f'data-value="{_html.escape(slug, quote=True)}" '
            f'data-lang="{_html.escape(lang, quote=True)}" '
            f'data-theme="{_html.escape(theme, quote=True)}" '
            f'data-icon="{icon}" data-count="{int(count)}"'
        )
        if icon_key:
            attrs += f' data-icon-key="{icon_key}"'

        # #890: how many of the pack's questions have an answer grid. Lightning,
        # the Hot Seat and the final wager all skip estimate questions, so a
        # selection whose cards add up to zero here cannot feed any of them and
        # admin.js greys the three toggles out. Omitted rather than defaulted
        # when the bank did not report it — "no attribute" reads as *unknown*
        # on the client, and unknown must never grey a working toggle.
        mc_count = meta.get("mc_count")
        if isinstance(mc_count, int) and not isinstance(mc_count, bool):
            attrs += f' data-mc-count="{int(mc_count)}"'
        # #1565: the pack's optional credit, shown as "by <name>" on the tile.
        author = meta.get("author")
        if isinstance(author, str) and author.strip():
            attrs += f' data-author="{_html.escape(author.strip(), quote=True)}"'
        cards.append(
            f'<button type="button" class="chip" {attrs}>'
            f'<span class="pack-card-icon">{icon}</span>'
            f'<span class="pack-card-name">{name_esc}</span>'
            f'<span class="pack-card-count">{int(count)} {unit}</span>'
            "</button>"
        )
    return mixed + "".join(cards)


def _resolve_default_lang(ha_language: str | None) -> str:
    """Normalise HA's configured language to the in-game UI set (de/en/es/fr).

    Mirrors the client-side ``normalize()`` in admin.js so the server-rendered
    active chip matches the language the page will resolve to. Empty/unknown →
    English (the historical default on the standalone dev server).
    """
    code = (ha_language or "").lower()
    for lang in SUPPORTED_LANGUAGES:
        if code.startswith(lang):
            return lang
    return "en"


# Per Markus 2026-05-29 (msg 283): the Featured Spotlight rotates between
# two logics, alternating by day-of-year so the same logic doesn't lock
# in for weeks. Day 0/2/4… = Most-Played (this-week winners surface).
# Day 1/3/5… = Most-Difficult (lowest correct rate; challenges people).
# Fallback to the language's Geography pack when no analytics data has built
# up yet (#1427: es/fr have their own slugs, not the de/en ones).
_FEATURED_DEFAULTS = {
    "de": "geographie",
    "en": "geography",
    "es": "geografia-es",
    "fr": "geographie-fr",
    "nl": "geografie-nl",
}
_FEATURED_MIN_PLAYS = 1   # need at least 1 play to qualify for most-played
_FEATURED_MIN_SHOWN = 10  # aggregate shown_count for most-difficult

# Localised subtitle per spotlight logic. Unknown languages fall back to the
# English copy (#335). The "seasonal" entry is only the fallback: an in-season
# pack shows its own label (e.g. "🎄 Weihnachten") instead.
_FEATURED_SUB_TEXT = {
    "de": {
        "most-played": "Beliebt diese Woche",
        "most-difficult": "Härteste Herausforderung",
        "default": "Familienfreundlich",
        "seasonal": "Saisonal",
    },
    "en": {
        "most-played": "Popular this week",
        "most-difficult": "Hardest challenge",
        "default": "Family-friendly",
        "seasonal": "Seasonal",
    },
    "es": {
        "most-played": "Popular esta semana",
        "most-difficult": "El reto más difícil",
        "default": "Para toda la familia",
        "seasonal": "De temporada",
    },
    "fr": {
        "most-played": "Populaire cette semaine",
        "most-difficult": "Le défi le plus corsé",
        "default": "Pour toute la famille",
        "seasonal": "De saison",
    },
    "nl": {
        "most-played": "Populair deze week",
        "most-difficult": "Grootste uitdaging",
        "default": "Voor het hele gezin",
        "seasonal": "Seizoen",
    },
}


def _featured_most_played(ctx: Any, lang_packs: dict[str, dict]) -> str | None:
    """Slug of the pack with the most games in the last 30 days, or None."""
    if ctx.analytics is None:
        return None
    try:
        metrics = ctx.analytics.compute_metrics("30d")
        cat_plays = {
            c["category"]: c.get("games_played", 0)
            for c in metrics.get("category_stats", [])
        }
        candidates = [(cat, cat_plays.get(cat, 0)) for cat in lang_packs]
        candidates.sort(key=lambda x: x[1], reverse=True)
        if candidates and candidates[0][1] >= _FEATURED_MIN_PLAYS:
            return candidates[0][0]
    except (KeyError, AttributeError, TypeError):
        return None
    return None


def _featured_most_difficult(
    ctx: Any, bank: Any, lang_packs: dict[str, dict]
) -> str | None:
    """Slug of the pack with the lowest correct rate, or None without data."""
    if ctx.question_stats is None:
        return None
    try:
        bank_categories = bank.categories
        pack_rates: dict[str, float] = {}
        for cat in lang_packs:
            shown, correct = ctx.question_stats.aggregate_for_questions(
                q.id for q in bank_categories.get(cat, [])
            )
            if shown >= _FEATURED_MIN_SHOWN:
                pack_rates[cat] = correct / shown
        if pack_rates:
            return min(pack_rates, key=pack_rates.__getitem__)
    except (KeyError, AttributeError, TypeError):
        return None
    return None


def _featured_default_slug(lang: str, lang_packs: dict[str, dict]) -> str:
    """Language default (Geography) if installed, else the first pack.

    ``lang_packs`` must be non-empty.
    """
    default = _FEATURED_DEFAULTS.get(lang, _FEATURED_DEFAULTS["en"])
    return default if default in lang_packs else next(iter(lang_packs))


def _choose_featured_pack(
    ctx: Any,
    bank: Any,
    lang: str,
    lang_packs: dict[str, dict],
    seasons: dict[str, Any],
    today: _dt.date,
    rotation: str,
) -> tuple[str, str]:
    """Return ``(slug, logic_used)`` for the spotlight.

    An active season window (#276) wins over the day rotation; then the
    rotation's analytics leg; then the per-language default.
    """
    seasonal_slug = pick_active_season(seasons, today)
    if seasonal_slug is None:
        # #1415: no season is open, so a pack that has a season window (World
        # Cup in December, Halloween in March) is out of season and is never
        # the recommendation. Only when nothing else exists does it stay.
        always_on = {c: m for c, m in lang_packs.items() if seasons.get(c) is None}
        if always_on:
            lang_packs = always_on
    if seasonal_slug is not None:
        return seasonal_slug, "seasonal"
    if rotation == "most-played":
        picked = _featured_most_played(ctx, lang_packs)
    else:
        picked = _featured_most_difficult(ctx, bank, lang_packs)
    if picked is not None:
        return picked, rotation
    return _featured_default_slug(lang, lang_packs), "default"


def _build_featured_response(
    lang: str,
    chosen: str,
    meta: dict,
    logic_used: str,
    season: Any,
) -> dict[str, Any]:
    """Assemble the JSON payload for the chosen spotlight pack."""
    seasonal_active = logic_used == "seasonal"
    # The pinned pack's label (e.g. "🎄 Weihnachten") for the spotlight
    # subtitle and the picker badge; "" when not pinned by a season.
    season_label = season.label if (seasonal_active and season) else ""

    # Theme is captured into pack metadata at load time (#309), so community
    # packs resolve their real icon without re-reading the pack JSON.
    _icon_key, icon = _pack_icon(meta)

    sub = _FEATURED_SUB_TEXT.get(lang, _FEATURED_SUB_TEXT["en"])[logic_used]
    if seasonal_active and season_label:
        sub = season_label
    count = meta.get("question_count", 0)
    unit = _count_unit(lang, int(count))

    return {
        "value": chosen,
        "title": f"{icon} {meta.get('name', chosen)}",
        "meta": f"{count} {unit} · {sub}",
        "logic": logic_used,
        "is_seasonal": seasonal_active,
        "season_label": season_label,
    }


async def featured_pack_view(request: web.Request) -> web.Response:
    """Pick the Featured Spotlight pack for the admin setup screen.

    Query: ``?lang=de|en|es|fr``.

    Returns ``{value, title, meta, logic, is_seasonal, season_label}`` where
    logic is the rule that picked the pack — useful for tooltips and for the
    frontend to know whether to show a "Popular" or "Hardest" badge.

    Falls back to the language's Geography pack if analytics + question_stats
    are both empty (fresh install).
    """
    ctx = _get_ctx(request)
    # #335: no longer clamp to de/en. A language with no packs degrades to
    # ``{}`` via the ``lang_packs`` guard below.
    lang = (request.query.get("lang") or "de").lower()

    # Even day → most-played, odd day → most-difficult.
    # tm_yday is 1-based (Jan 1 = 1), so day 1 starts with most-difficult.
    day_of_year = _dt.datetime.now().timetuple().tm_yday
    rotation = "most-played" if day_of_year % 2 == 0 else "most-difficult"

    bank = ctx.game.question_bank if ctx.game else None
    if bank is None:
        return web.json_response({})

    lang_packs = {
        cat: meta for cat, meta in bank.get_pack_versions().items()
        if meta.get("language", "de") == lang
    }
    if not lang_packs:
        return web.json_response({})

    seasons = {
        cat: parse_season(meta.get("season")) for cat, meta in lang_packs.items()
    }
    chosen, logic_used = _choose_featured_pack(
        ctx, bank, lang, lang_packs, seasons, _dt.date.today(), rotation
    )
    return web.json_response(
        _build_featured_response(
            lang, chosen, lang_packs[chosen], logic_used, seasons.get(chosen)
        )
    )


async def tts_entities_view(request: web.Request) -> web.Response:
    """List the TTS engines + media players the admin can pick for narration.

    Backs the two dropdowns in the admin TTS panel (#281): instead of forcing
    the host to type ``tts.*`` / ``media_player.*`` entity ids in the
    integration options, the panel offers the live entities directly. The
    chosen pair rides the start_game payload (per-game, localStorage-backed);
    the config-entry options stay as the fallback default.

    Returns ``{"tts": [...], "media_players": [...]}`` where each item is
    ``{entity_id, friendly_name}``, sorted by friendly_name. On the standalone
    dev server (no hass) both lists are empty — the dropdowns then show the
    graceful "configure in HA" fallback.
    """
    if not _is_admin_authenticated(request):
        return _unauthorized()
    ctx = _get_ctx(request)
    # Only the HA runtime exposes ``hass``; the standalone dev server does not.
    hass = getattr(ctx.runtime, "hass", None)
    return web.json_response(snapshot_tts_entities(hass))


async def house_entities_view(request: web.Request) -> web.Response:
    """List the lights + media players + scenes for the "House Plays Along" panel.

    Backs the entity pickers in the admin house panel (#494 Phase 4), the same
    way ``tts_entities_view`` backs the narration dropdowns: the host picks live
    entities instead of typing ids into the integration options, and the picks
    ride the ``configure_house`` / ``start_game`` payload (per-game,
    localStorage-backed). The config-entry options stay as the fallback default.

    Parity endpoint only — the panel's primary source is the same list riding
    the already-authenticated admin-connect WebSocket frame (#502), which cannot
    race the admin token the way this token-gated fetch can.

    Returns ``{"lights": [...], "media_players": [...], "scenes": [...]}`` where
    each item is ``{entity_id, friendly_name}``, sorted by friendly_name. On the
    standalone dev server (no hass) all three lists are empty.
    """
    if not _is_admin_authenticated(request):
        return _unauthorized()
    ctx = _get_ctx(request)
    # Only the HA runtime exposes ``hass``; the standalone dev server does not.
    hass = getattr(ctx.runtime, "hass", None)
    return web.json_response(snapshot_house_entities(hass))


async def analytics_data_view(request: web.Request) -> web.Response:
    """Return analytics data as JSON."""
    if not _is_admin_authenticated(request):
        return _unauthorized()
    ctx = _get_ctx(request)
    if not ctx.analytics:
        return web.json_response({"total_games": 0})

    period = request.query.get("period", "30d")
    return web.json_response(ctx.analytics.compute_metrics(period))


_PRESET_STORE_KEY = "preset"
_PACK_NEWS_STORE_KEY = "pack_news"


def _pack_news_store(request: web.Request) -> PackNewsStore:
    """Return the pack-news store of the live context, creating it once."""
    ctx = _get_ctx(request)
    return _cached_store(ctx, _PACK_NEWS_STORE_KEY, lambda: PackNewsStore(ctx.runtime))


def get_preset_store(app: web.Application) -> PresetStore:
    """Return the preset store of the live context, creating it once.

    Takes the application rather than a request so the ``quizify.start_game``
    service can reach the SAME instance (#744) — a preset started by voice and a
    preset saved in the admin UI have to be the same list, and a second store
    with its own lock would not serialise against the first. Raises a 503
    ``HTTPServiceUnavailable`` when Quizify is not loaded.
    """
    ctx = require_ctx(app)
    return _cached_store(ctx, _PRESET_STORE_KEY, lambda: PresetStore(ctx.runtime))


def _preset_store(request: web.Request) -> PresetStore:
    """The request-scoped form of :func:`get_preset_store`."""
    return get_preset_store(request.app)


async def presets_view(request: web.Request) -> web.Response:
    """List saved game presets (#433)."""
    if not _is_admin_authenticated(request):
        return _unauthorized()
    return web.json_response({"presets": await _preset_store(request).list()})


async def preset_save_view(request: web.Request) -> web.Response:
    """Create or update a saved preset (#433)."""
    if not _is_admin_authenticated(request):
        return _unauthorized()
    try:
        payload = await request.json()
    except (json.JSONDecodeError, ValueError):
        return web.json_response(
            {"error": "invalid JSON", "code": "invalid_json"}, status=400
        )

    try:
        record = await _preset_store(request).save(payload)
    except PresetValidationError as err:
        # #1332: ``error`` stays for API callers and logs; the admin UI maps
        # ``code`` to a localized sentence instead of showing the English text.
        return web.json_response(
            {"error": str(err), "code": err.code}, status=400
        )
    return web.json_response({"preset": record})


async def preset_delete_view(request: web.Request) -> web.Response:
    """Delete a saved preset by id (#433)."""
    if not _is_admin_authenticated(request):
        return _unauthorized()
    preset_id = request.query.get("id", "")
    if not preset_id:
        return web.json_response(
            {"error": "id is required", "code": "id_required"}, status=400
        )
    if not await _preset_store(request).delete(preset_id):
        return web.json_response(
            {"error": "unknown preset id", "code": "unknown_id"}, status=404
        )
    return web.json_response({"deleted": preset_id})


async def all_time_leaderboard_view(request: web.Request) -> web.Response:
    """Return the all-time leaderboard (across every recorded game).

    Optional ``?limit=N`` (default 25, max 100). The list is sorted by
    total score with wins as tiebreaker. Each entry includes:
    games_played, total_score, wins, best_streak, streak_milestones_hit,
    last_played (unix seconds).
    """
    if not _is_admin_authenticated(request):
        return _unauthorized()
    ctx = _get_ctx(request)
    if not ctx.analytics:
        return web.json_response({"players": []})

    try:
        limit = int(request.query.get("limit", "25"))
    except (TypeError, ValueError):
        limit = 25
    limit = max(1, min(limit, 100))

    return web.json_response({
        "players": ctx.analytics.get_all_time_leaderboard(limit=limit),
    })


async def pack_versions_view(request: web.Request) -> web.Response:
    """Return installed pack version metadata.

    Seasonal packs (#276) are annotated per request with ``is_seasonal``
    (whether the recurring window is active *today*) and ``season_label`` (the
    label to badge, e.g. "🎄 Weihnachten") so the admin picker can render the
    badge without re-implementing the date math client-side.
    """
    ctx = _get_ctx(request)
    bank = ctx.game.question_bank
    # Packs are cached in memory after the first load; only pay the executor
    # hop + disk read when they haven't been loaded yet (mirrors
    # ``pack_news_view``). The bank is preloaded on setup, so this GET
    # is normally a pure in-memory read.
    if not bank.is_loaded:
        await ctx.runtime.run_in_executor(bank.load_all_categories)
    installed = bank.get_pack_versions()

    today = _dt.date.today()
    # ``get_pack_versions`` returns a shallow copy: the inner meta dicts are the
    # bank's own objects. Copy each before annotating so the per-request season
    # flags never leak into the cached pack metadata.
    annotated = {}
    for slug, meta in installed.items():
        meta = dict(meta)
        season = parse_season(meta.get("season"))
        in_season = season is not None and is_in_season(season, today)
        meta["is_seasonal"] = in_season
        meta["season_label"] = season.label if (in_season and season) else ""
        annotated[slug] = meta

    return web.json_response(annotated)


async def pack_news_view(request: web.Request) -> web.Response:
    """Report packs that arrived with an update the host has already installed.

    Packs live inside the integration, so a new pack is already on disk by the
    time this is asked — there is nothing to fetch and nothing for the host to
    copy. The endpoint therefore only compares what is installed now against
    what this host has been shown before (``PackNewsStore``), and never talks
    to GitHub.

    Community packs are filtered out: the host put those there themselves, and
    telling someone about a file they just added is noise, not news.

    Unauthenticated, like the pack list beside it — the answer is a list of
    pack names, which the setup screen shows to anyone who can open it anyway.
    """
    ctx = _get_ctx(request)
    bank = ctx.game.question_bank
    # Packs are cached in memory after the first load; only pay the executor
    # hop + disk read when they haven't been loaded yet.
    if not bank.is_loaded:
        await ctx.runtime.run_in_executor(bank.load_all_categories)
    installed = bank.get_pack_versions()

    shipped = {
        slug for slug, meta in installed.items() if not meta.get("community")
    }
    pending = await _pack_news_store(request).sync(shipped)

    new_packs = [
        {
            "slug": slug,
            "name": installed[slug].get("name", slug),
            "question_count": installed[slug].get("question_count", 0),
            "language": installed[slug].get("language", ""),
        }
        for slug in pending
        if slug in installed
    ]

    body: dict[str, object] = {"new_packs": new_packs}
    # #1185 P8: the host's own submitted packs — "accepted, thanks" and "it
    # is in now". Only for the host (admin token): submission names are not
    # the join link's business, and this endpoint is otherwise open.
    if _is_admin_authenticated(request):
        try:
            body["your_packs"] = await PackSubmissionStore(ctx).your_pack_news(
                new_packs
            )
        except Exception:  # noqa: BLE001 - the banner must not depend on it
            _LOGGER.debug("Pack news: submissions unreadable", exc_info=True)
    return web.json_response(body)


async def pack_news_dismiss_view(request: web.Request) -> web.Response:
    """Forget the pending arrivals — the host closed the banner.

    Gated on the admin token: dismissing is a write, and a guest with the
    join link should not be able to clear a banner the host has not read.
    """
    if not _is_admin_authenticated(request):
        return _unauthorized()
    await _pack_news_store(request).dismiss()
    # #1185 P8: the "your pack" lines the banner showed are said now.
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 - an empty POST is the old client
        payload = None
    seen = payload.get("your_packs") if isinstance(payload, dict) else None
    if isinstance(seen, list):
        await PackSubmissionStore(_get_ctx(request)).mark_news_seen(seen)
    return web.json_response({"ok": True})


# ---------------------------------------------------------------------------
# Question flagging
# ---------------------------------------------------------------------------
#
# The log itself lives in :mod:`server.flag_store` (#790) — file layout, the
# size cap, the field bounds and the IP stripping are all its business. What
# stays here is the HTTP shape: the rate limit, the request parsing and the
# admin gate on the read.

_FLAG_STORE_KEY = "flag"


def _flag_store(request: web.Request) -> FlagStore:
    """Return the flag log of the live context, creating it once.

    Shared by the two flag views like the preset and pack-news stores. The
    bounds on the stored fields (#357) and the size cap live in
    :mod:`server.flag_store`, not here.
    """
    ctx = _get_ctx(request)
    return _cached_store(ctx, _FLAG_STORE_KEY, lambda: FlagStore(ctx.runtime))


# Per-IP rate limit on the unauthenticated flag POST (#357). Mirrors the
# pack-submit guard: generous for a real "flag a few questions" burst, tight
# enough that the endpoint can't be hammered into unbounded executor disk
# writes. Empty buckets are evicted by the limiter so the dict stays bounded.
_FLAG_RATE_LIMIT_REQUESTS = 5
_FLAG_RATE_LIMIT_WINDOW = 60  # seconds
_flag_rate_limiter = SlidingWindowLimiter(
    _FLAG_RATE_LIMIT_REQUESTS, _FLAG_RATE_LIMIT_WINDOW
)


async def flag_question_view(request: web.Request) -> web.Response:
    """Record a player's flag on a question.

    POST body: {"question_id": "geo_037", "reason": "...", "player_name": "..."}
    All fields optional except question_id. reason is truncated; player_name
    is best-effort (clients without an auth model can lie, but that's fine
    for a "raise the maintainer's attention" signal).
    """
    ctx = _get_ctx(request)

    # CSRF gate (#785). The route carries no HA auth and appends to
    # ``flagged.jsonl``, so a cross-site page must not be able to reach it:
    # refuse a foreign Origin, and require an explicit ``application/json``
    # body so a browser cannot post here as a CORS simple request.
    refusal = check_unauthenticated_post(request, ctx.runtime)
    if refusal is not None:
        return refusal

    # Per-IP rate limit (#357). Reject early — before the JSON parse and the
    # executor disk write — so a flood can't pin the loop or grow the file.
    if not _flag_rate_limiter.check(request.remote or ""):
        return web.json_response({"error": "rate_limited"}, status=429)

    try:
        body = await request.json()
    except (ValueError, TypeError):
        return web.json_response({"error": "invalid_json"}, status=400)

    question_id = (body or {}).get("question_id")
    if not isinstance(question_id, str) or not question_id:
        return web.json_response({"error": "missing_question_id"}, status=400)

    entry = await _flag_store(request).add(
        question_id,
        reason=str((body or {}).get("reason", "")),
        player_name=str((body or {}).get("player_name", "")),
        remote=request.remote or "",
    )
    _LOGGER.info(
        "Question flagged: %s (reason=%r)", entry["question_id"], entry["reason"][:40]
    )
    return web.json_response({"ok": True})


async def flag_list_view(request: web.Request) -> web.Response:
    """Return all flagged questions as JSON.

    Used by the analytics dashboard. Host-only — gated on the admin session
    token (#356) because the entries carry player names + free-text flag
    reasons. The stored client IP is additionally stripped from the response
    (#305).
    """
    if not _is_admin_authenticated(request):
        return _unauthorized()
    store = _flag_store(request)
    # The store strips the stored client IP (#305) — the /api/quizify/* routes
    # are registered with NO HA auth, so a response is a publication.
    #
    # #1559: ``flags`` stays the raw log for API callers; the stats page reads
    # ``questions`` (one entry per open report, with the question itself) and
    # ``removed`` (what the host took out of play).
    overview = await store.overview()
    bank = await _loaded_bank(request)
    for entry in overview["open"]:
        entry["question"] = _flagged_question_payload(bank, entry["question_id"])
    for entry in overview["removed"]:
        entry["question"] = _flagged_question_payload(bank, entry["question_id"])
    return web.json_response(
        {
            "flags": await store.list(),
            "questions": overview["open"],
            "removed": overview["removed"],
        }
    )


async def _loaded_bank(request: web.Request) -> Any:
    """The live question bank, loaded, or ``None`` without a game (#1559)."""
    ctx = _get_ctx(request)
    bank = getattr(getattr(ctx, "game", None), "question_bank", None)
    if bank is None:
        return None
    if not bank.is_loaded:
        await ctx.runtime.run_in_executor(bank.load_all_categories)
    return bank


def _flagged_question_payload(bank: Any, question_id: str) -> dict[str, Any] | None:
    """What the stats page shows of a reported question (#1559).

    ``None`` when no installed pack has the id any more — the page then says
    so and offers to delete the report.
    """
    question = bank.find_question(question_id) if bank is not None else None
    if question is None:
        return None
    payload: dict[str, Any] = {
        "text": question.question,
        "pack": question.category,
        "difficulty": question.difficulty,
        "answers": [
            {"text": a.text, "correct": bool(a.correct)} for a in question.answers
        ],
    }
    if question.is_estimate:
        payload["estimate_answer"] = question.estimate_answer
        payload["estimate_unit"] = question.estimate_unit
    return payload


async def flag_review_view(request: web.Request) -> web.Response:
    """Apply the host's verdict on a reported question (#1559).

    POST body: ``{"question_id": "...", "action": "ok" | "undo_ok" |
    "remove" | "restore"}``. ``remove`` takes the question out of every
    future pool at once — the bank is told here, not at the next restart.
    Host-only, like the list it acts on.
    """
    if not _is_admin_authenticated(request):
        return _unauthorized()
    try:
        body = await request.json()
    except (ValueError, TypeError):
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "invalid_json"}, status=400)
    question_id = body.get("question_id")
    action = body.get("action")
    if not isinstance(question_id, str) or not question_id:
        return web.json_response({"error": "missing_question_id"}, status=400)
    if action not in REVIEW_ACTIONS:
        return web.json_response({"error": "unknown_action"}, status=400)
    removed = await _flag_store(request).review(question_id, action)
    bank = getattr(getattr(_get_ctx(request), "game", None), "question_bank", None)
    if bank is not None:
        bank.set_removed_ids(removed)
    _LOGGER.info("Flagged question %s: %s", question_id[:64], action)
    return web.json_response({"ok": True})


# ---------------------------------------------------------------------------
# Route registration
# ---------------------------------------------------------------------------

# Each entry is (method, path, handler). Kept as data so the HA adapter and
# the standalone server can register the same set without duplication.
async def _gated_submissions_list_view(request: web.Request) -> web.StreamResponse:
    """Admin-token gate (#356) in front of the imported submissions list.

    The submissions list is a host-review surface (community pack proposals);
    keep it behind the same admin session token as the other data endpoints
    without editing the pack_submission module.
    """
    if not _is_admin_authenticated(request):
        return _unauthorized()
    return await submissions_list_view(request)


# #1148: filing a GitHub issue through the host's worker is a host action, and
# since #1127 every install has a worker. The token check sits in front of the
# views' own origin gate and limiter on purpose: a refused guest must not spend
# the shared per-IP submit budget.
async def _gated_submit_pack_view(request: web.Request) -> web.StreamResponse:
    """Admin-token gate in front of the imported pack submission view."""
    if not _is_admin_authenticated(request):
        return _unauthorized()
    return await submit_pack_view(request)


async def _gated_request_pack_view(request: web.Request) -> web.StreamResponse:
    """Admin-token gate in front of the imported pack request view."""
    if not _is_admin_authenticated(request):
        return _unauthorized()
    return await request_pack_view(request)


ROUTES: list[tuple[str, str, _RouteHandler]] = [
    ("GET", "/quizify/admin", admin_view),
    ("GET", "/quizify/launcher", launcher_view),
    ("GET", "/quizify/player", player_view),
    ("GET", "/quizify/dashboard", dashboard_view),
    ("GET", "/api/quizify/cast", cast_view),
    ("POST", "/api/quizify/cast", cast_view),
    ("GET", "/quizify/analytics", analytics_view),
    # Service worker is a Python view (NOT a static file) so the
    # {{VERSION}} placeholder in sw.js gets substituted. Registered
    # before add_static so the templated copy wins over the raw file.
    ("GET", "/quizify/static/sw.js", sw_view),
    ("GET", "/api/quizify/status", status_view),
    # The first admin token is issued here, against a Home Assistant sign-in.
    ("POST", "/api/quizify/admin/pair", admin_pair_view),
    ("GET", "/api/quizify/featured-pack", featured_pack_view),
    ("GET", "/api/quizify/tts-entities", tts_entities_view),
    ("GET", "/api/quizify/house-entities", house_entities_view),
    ("GET", "/api/quizify/analytics/data", analytics_data_view),
    ("GET", "/api/quizify/all-time", all_time_leaderboard_view),
    # Saved game presets (#433) — all three gated on the admin token: they do
    # not expose secrets, but they change what the next game will be, and
    # these routes carry no HA auth.
    ("GET", "/api/quizify/presets", presets_view),
    ("POST", "/api/quizify/presets", preset_save_view),
    ("DELETE", "/api/quizify/presets", preset_delete_view),
    ("GET", "/api/quizify/packs", pack_versions_view),
    # #649: what arrived with the last update, not what could be updated.
    ("GET", "/api/quizify/packs/news", pack_news_view),
    ("POST", "/api/quizify/packs/news/dismiss", pack_news_dismiss_view),
    ("POST", "/api/quizify/flag-question", flag_question_view),
    ("GET", "/api/quizify/flags", flag_list_view),
    # #1559: the host's verdict on a report — fine, or out of play.
    ("POST", "/api/quizify/flags/review", flag_review_view),
    # Community pack submission (#180). Inert until community_submit_url is set:
    # the config endpoint reports enabled:false and POSTs are refused.
    ("GET", "/api/quizify/pack-submit/config", submit_config_view),
    ("GET", "/api/quizify/pack-submit/submissions", _gated_submissions_list_view),
    ("POST", "/api/quizify/pack-submit", _gated_submit_pack_view),
    # Pack requests (#579) — the same feature switch and the same worker as the
    # submission above, only the other direction: a wish instead of content.
    ("POST", "/api/quizify/pack-submit/request", _gated_request_pack_view),
]


def register_routes(router: web.UrlDispatcher) -> None:
    """Register Quizify HTTP routes on the given aiohttp router.

    Used by both the HA adapter (``hass.http.app.router``) and the
    standalone server (``aiohttp.web.Application().router``).
    """
    for method, path, handler in ROUTES:
        router.add_route(method, path, handler)
