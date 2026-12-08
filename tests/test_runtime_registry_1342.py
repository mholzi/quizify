"""One runtime registry with one lifetime (#1342).

The plain HTTP views used to read the AppContext off HA's aiohttp app, a key
that was never cleared on unload, and cached their stores on that same app. So
after an unload ``/quizify/admin`` kept answering against the dead context, and
every setup wrote a new key into an application HA had already frozen.

Now the app carries one ``CtxHolder``, put there once together with the routes;
setup and unload only swap ``holder.ctx``, and the stores live on the context.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

pytest.importorskip("homeassistant")
pytest.importorskip("tests.ha_harness").require()

from aiohttp import web  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.quizify.const import DOMAIN  # noqa: E402
from custom_components.quizify.server.context import (  # noqa: E402
    APP_CTX_KEY,
    CtxHolder,
    require_ctx,
    resolve_ctx,
)
from custom_components.quizify.server.views import get_preset_store  # noqa: E402
from tests.ctx_view import domain_view  # noqa: E402
from tests.ha_harness import MockConfigEntry  # noqa: E402

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def _stub_frontend_panel():
    from unittest.mock import patch  # noqa: PLC0415

    panels: dict = {}
    with (
        patch(
            "homeassistant.components.frontend.async_register_built_in_panel",
            side_effect=lambda _hass, *, frontend_url_path, **_kw: panels.setdefault(
                frontend_url_path, True
            ),
        ),
        patch(
            "homeassistant.components.frontend.async_remove_panel",
            side_effect=lambda _hass, path: panels.pop(path),
        ),
    ):
        yield panels


@pytest.fixture
async def loaded(hass: HomeAssistant) -> tuple[HomeAssistant, MockConfigEntry]:
    assert await async_setup_component(hass, "http", {"http": {}})
    await hass.async_block_till_done()
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id) is True
    await hass.async_block_till_done()
    return hass, entry


async def test_unload_clears_the_context_and_stores(loaded) -> None:
    hass, entry = loaded
    app = hass.http.app
    ctx = resolve_ctx(app)
    assert ctx is not None and ctx is domain_view(hass)["ctx"]
    await get_preset_store(app).list()
    assert "preset" in ctx.stores

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert resolve_ctx(app) is None
    with pytest.raises(web.HTTPServiceUnavailable):
        require_ctx(app)
    with pytest.raises(web.HTTPServiceUnavailable):
        get_preset_store(app)


async def test_views_answer_503_after_unload(loaded) -> None:
    from custom_components.quizify.server import views  # noqa: PLC0415

    hass, entry = loaded
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    request = SimpleNamespace(
        app=hass.http.app, query={}, headers={"X-Quizify-Token": "x"}
    )
    with pytest.raises(web.HTTPServiceUnavailable):
        views._is_admin_authenticated(request)  # type: ignore[arg-type]
    with pytest.raises(web.HTTPServiceUnavailable):
        views._flag_store(request)  # type: ignore[arg-type]


async def test_reload_swaps_the_context_without_touching_the_app(loaded) -> None:
    hass, entry = loaded
    app = hass.http.app
    holder = app[APP_CTX_KEY]
    assert isinstance(holder, CtxHolder)
    first = holder.ctx
    first_store = get_preset_store(app)

    keys_before = list(app)
    for _ in range(2):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    # Same holder, same app keys: nothing was written to the app after setup.
    assert app[APP_CTX_KEY] is holder
    assert list(app) == keys_before
    # A fresh context with fresh stores, not the dead one's.
    assert holder.ctx is not None and holder.ctx is not first
    assert get_preset_store(app) is not first_store


async def test_no_frozen_app_writes_after_first_setup(loaded) -> None:
    """Setup/unload/reload never call ``__setitem__`` on the aiohttp app."""
    hass, entry = loaded
    app = hass.http.app
    writes: list[object] = []
    cls = type(app)
    original = cls.__setitem__

    def spy(self, key, value):  # noqa: ANN001
        if self is app:
            writes.append(key)
        return original(self, key, value)

    cls.__setitem__ = spy  # type: ignore[method-assign]
    try:
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    finally:
        cls.__setitem__ = original  # type: ignore[method-assign]
    assert writes == []
