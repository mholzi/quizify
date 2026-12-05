"""Application context passed to HTTP/WebSocket handlers.

Replaces the former per-domain dict lookup on `hass.data` so the same handlers can run
inside Home Assistant *and* under a plain aiohttp server.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

if TYPE_CHECKING:
    from ..analytics import QuizifyAnalytics
    from ..game.state import QuizifyGameState
    from ..house import HouseConsumers
    from ..question_stats import QuestionStatsService
    from ..runtime import Runtime
    from .websocket import QuizifyWebSocketHandler


_LOGGER = logging.getLogger(__name__)



class CtxHolder:
    """The one mutable cell the aiohttp app carries for Quizify (#1342).

    Home Assistant freezes its ``web.Application`` once the HTTP runner starts,
    and aiohttp warns on (and in 4.x rejects) every later write to it. So the
    app gets this holder exactly once, together with the routes, and a setup or
    unload only swaps ``holder.ctx``: ``None`` while the entry is not loaded, so
    the views answer 503 instead of serving a dead context.
    """

    __slots__ = ("ctx",)

    def __init__(self, ctx: AppContext | None = None) -> None:
        self.ctx = ctx


# aiohttp app key under which the :class:`CtxHolder` (HA) or, on the standalone
# dev server, the bare AppContext is stashed on `web.Application`.
APP_CTX_KEY: web.AppKey[Any] = web.AppKey("quizify_app_ctx", object)


def resolve_ctx(app: Mapping[Any, Any]) -> AppContext | None:
    """The live AppContext on ``app``, or ``None`` when Quizify is not loaded.

    Unwraps the HA :class:`CtxHolder`; a bare AppContext (standalone dev server,
    test stubs) is returned as is.
    """
    value = app.get(APP_CTX_KEY)
    if isinstance(value, CtxHolder):
        return value.ctx
    return value


def require_ctx(app: Mapping[Any, Any]) -> AppContext:
    """Like :func:`resolve_ctx` but raise a 503 when nothing is loaded."""
    ctx = resolve_ctx(app)
    if ctx is None:
        raise web.HTTPServiceUnavailable(text="Quizify is not set up")
    return ctx

# Fallback if manifest.json can't be parsed (truly bad install). We never
# silently serve a fake matching version — "unknown" makes the drift loud.
_VERSION_FALLBACK = "unknown"

_MANIFEST_PATH = Path(__file__).parent.parent / "manifest.json"


def read_manifest_version() -> str:
    """Read the integration version string out of manifest.json.

    Single source of truth for every cache-buster the frontend uses
    (``?v=`` query strings, the service-worker ``CACHE_VERSION``, the
    ``/api/quizify/status`` payload, read by the host page's version
    check, #1341). Bumping ``manifest.json`` is all
    a release needs.

    BLOCKING (``read_text``) — must NOT be called on the event loop (#343).
    On the HA path ``async_setup_entry`` runs it via
    ``hass.async_add_executor_job`` and passes the result into
    ``AppContext(version=...)`` explicitly; the synchronous ``default_factory``
    on the dataclass is only a fallback for the standalone dev server and
    tests, which are not on HA's loop. Falls back to ``"unknown"`` only if the
    file is missing or malformed.
    """
    try:
        data = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
        version = data.get("version")
        if isinstance(version, str) and version:
            return version
    except (OSError, ValueError) as err:  # pragma: no cover — defensive
        _LOGGER.warning("Could not read version from %s: %s", _MANIFEST_PATH, err)
    return _VERSION_FALLBACK


@dataclass
class AppContext:
    """Everything the views and websocket handlers need to do their job."""

    runtime: Runtime
    game: QuizifyGameState
    analytics: QuizifyAnalytics
    ws_handler: QuizifyWebSocketHandler
    question_stats: QuestionStatsService | None = None
    # Integration version (from manifest.json). Drives cache-busters in
    # the served HTML, the service-worker cache name, and the /status
    # endpoint. Default-factory keeps existing AppContext(...) call sites
    # working without passing version explicitly.
    version: str = field(default_factory=read_manifest_version)
    # Home Assistant's configured language (``hass.config.language``), set
    # only on the HA path. ``None`` on the standalone dev server, which has
    # no hass. The admin page uses this as the first source for its initial
    # UI language (substituted into the ``{{HA_LANG}}`` token).
    ha_language: str | None = None
    # Worker endpoint a composed community pack is POSTed to so it lands as a
    # GitHub issue for review (#180). ``None``/empty keeps the whole in-app
    # submission feature hidden and inert — which only the standalone dev
    # server does: on HA it is the option or, since #1127, the built-in
    # DEFAULT_COMMUNITY_SUBMIT_URL. Mutable so an options-flow change re-points
    # it without an HA restart.
    community_submit_url: str | None = None
    # Shared secret sent as the ``X-Quizify-Secret`` header on the worker POST
    # (#256), for a self-hosted worker. Always ``None`` with the built-in
    # default URL (#1127). ``None``/empty → header omitted. Mutable so an
    # options-flow change applies without an HA restart, mirroring
    # ``community_submit_url``.
    community_submit_secret: str | None = None
    # The five "House Plays Along" consumers plus the config-entry settings they
    # share (#789). ``None`` on the standalone dev server, which has no config
    # entry and no Home Assistant to drive. They used to be reachable only via
    # the old per-domain dict on ``hass.data``, which this class replaced; unload
    # detaches them from here.
    house: HouseConsumers | None = None
    # Lazily created per-context stores (presets, pack news, question flags),
    # keyed by name. They live and die with this context so an unload/reload
    # starts them fresh instead of keeping them for the life of the HA process
    # (#1342); the views and the ``start_game`` service share one instance (and
    # so one lock) per key.
    stores: dict[str, Any] = field(default_factory=dict)
