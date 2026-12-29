"""Home Assistant Cast support for Quizify's read-only TV screen."""

from __future__ import annotations

import asyncio
import inspect
import logging
import secrets
from functools import wraps

from homeassistant.components import frontend, websocket_api
from homeassistant.components.lovelace.dashboard import LovelaceYAML
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED
from homeassistant.core import Context, callback
from homeassistant.helpers import entity_registry
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.storage import Store

from .cards import (
    TV_CARD_URL,
    async_register_card_resource,
    async_unregister_card_resource,
    dashboard_registry,
)
from .const import LAST_DISPLAY_STORE, TV_ZOOM_STORE

_LOGGER = logging.getLogger(__name__)
PATH = "quizify-tv"
KEY = "quizify_cast"
RETRY_SECONDS = 8
TIMEOUT_SECONDS = 30
HA_RECEIVER = "A078F6B0"
ZOOM_SIGNAL = "quizify_tv_zoom_"


def _require_cast_or_admin(handler):
    """Use HA's admin gate except for its own configured Cast receiver.

    Core creates this system user in GROUP_ID_USER and downgrades legacy
    admin receivers. Neither a matching name nor a system flag alone suffices.
    """
    admin_handler = websocket_api.require_admin(handler)

    @wraps(handler)
    def checked(hass, connection, msg):
        user = connection.user
        if user and user.system_generated and user.is_active and any(
            entry.data.get("user_id") == user.id
            for entry in hass.config_entries.async_entries("cast")
        ):
            return handler(hass, connection, msg)
        return admin_handler(hass, connection, msg)

    return checked


@websocket_api.websocket_command({"type": "quizify/tv_mount"})
@callback
@_require_cast_or_admin
def tv_mount(hass, connection, msg):
    """Only newly mounted cards can acknowledge the pending attempt."""
    tv = hass.data.get(KEY)
    result = {"token": tv.token if tv else None}
    if tv and tv.launching:
        entry = entity_registry.async_get(hass).async_get(tv.launching)
        if entry:
            result.update(display=entry.id, zoom=tv.zoom.get(entry.id, 100))
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({"type": "quizify/tv_zoom", "display": str})
@callback
@_require_cast_or_admin
def tv_zoom(hass, connection, msg):
    """Keep a mounted receiver on its original display across later launches."""
    tv = hass.data.get(KEY)
    if not tv:
        connection.send_error(msg["id"], "unavailable", "Quizify is unavailable")
        return
    display = msg["display"]

    @callback
    def push(percent):
        connection.send_event(msg["id"], {"zoom": percent})

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(
        hass, ZOOM_SIGNAL + display, push
    )
    connection.send_result(msg["id"])
    push(tv.zoom.get(display, 100))


@websocket_api.websocket_command({"type": "quizify/tv_ready", "token": str})
@callback
@_require_cast_or_admin
def tv_ready(hass, connection, msg):
    tv = hass.data.get(KEY)
    if tv and tv.token == msg["token"]:
        tv.ready.set()
    connection.send_result(msg["id"])


class QuizifyTV:
    """One dashboard per integration, with at most one pending launch."""

    def __init__(self, hass):
        self.hass = hass
        self.dashboard = self.token = None
        self.ready = asyncio.Event()
        self.closed = False
        self.launching = None
        self.zoom = {}
        self.zoom_store = Store(hass, 1, TV_ZOOM_STORE)
        self.zoom_lock = asyncio.Lock()
        self.last_display = {}
        self.selection_store = Store(hass, 1, LAST_DISPLAY_STORE)
        self.selection_lock = asyncio.Lock()

    async def register(self):
        hass = self.hass
        dashboards = dashboard_registry(hass)
        if dashboards is None:
            return
        exists = getattr(frontend, "async_panel_exists", None)
        panel_taken = (
            exists(hass, PATH)
            if exists
            else PATH in hass.data.get("frontend_panels", {})
        )
        if PATH in dashboards or panel_taken:
            _LOGGER.warning(
                "Dashboard path %s already in use, skipping Quizify TV", PATH
            )
            return
        try:
            saved = await self.zoom_store.async_load() or {}
            self.zoom = {
                key: value
                for key, value in saved.items()
                if type(value) is int and 70 <= value <= 120
            }
        except Exception:
            _LOGGER.warning("Unable to load TV zoom settings", exc_info=True)
        try:
            selections = await self.selection_store.async_load()
            if isinstance(selections, dict):
                self.last_display = selections
        except Exception:
            _LOGGER.warning("Unable to load previous TV selections", exc_info=True)
        if KEY not in hass.data:
            websocket_api.async_register_command(hass, tv_mount)
            websocket_api.async_register_command(hass, tv_ready)
            websocket_api.async_register_command(hass, tv_zoom)
        config = {
            "mode": "yaml",
            "icon": "mdi:television-play",
            "title": "Quizify TV",
            "show_in_sidebar": False,
            "require_admin": False,
            "filename": "custom_components/quizify/tv.yaml",
        }
        self.dashboard = LovelaceYAML(hass, PATH, config)
        # Older frontends hide panels by omitting the sidebar title.
        register_panel = frontend.async_register_built_in_panel
        sidebar = {}
        if "show_in_sidebar" in inspect.signature(register_panel).parameters:
            sidebar = {
                "sidebar_title": config["title"],
                "show_in_sidebar": config["show_in_sidebar"],
            }
        register_panel(
            hass,
            "lovelace",
            frontend_url_path=PATH,
            **sidebar,
            sidebar_icon=config["icon"],
            require_admin=False,
            config={"mode": "yaml"},
        )
        dashboards[PATH] = self.dashboard
        hass.data[KEY] = self

    async def unregister(self):
        self.closed = True
        self.ready.set()
        # Drain pending saves before removal can delete the stores.
        async with self.zoom_lock, self.selection_lock:
            pass
        if self.hass.data.get(KEY) is self:
            self.hass.data[KEY] = None  # WebSocket commands persist across reloads.
        dashboards = dashboard_registry(self.hass)
        if (
            self.dashboard is not None
            and dashboards is not None
            and dashboards.get(PATH) is self.dashboard
        ):
            del dashboards[PATH]
            frontend.async_remove_panel(self.hass, PATH)

    def players(self, user_id=None):
        registry = entity_registry.async_get(self.hass)
        devices = {}
        for state in self.hass.states.async_all("media_player"):
            entry = registry.async_get(state.entity_id)
            if (
                not entry
                or entry.platform != "cast"
                or entry.hidden_by
                or state.state in ("unknown", "unavailable")
                or state.attributes.get("device_class") in ("speaker", "receiver")
            ):
                continue
            player = devices.setdefault(
                entry.device_id or state.entity_id,
                {
                    "id": state.entity_id,
                    "name": state.name,
                    "zoom": self.zoom.get(entry.id, 100),
                },
            )
            if user_id and self.last_display.get(user_id) == entry.id:
                player["selected"] = True
        return sorted(devices.values(), key=lambda item: item["name"].casefold())

    async def select_player(self, player, user_id):
        """Remember a host's choice without sending any command to the TV."""
        async with self.selection_lock:
            if self.closed or player not in [p["id"] for p in self.players()]:
                return "unavailable"
            display = entity_registry.async_get(self.hass).async_get(player).id
            if self.last_display.get(user_id) != display:
                updated = {**self.last_display, user_id: display}
                try:
                    await self.selection_store.async_save(updated)
                except Exception:
                    _LOGGER.exception("Unable to remember Quizify TV selection")
                    return "failed"
                self.last_display = updated
            return "sent"

    async def set_zoom(self, player, percent):
        """Store by registry ID so renaming a TV preserves its setting."""
        if not 70 <= percent <= 120:
            return "unsupported"
        async with self.zoom_lock:
            if self.closed or player not in [p["id"] for p in self.players()]:
                return "unavailable"
            display = entity_registry.async_get(self.hass).async_get(player).id
            updated = {**self.zoom, display: percent}
            try:
                await self.zoom_store.async_save(updated)
            except Exception:
                _LOGGER.exception("Unable to save Quizify TV zoom")
                return "failed"
            self.zoom = updated
            async_dispatcher_send(self.hass, ZOOM_SIGNAL + display, percent)
            return "sent"

    async def control(self, player, action, user_id):
        """Only issue supported media commands to a selectable Cast display."""
        if self.closed or player not in [p["id"] for p in self.players()]:
            return "unavailable"
        state = self.hass.states.get(player)
        if not state:
            return "unavailable"
        commands = {
            "on": ("turn_on", MediaPlayerEntityFeature.TURN_ON),
            "off": ("turn_off", MediaPlayerEntityFeature.TURN_OFF),
            "stop": ("media_stop", MediaPlayerEntityFeature.STOP),
        }
        if action not in commands:
            return "unsupported"
        # A Lovelace receiver is an app, not a media stream. Quitting the
        # receiver is the Cast integration's supported way to stop it.
        if action == "stop" and state.attributes.get("app_id") == HA_RECEIVER:
            action = "off"
        service, feature = commands[action]
        if not (state.attributes.get("supported_features", 0) & feature):
            return "unsupported"
        if self.launching == player and action in ("stop", "off"):
            self.launching = None
            self.ready.set()  # Suppress the delayed show_lovelace_view retry.
        try:
            async with asyncio.timeout(10):
                await self.hass.services.async_call(
                    "media_player",
                    service,
                    {"entity_id": player},
                    blocking=True,
                    context=Context(user_id=user_id),
                )
        except Exception:
            _LOGGER.exception("Quizify could not run %s on %s", service, player)
            return "failed"
        return "sent"

    async def launch(self, player, user_id):
        if self.closed or player not in [p["id"] for p in self.players()]:
            return "unavailable"
        if self.token:
            return "busy"
        self.token = secrets.token_urlsafe()
        self.launching = player
        self.ready.clear()

        async def show():
            await self.hass.services.async_call(
                "cast",
                "show_lovelace_view",
                {"entity_id": player, "dashboard_path": PATH, "view_path": "game"},
                blocking=True,
                context=Context(user_id=user_id),
            )

        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                await show()
                try:
                    await asyncio.wait_for(self.ready.wait(), RETRY_SECONDS)
                except TimeoutError:
                    state = self.hass.states.get(player)
                    # Never wake a stopped TV or interrupt a different app.
                    if (
                        not self.closed
                        and not self.ready.is_set()
                        and state
                        and state.state
                        in ("on", "idle", "playing", "paused", "buffering")
                        and state.attributes.get("app_id") == HA_RECEIVER
                    ):
                        await show()
                    await self.ready.wait()
                if self.closed:
                    return "unavailable"
                return "ready" if self.launching else "sent"
        except TimeoutError:
            return "timeout"
        except Exception:
            _LOGGER.exception("Could not cast Quizify to %s", player)
            return "failed"
        finally:
            self.launching = None
            self.token = None


def cast_configured(hass):
    """True when the Home Assistant Cast integration is set up and enabled."""
    return any(
        getattr(entry, "source", None) != "ignore"
        and not getattr(entry, "disabled_by", None)
        for entry in hass.config_entries.async_entries("cast")
    )


async def async_setup_tv(hass, entry, version):
    """Offer the TV dashboard only while the Cast integration is set up.

    Follows Cast being added, disabled or removed while Quizify is running.
    Without Cast, a resource left behind by an earlier setup is removed.
    """
    tv = None
    closed = False
    lock = asyncio.Lock()

    async def sync():
        nonlocal tv
        async with lock:
            if closed:
                return
            try:
                if not cast_configured(hass):
                    if tv:
                        await tv.unregister()
                        tv = None
                    await async_unregister_card_resource(hass, TV_CARD_URL)
                elif tv is None:
                    candidate = QuizifyTV(hass)
                    await candidate.register()
                    if candidate.dashboard is not None:
                        tv = candidate
                        await async_register_card_resource(hass, version, TV_CARD_URL)
            except Exception:
                _LOGGER.warning("Quizify TV registration failed", exc_info=True)

    async def changed(_change, config_entry):
        if config_entry.domain == "cast":
            await sync()

    async def unload():
        nonlocal closed
        closed = True
        async with lock:
            if tv:
                await tv.unregister()
                await async_unregister_card_resource(hass, TV_CARD_URL)

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, changed)
    )
    entry.async_on_unload(unload)
    await sync()
