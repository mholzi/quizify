"""``quizify.grant_powerup``: a deterministic targeted power-up (#1627)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

pytest.importorskip("homeassistant")
pytest.importorskip("tests.ha_harness").require()

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import ServiceValidationError  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.quizify.const import DOMAIN  # noqa: E402
from custom_components.quizify.game.powerups import PowerUpType  # noqa: E402
from tests.ctx_view import domain_view  # noqa: E402
from tests.ha_harness import MockConfigEntry  # noqa: E402

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def _stub_frontend_panel():
    with (
        patch("homeassistant.components.frontend.async_register_built_in_panel"),
        patch("homeassistant.components.frontend.async_remove_panel"),
    ):
        yield


async def _setup(hass: HomeAssistant):
    assert await async_setup_component(hass, "http", {"http": {}})
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id) is True
    await hass.async_block_till_done()
    view = domain_view(hass)
    send = AsyncMock()
    view["ws_handler"].conn.send_to_player = send
    return view["game"], send


def _start(game, **kwargs) -> None:
    game.add_player("Alex")
    game.add_player("Bo")
    game.start_game(num_rounds=10, lightning_enabled=False, **kwargs)
    game.start_next_question()


async def _grant(hass, player="Alex", kind="steal") -> None:
    await hass.services.async_call(
        DOMAIN, "grant_powerup", {"player": player, "type": kind}, blocking=True
    )


@pytest.mark.parametrize("kind", ["freeze", "steal"])
async def test_grant_fills_inventory_and_tells_the_phone(
    hass: HomeAssistant, kind: str
) -> None:
    game, send = await _setup(hass)
    _start(game)

    await _grant(hass, kind=kind)

    assert game.get_player_powerup("Alex") is PowerUpType(kind)
    player, message = send.await_args.args
    assert player.name == "Alex"
    assert message == {"type": "powerup_assigned", "powerup_type": kind}


async def test_granted_steal_takes_points_from_the_target(
    hass: HomeAssistant,
) -> None:
    game, _send = await _setup(hass)
    _start(game)
    correct = next(
        i for i, a in enumerate(game._current_question.answers) if a.correct
    )
    game.submit_answer("Bo", correct)
    before = game.get_player("Bo").score
    await _grant(hass)

    effect = game.use_powerup("Alex", "Bo")

    assert effect.stolen_points > 0
    assert game.get_player("Bo").score == before - effect.stolen_points


async def test_unknown_player_is_rejected(hass: HomeAssistant) -> None:
    game, send = await _setup(hass)
    _start(game)
    with pytest.raises(ServiceValidationError, match="Nobody"):
        await _grant(hass, player="Nobody")
    send.assert_not_awaited()


async def test_no_active_question_is_rejected(hass: HomeAssistant) -> None:
    game, send = await _setup(hass)
    game.add_player("Alex")
    with pytest.raises(ServiceValidationError, match="No question"):
        await _grant(hass)
    _start(game)
    game.evaluate_round()
    with pytest.raises(ServiceValidationError, match="No question"):
        await _grant(hass)
    send.assert_not_awaited()


async def test_powerups_off_is_rejected(hass: HomeAssistant) -> None:
    game, send = await _setup(hass)
    _start(game, powerups_enabled=False)
    with pytest.raises(ServiceValidationError, match="switched off"):
        await _grant(hass)
    assert game.get_player_powerup("Alex") is None
    send.assert_not_awaited()
