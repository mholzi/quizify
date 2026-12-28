"""Exercise Cast lifecycle without a running Home Assistant or Chromecast."""

import asyncio
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, create_autospec, patch

import pytest


@pytest.fixture
def cast():
    def identity(func):
        return func

    frontend = Mock()
    frontend.async_panel_exists.return_value = False
    def require_admin(handler):
        def checked(hass, connection, msg):
            if not connection.user or not connection.user.is_admin:
                raise PermissionError
            return handler(hass, connection, msg)

        return checked

    ws = Mock(websocket_command=lambda schema: identity, require_admin=require_admin)
    stores = {}

    def store(hass, version, key):
        if key not in stores:
            stores[key] = NS(
                async_load=AsyncMock(return_value={}), async_save=AsyncMock()
            )
        return stores[key]

    listeners = {}

    def connect(hass, signal, push):
        listeners[signal] = push
        return lambda: listeners.pop(signal)

    def dispatch(hass, signal, value):
        if signal in listeners:
            listeners[signal](value)

    from custom_components.quizify import const

    modules = {
        "custom_components.quizify.const": const,
        "homeassistant.helpers.storage": NS(Store=store),
        "homeassistant.helpers.dispatcher": NS(
            async_dispatcher_connect=connect, async_dispatcher_send=dispatch
        ),
        "homeassistant.components": NS(frontend=frontend, websocket_api=ws),
        "homeassistant.components.lovelace.dashboard": NS(LovelaceYAML=Mock()),
        "homeassistant.components.media_player": NS(
            MediaPlayerEntityFeature=NS(TURN_ON=128, TURN_OFF=256, STOP=4096)
        ),
        "homeassistant.core": NS(Context=NS, callback=identity),
        "homeassistant.helpers": NS(entity_registry=NS(async_get=lambda h: h.registry)),
    }
    with patch.dict(sys.modules, modules):
        api = runpy.run_path(
            str(Path(__file__).parents[1] / "custom_components/quizify/cast.py"),
            run_name="custom_components.quizify.cast",
        )
    items = []
    ll = NS(dashboards={}, resources=NS(loaded=True, async_items=lambda: items))
    states = {}
    registry = {}
    for name in ("tv", "speaker", "other", "hidden", "offline", "duplicate"):
        key = "media_player." + name
        states[key] = NS(
            entity_id=key,
            name=name,
            attributes={"app_id": "A078F6B0", "supported_features": 128 | 256},
            state="unavailable" if name == "offline" else "idle",
        )
        registry[key] = NS(
            id="registry-" + name,
            platform="other" if name == "other" else "cast",
            hidden_by=name == "hidden",
            device_id="tv" if name == "duplicate" else name,
        )
    states["media_player.speaker"].attributes["device_class"] = "speaker"
    hass = NS(
        data={"lovelace": ll},
        config_entries=NS(
            async_entries=lambda domain: (
                [NS(data={"user_id": "receiver"})] if domain == "cast" else []
            )
        ),
        registry=NS(async_get=registry.get),
        services=NS(async_call=AsyncMock()),
        states=NS(async_all=lambda domain: states.values(), get=states.get),
    )
    tv = api["QuizifyTV"](hass)
    tv.launch.__globals__.update(RETRY_SECONDS=0.005, TIMEOUT_SECONDS=0.15)
    return NS(tv=tv, ll=ll, items=items, ws=ws, hass=hass, api=api)


@pytest.mark.parametrize("legacy", [False, True])
def test_hidden_tv_panel_keeps_cast_path(cast, legacy):
    def modern(hass, component, *, show_in_sidebar=True, **kwargs):
        pass

    def older(hass, component, *, sidebar_title=None, **kwargs):
        pass

    if legacy:
        cast.hass.data["lovelace"] = vars(cast.ll)
        del cast.api["frontend"].async_panel_exists
    register = create_autospec(older if legacy else modern)
    cast.api["frontend"].async_register_built_in_panel = register
    asyncio.run(cast.tv.register())
    assert cast.ll.dashboards["quizify-tv"] is cast.tv.dashboard
    asyncio.run(cast.tv.unregister())
    assert not cast.ll.dashboards
    panel = register.call_args.kwargs
    assert panel["frontend_url_path"] == "quizify-tv"
    assert cast.api["LovelaceYAML"].call_args.args[2]["show_in_sidebar"] is False
    if legacy:
        assert panel.get("sidebar_title") is None
        assert "show_in_sidebar" not in panel
    else:
        assert panel["show_in_sidebar"] is False


def test_registration_and_reload(cast):
    async def check():
        for _ in range(2):
            tv = cast.api["QuizifyTV"](cast.hass)
            await tv.register()
            assert cast.ll.dashboards["quizify-tv"] is tv.dashboard
            assert not cast.items  # Only cards.py handles resources.
            await tv.unregister()
            assert not cast.items and not cast.ll.dashboards
        assert cast.ws.async_register_command.call_count == 3
        cast.ll.dashboards["quizify-tv"] = "mine"
        await cast.tv.register()
        await cast.tv.unregister()
        assert cast.ll.dashboards["quizify-tv"] == "mine"

    asyncio.run(check())


def test_retry_and_real_confirmation(cast):
    async def check():
        tv = cast.tv
        await tv.register()
        assert tv.players() == [{"name": "tv", "id": "media_player.tv", "zoom": 100}]
        assert await tv.launch("media_player.other", "user") == "unavailable"
        call = cast.hass.services.async_call
        task = asyncio.create_task(tv.launch("media_player.tv", "user"))
        await asyncio.sleep(0)
        assert await tv.launch("media_player.tv", "user") == "busy"
        conn = Mock(user=NS(system_generated=False, is_admin=True))
        cast.api["tv_mount"](cast.hass, conn, {"id": 1})
        token = conn.send_result.call_args.args[1]["token"]
        cast.api["tv_ready"](cast.hass, conn, {"id": 2, "token": "old"})
        await asyncio.sleep(0.025)
        assert call.await_count == 2 and not task.done()
        assert call.await_args.args == (
            "cast",
            "show_lovelace_view",
            {
                "entity_id": "media_player.tv",
                "dashboard_path": "quizify-tv",
                "view_path": "game",
            },
        )
        cast.api["tv_ready"](cast.hass, conn, {"id": 3, "token": token})
        assert await task == "ready" and tv.token is None

    asyncio.run(check())


def test_switched_app_and_unload(cast):
    async def check():
        tv = cast.tv
        await tv.register()
        cast.hass.states.get("media_player.tv").attributes["app_id"] = "another"
        assert await tv.launch("media_player.tv", "user") == "timeout"
        assert cast.hass.services.async_call.await_count == 1
        task = asyncio.create_task(tv.launch("media_player.tv", "user"))
        await asyncio.sleep(0)
        await tv.unregister()
        assert await task == "unavailable"

    asyncio.run(check())


@pytest.mark.parametrize(
    ("action", "service"),
    [("on", "turn_on"), ("off", "turn_off"), ("stop", "turn_off")],
)
def test_cast_controls(cast, action, service):
    player = "media_player.tv"
    assert asyncio.run(cast.tv.control(player, action, "host")) == "sent"
    call = cast.hass.services.async_call
    assert call.await_args.args == ("media_player", service, {"entity_id": player})
    assert call.await_args.kwargs["context"].user_id == "host"


def test_media_stop_and_unsupported_commands(cast):
    async def check():
        player = "media_player.tv"
        attrs = cast.hass.states.get(player).attributes
        attrs["app_id"] = "regular-media"
        assert await cast.tv.control(player, "stop", "host") == "unsupported"
        assert await cast.tv.control(player, "play_media", "host") == "unsupported"
        assert (
            await cast.tv.control("media_player.other", "off", "host") == "unavailable"
        )
        call = cast.hass.services.async_call
        call.assert_not_awaited()
        attrs["supported_features"] |= 4096
        assert await cast.tv.control(player, "stop", "host") == "sent"
        assert call.await_args.args[1] == "media_stop"

    asyncio.run(check())


@pytest.mark.parametrize("action", ["stop", "off"])
def test_interrupt_suppresses_retry(cast, action):
    async def check():
        player = "media_player.tv"
        task = asyncio.create_task(cast.tv.launch(player, "host"))
        await asyncio.sleep(0)
        assert await cast.tv.control(player, action, "host") == "sent"
        assert await task != "ready"
        assert [c.args[1] for c in cast.hass.services.async_call.await_args_list] == [
            "show_lovelace_view",
            "turn_off",
        ]

    asyncio.run(check())


def test_zoom_is_live_per_tv_and_restored_after_reload(cast):
    async def check():
        tv = cast.tv
        await tv.register()
        player = "media_player.tv"
        other = "media_player.duplicate"
        cast.hass.registry.async_get(other).device_id = "second-tv"
        assert await tv.set_zoom(player, 90) == "sent"
        task = asyncio.create_task(tv.launch(player, "host"))
        await asyncio.sleep(0)
        conn = Mock(
            subscriptions={},
            user=NS(id="receiver", system_generated=True, is_active=True, is_admin=False),
        )
        cast.api["tv_mount"](cast.hass, conn, {"id": 1})
        mount = conn.send_result.call_args.args[1]
        assert mount["zoom"] == 90
        cast.api["tv_zoom"](cast.hass, conn, {"id": 2, "display": mount["display"]})
        conn.send_event.assert_called_once_with(2, {"zoom": 90})
        cast.api["tv_ready"](cast.hass, conn, {"id": 3, "token": mount["token"]})
        assert await task == "ready"
        assert await tv.set_zoom(other, 110) == "sent"
        assert conn.send_event.call_count == 1
        assert await tv.set_zoom(player, 85) == "sent"
        conn.send_event.assert_called_with(2, {"zoom": 85})
        conn.subscriptions[2]()
        await tv.unregister()
        tv.zoom_store.async_load.return_value = (
            tv.zoom_store.async_save.await_args.args[0]
        )
        restored = cast.api["QuizifyTV"](cast.hass)
        await restored.register()
        assert {p["id"]: p["zoom"] for p in restored.players()} == {
            player: 85,
            other: 110,
        }
        assert await restored.set_zoom(player, 100) == "sent"
        assert conn.send_event.call_count == 2

    asyncio.run(check())


def test_zoom_rejects_invalid_values_and_failed_writes(cast):
    async def check():
        tv = cast.tv
        assert await tv.set_zoom("media_player.tv", 69) == "unsupported"
        assert await tv.set_zoom("media_player.tv", 121) == "unsupported"
        assert await tv.set_zoom("media_player.other", 100) == "unavailable"
        tv.zoom_store.async_save.assert_not_awaited()
        tv.zoom_store.async_save.side_effect = OSError()
        assert await tv.set_zoom("media_player.tv", 91) == "failed"
        assert tv.players()[0]["zoom"] == 100

    asyncio.run(check())


def test_last_tv_per_host_survives_reload_and_offline_fallback(cast):
    async def check():
        tv = cast.tv
        await tv.register()
        first, second = "media_player.tv", "media_player.duplicate"
        cast.hass.registry.async_get(second).device_id = "second-tv"
        assert await tv.select_player("media_player.other", "a") == "unavailable"
        assert await tv.select_player(first, "a") == "sent"
        assert await tv.select_player(second, "b") == "sent"
        await tv.unregister()
        tv.selection_store.async_load.return_value = (
            tv.selection_store.async_save.await_args.args[0]
        )
        restored = cast.api["QuizifyTV"](cast.hass)
        await restored.register()

        def selected(user):
            return [p["id"] for p in restored.players(user) if p.get("selected")]

        assert selected("a") == [first]
        assert selected("b") == [second]
        assert selected("c") == []
        cast.hass.states.get(first).state = "unavailable"
        assert selected("a") == []
        assert restored.players("a")[0]["id"] == second
        cast.hass.states.get(first).state = "idle"
        assert selected("a") == [first]
        assert await restored.select_player(second, "a") == "sent"
        assert selected("a") == [second]
        cast.hass.services.async_call.assert_not_awaited()

    asyncio.run(check())


def test_ha_admin_required_for_cast(cast, monkeypatch):
    from custom_components.quizify.server import views

    async def check():
        hass = cast.hass
        await cast.tv.register()
        hass.services.has_service = Mock(return_value=True)
        user = NS(is_active=True, is_admin=False, id="host")
        hass.auth = NS(async_validate_access_token=lambda token: NS(user=user))
        ctx = NS(runtime=NS(hass=hass))
        monkeypatch.setattr(views, "_get_ctx", lambda req: ctx)
        request = NS(method="GET", headers={}, host="ha.local", query={})
        assert (await views.cast_view(request)).status == 401
        request.headers["Authorization"] = "Bearer signed-in"
        assert (await views.cast_view(request)).status == 401
        user.is_admin = True
        assert "media_player.tv" in (await views.cast_view(request)).text
        request.method = "POST"
        request.query["entity_id"] = "media_player.tv"
        request.query["action"] = "select"
        assert "sent" in (await views.cast_view(request)).text
        request.method = "GET"
        assert '"selected": true' in (await views.cast_view(request)).text
        request.method = "POST"
        del request.query["action"]
        cast.tv.launch = AsyncMock(return_value="ready")
        assert "ready" in (await views.cast_view(request)).text
        cast.tv.launch.assert_awaited_once_with("media_player.tv", "host")
        request.query["action"] = "off"
        assert "sent" in (await views.cast_view(request)).text
        assert hass.services.async_call.await_args.args[1] == "turn_off"
        request.query.update(action="zoom", percent="bad")
        assert (await views.cast_view(request)).status == 400
        request.query["percent"] = "94"
        assert "sent" in (await views.cast_view(request)).text
        assert cast.tv.players()[0]["zoom"] == 94

    asyncio.run(check())


def test_cast_frame_policy_is_opt_in(monkeypatch):
    from custom_components.quizify.server import views

    async def check():
        async def serve(request, filename):
            return views.web.Response(headers=views._HTML_HEADERS)

        monkeypatch.setattr(views, "_serve_html", serve)
        for query in ({"cast": "1"}, {}):
            response = await views.dashboard_view(NS(query=query))
            policy = response.headers["Content-Security-Policy"]
            assert ("https://cast.home-assistant.io" in policy) == bool(query)
            assert policy.startswith("frame-ancestors 'self'")

    asyncio.run(check())

@pytest.mark.parametrize("command", ["tv_mount", "tv_ready", "tv_zoom"])
@pytest.mark.parametrize(
    ("uid", "system", "active"),
    [("receiver", False, True), ("other", True, True), ("receiver", True, False)],
)
def test_receiver_commands_deny_untrusted_users(cast, command, uid, system, active):
    cast.hass.data["quizify_cast"] = cast.tv
    cast.tv.token = "pending"
    conn = Mock(
        subscriptions={},
        user=NS(id=uid, system_generated=system, is_active=active, is_admin=False),
    )
    with pytest.raises(PermissionError):
        cast.api[command](
            cast.hass, conn, {"id": 1, "token": "pending", "display": "tv"}
        )
    conn.send_result.assert_not_called()
    conn.send_event.assert_not_called()
    assert not conn.subscriptions and not cast.tv.ready.is_set()


def test_uninstall_removes_both_preferences(cast):
    from custom_components.quizify import async_remove_entry

    removed = []

    def store(hass, version, key):
        return NS(async_remove=AsyncMock(side_effect=lambda: removed.append(key)))

    async def check():
        await cast.tv.register()
        await cast.tv.unregister()
        assert not removed
        await async_remove_entry(cast.hass, Mock())
        assert sorted(removed) == ["quizify.last_display", "quizify.tv_zoom"]

    with patch.dict(sys.modules, {"homeassistant.helpers.storage": NS(Store=store)}):
        asyncio.run(check())


def test_tv_resource_storage_and_yaml(cast):
    from custom_components.quizify import cards

    async def check():
        url = cards.TV_CARD_URL
        register = cards.async_register_card_resource
        unregister = cards.async_unregister_card_resource
        # A YAML collection exposes only async_items. Never edit its list.
        assert not await register(cast.hass, "1", url)
        assert not cast.items
        manual = {"url": url + "?custom=1", "type": "module"}
        cast.items.append(manual)
        assert await register(cast.hass, "1", url)
        await unregister(cast.hass, url)
        assert cast.items == [manual]

        res = cast.ll.resources
        res.async_create_item = AsyncMock()
        res.async_update_item = AsyncMock()
        res.async_delete_item = AsyncMock()
        assert await register(cast.hass, "1", url)
        await unregister(cast.hass, url)
        res.async_update_item.assert_not_awaited()
        res.async_delete_item.assert_not_awaited()
        cast.items[:] = [{"url": cards.CARD_URL, "id": "host"}]
        assert await register(cast.hass, "1", url)
        created = res.async_create_item.call_args.args[0]
        assert created["url"].startswith(url + "?source=quizify&")
        cast.items.append({"id": "tv", "url": created["url"]})
        assert await register(cast.hass, "1", url)
        assert await register(cast.hass, "2", url)
        res.async_create_item.assert_awaited_once()
        res.async_update_item.assert_awaited_once()
        await unregister(cast.hass, url)
        res.async_delete_item.assert_awaited_once_with("tv")

    asyncio.run(check())


def test_real_ha_gate_only_trusts_admin_or_cast():
    """Exercise the actual HA decorator when core is installed."""
    pytest.importorskip("homeassistant.components.websocket_api")
    from homeassistant.exceptions import Unauthorized

    from custom_components.quizify import cast as native

    hass = NS(
        data={},
        config_entries=NS(
            async_entries=lambda domain: [NS(data={"user_id": "receiver"})]
        ),
    )
    user = NS(id="guest", is_admin=False, system_generated=False, is_active=True)
    conn = Mock(user=user)
    for command in (native.tv_mount, native.tv_ready, native.tv_zoom):
        with pytest.raises(Unauthorized):
            command(hass, conn, {"id": 1})
    conn.send_result.assert_not_called()
    user.is_admin = True
    native.tv_mount(hass, conn, {"id": 2})
    conn.send_result.assert_called_once_with(2, {"token": None})
    user.is_admin = False
    user.system_generated = True
    user.id = "receiver"
    native.tv_mount(hass, conn, {"id": 3})
    conn.send_result.assert_called_with(3, {"token": None})
