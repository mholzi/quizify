"""Home Assistant sign-in check for pairing an admin tab.

Quizify's pages and its WebSocket are served from ``hass.http.app.router``
without Home Assistant's auth middleware, so players can join from any phone
without an HA account. The admin role is different: the first admin tab (on a
fresh install, and again after ``quizify.reset_admin_session``) is paired
through the host's Home Assistant sign-in. The client presents an HA access
token, and this module decides whether it belongs to a user who may host.

Who may host: an active Home Assistant administrator (not a system-generated
user). That matches ``quizify.reset_admin_session``, which is an admin-only
service (#1311) so a kid account or a shared wall tablet cannot take the host
seat, and Beatify's default. A paired device holds the admin token, and the
token wins the crown over whoever holds it (#1339), so pairing must not be
open to more accounts than the reset is.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from aiohttp import web

_LOGGER = logging.getLogger(__name__)


def _resolve_user(hass: Any, token: object) -> tuple[Any | None, str | None]:
    """Return ``(user, None)`` when *token* may host, else ``(None, reason)``.

    The reasons (#1443) are what the not-host page tells the visitor:
    ``no_token`` (nothing presented), ``invalid_token`` (unknown, expired or
    revoked, or no Home Assistant to ask), ``not_admin`` (a valid sign-in of an
    active person who is not an administrator) and ``inactive`` (disabled or
    system-generated user).
    """
    if hass is None or not isinstance(token, str) or not token:
        return None, "no_token"
    try:
        refresh_token = hass.auth.async_validate_access_token(token)
    except Exception:  # noqa: BLE001 - any decode/validation error means "no"
        return None, "invalid_token"
    if refresh_token is None:
        return None, "invalid_token"
    user = getattr(refresh_token, "user", None)
    if user is None:
        return None, "invalid_token"
    if not getattr(user, "is_active", False):
        return None, "inactive"
    if getattr(user, "system_generated", False):
        return None, "inactive"
    if not getattr(user, "is_admin", False):
        _LOGGER.warning(
            "Quizify host pairing refused for Home Assistant user %s: "
            "not an administrator",
            getattr(user, "name", None),
        )
        return None, "not_admin"
    return user, None


def ha_user_for_token(hass: Any, token: object) -> Any | None:
    """Return the HA user behind *token* when that user may host, else None.

    The user must be active, not system-generated, and a Home Assistant
    administrator.

    ``hass`` is None on the standalone dev server, which has no Home Assistant
    to ask, so nothing validates there. Never raises: *token* comes straight
    from the client.
    """
    return _resolve_user(hass, token)[0]


def ha_refusal_reason(hass: Any, token: object) -> str | None:
    """Why *token* may not host (``None`` when it may), for the pairing 401."""
    return _resolve_user(hass, token)[1]


def bearer_token(request: web.Request) -> str | None:
    """Return the token of an ``Authorization: Bearer ...`` header, if any."""
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    return token or None
