"""Test access to the loaded entry's runtime state (#1342).

``hass.data[DOMAIN]`` no longer exists; the live :class:`AppContext` is on the
``CtxHolder`` of the HTTP app (and on ``entry.runtime_data``). ``domain_view``
gives tests the old dict-shaped view of it so assertions stay readable.
"""

from __future__ import annotations

from typing import Any

from custom_components.quizify.server.context import resolve_ctx


def live_ctx(hass: Any) -> Any:
    """The loaded AppContext, or ``None`` while Quizify is unloaded."""
    return resolve_ctx(hass.http.app)


def domain_view(hass: Any) -> dict[str, Any]:
    """The loaded context as a dict (empty while unloaded)."""
    ctx = live_ctx(hass)
    if ctx is None:
        return {}
    view: dict[str, Any] = {
        "game": ctx.game,
        "ws_handler": ctx.ws_handler,
        "analytics": ctx.analytics,
        "ctx": ctx,
    }
    if ctx.house is not None:
        view.update(dict(ctx.house.as_pairs()))
    return view
