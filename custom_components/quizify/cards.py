"""Lovelace resource registration for the Quizify custom cards (#278).

A custom card only exists for a dashboard once its JavaScript is registered as
a Lovelace *resource*. Doing that by hand means walking the host through
Settings → Dashboards → Resources, which is exactly the kind of step people
skip before reporting the card as broken. When Lovelace runs in storage mode
(the default) we can add the resource ourselves.

Two rules govern everything here:

* **Setup must never fail because of this.** The card is a convenience; the
  game does not depend on it. Every path is wrapped, and a failure downgrades
  to a log line telling the host what to add manually.
* **Never register twice.** The resource list is persisted, so an unguarded
  add would append a duplicate on every restart.

YAML-mode Lovelace has no writable resource store — there the host owns
``configuration.yaml`` and we only log what to put in it.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

#: URL the card is served from. It lives under the existing static mount
#: (``STATIC_URL_PREFIX`` + ``www/``), so no extra route is needed.
CARD_URL = "/quizify/static/cards/quizify-host-card.js"
TV_CARD_URL = "/quizify/static/cards/quizify-tv.js"


def _resource_url(version: str | None, card_url: str = CARD_URL) -> str:
    """Return the card URL with the manifest version as a cache-buster.

    Same trick the HTML pages use: a dashboard that cached the previous card
    would otherwise keep it until the host cleared their browser.
    """
    if card_url == TV_CARD_URL:
        # Keep the ownership marker used by the initial Cast implementation.
        return f"{card_url}?source=quizify&v={version or '0'}"
    return f"{card_url}?v={version}" if version else card_url


def _managed_url(url: str, card_url: str) -> bool:
    """Preserve manually registered TV resources, including custom versions."""
    if card_url == TV_CARD_URL:
        return url.startswith(card_url + "?source=quizify&")
    return url.split("?")[0] == card_url


def _lovelace_collection(hass: HomeAssistant, name: str) -> Any:
    """HA 2024.12 stores a mapping, newer cores expose attributes."""
    lovelace: Any = hass.data.get("lovelace")
    if isinstance(lovelace, dict):
        return lovelace.get(name)
    return getattr(lovelace, name, None)


def dashboard_registry(hass: HomeAssistant) -> Any:
    """Return the dashboard mapping when Lovelace is loaded."""
    return _lovelace_collection(hass, "dashboards")


async def async_unregister_card_resource(
    hass: HomeAssistant, card_url: str = CARD_URL
) -> None:
    """Remove the card resource setup registered (#1342). Never raises."""
    try:
        resources = _lovelace_collection(hass, "resources")
        if not hasattr(resources, "async_delete_item"):
            return
        if not getattr(resources, "loaded", True):
            await resources.async_load()
            resources.loaded = True
        for item in list(resources.async_items() or []):
            url = str(item.get("url", ""))
            if _managed_url(url, card_url):
                await resources.async_delete_item(item["id"])
                _LOGGER.debug("Removed Quizify card resource")
    except Exception:  # noqa: BLE001 — unload must not fail over a convenience
        _LOGGER.warning("Could not remove the Quizify card resource", exc_info=True)


async def async_register_card_resource(
    hass: HomeAssistant, version: str | None = None, card_url: str = CARD_URL
) -> bool:
    """Add a Quizify card to Lovelace's resource list if it isn't there yet.

    Returns ``True`` when the resource is present afterwards (either because we
    added it or because it already was), ``False`` when the host has to add it
    by hand. Never raises.
    """
    url = _resource_url(version, card_url)
    try:
        resources = _lovelace_collection(hass, "resources")

        if resources is None:
            _LOGGER.info(
                "Lovelace resources are not available (YAML mode?) — add %s "
                "manually under Settings > Dashboards > Resources to use the "
                "Quizify card",
                url,
            )
            return False

        if not getattr(resources, "loaded", True):
            await resources.async_load()
            resources.loaded = True

        for item in resources.async_items() or []:
            existing = str(item.get("url", ""))
            # Compare without the cache-buster so a version bump updates the
            # entry instead of adding a second one.
            if existing.split("?")[0] == card_url:
                if not hasattr(resources, "async_update_item"):
                    return True  # YAML resources belong to the administrator.
                if not _managed_url(existing, card_url):
                    return True
                if existing != url:
                    await resources.async_update_item(
                        item["id"], {"url": url, "res_type": "module"}
                    )
                    _LOGGER.debug("Updated Quizify card resource to %s", url)
                return True

        if not hasattr(resources, "async_create_item"):
            _LOGGER.info("Add %s as a module in Lovelace YAML resources", url)
            return False
        await resources.async_create_item({"res_type": "module", "url": url})
        _LOGGER.info("Registered Quizify card as a Lovelace resource (%s)", url)
        return True
    except Exception:  # noqa: BLE001 — a broken card must not break setup
        _LOGGER.warning(
            "Could not register the Quizify card automatically. Add %s as a "
            "JavaScript Module under Settings > Dashboards > Resources to use it.",
            url,
            exc_info=True,
        )
        return False
