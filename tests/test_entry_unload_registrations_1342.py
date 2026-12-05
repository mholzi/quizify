"""Unload removes what setup registered; nothing reads ``hass.data[DOMAIN]`` (#1342)."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

pytest.importorskip("homeassistant")
pytest.importorskip("tests.ha_harness").require()

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.quizify.cards import CARD_URL  # noqa: E402
from custom_components.quizify.const import DOMAIN  # noqa: E402
from custom_components.quizify.services import SERVICE_NAMES  # noqa: E402
from tests.ctx_view import live_ctx  # noqa: E402
from tests.ha_harness import MockConfigEntry  # noqa: E402

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

_PKG = _REPO_ROOT / "custom_components" / "quizify"


class _FakeResources:
    """The slice of Lovelace's resource collection the card code touches."""

    loaded = True

    def __init__(self) -> None:
        self.items: list[dict] = []
        self._next = 0

    def async_items(self) -> list[dict]:
        return list(self.items)

    async def async_create_item(self, data: dict) -> dict:
        self._next += 1
        item = {"id": f"r{self._next}", **data}
        self.items.append(item)
        return item

    async def async_update_item(self, item_id: str, data: dict) -> None:
        for item in self.items:
            if item["id"] == item_id:
                item.update(data)

    async def async_delete_item(self, item_id: str) -> None:
        self.items = [i for i in self.items if i["id"] != item_id]


@pytest.fixture(autouse=True)
def _stub_frontend_panel():
    panels: dict = {}
    with (
        patch(
            "homeassistant.components.frontend.async_register_built_in_panel",
            side_effect=lambda _h, *, frontend_url_path, **_kw: panels.setdefault(
                frontend_url_path, True
            ),
        ),
        patch(
            "homeassistant.components.frontend.async_remove_panel",
            side_effect=lambda _h, path: panels.pop(path),
        ),
    ):
        yield panels


@pytest.fixture
async def loaded(hass: HomeAssistant):
    assert await async_setup_component(hass, "http", {"http": {}})
    await hass.async_block_till_done()
    resources = _FakeResources()
    hass.data["lovelace"] = SimpleNamespace(resources=resources)
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id) is True
    await hass.async_block_till_done()
    return hass, entry, resources


def _card_items(resources: _FakeResources) -> list[dict]:
    return [i for i in resources.items if i["url"].split("?")[0] == CARD_URL]


async def test_setup_registers_services_and_resource(loaded) -> None:
    hass, entry, resources = loaded
    for name in SERVICE_NAMES:
        assert hass.services.has_service(DOMAIN, name), name
    assert len(_card_items(resources)) == 1
    assert entry.runtime_data is live_ctx(hass)


async def test_unload_removes_services_and_resource(loaded) -> None:
    hass, entry, resources = loaded
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    for name in SERVICE_NAMES:
        assert not hass.services.has_service(DOMAIN, name), name
    assert _card_items(resources) == []


async def test_reload_reregisters_cleanly(loaded) -> None:
    hass, entry, resources = loaded
    for _ in range(2):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    for name in SERVICE_NAMES:
        assert hass.services.has_service(DOMAIN, name), name
    assert len(_card_items(resources)) == 1


async def test_unload_without_lovelace_resources_still_works(
    hass: HomeAssistant,
) -> None:
    """YAML-mode Lovelace (no resource store): nothing registered, unload clean."""
    assert await async_setup_component(hass, "http", {"http": {}})
    await hass.async_block_till_done()
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, "start_game")


def test_no_hass_data_domain_reads_remain() -> None:
    """The runtime lives on the entry / CtxHolder, never on ``hass.data[DOMAIN]``."""
    pattern = re.compile(
        r"hass\.data\s*\[\s*DOMAIN\s*\]"
        r"|hass\.data\.(get|pop|setdefault)\(\s*DOMAIN\b"
        r"|DOMAIN\s+(not\s+)?in\s+hass\.data"
    )
    offenders = []
    for path in _PKG.rglob("*.py"):
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if pattern.search(line):
                offenders.append(f"{path.relative_to(_REPO_ROOT)}:{lineno}")
    assert not offenders, offenders
