"""House off must silence a light accent that was already running (#1509).

The live test turns the house on, plays a game, then resets the panel (the admin
page reconnects and pushes ``enabled: False``). The winner sweep is a multi-step
background pulse; it was started while the house was on and used to keep walking
its steps, firing ``light.turn_on`` after the reset. Turning the master off must
cancel the running accent, and no queued step may call a light once it is off.
"""

from __future__ import annotations

import asyncio

import pytest

from custom_components.quizify import lights as lights_mod
from custom_components.quizify.game.state import GamePhase
from custom_components.quizify.game_events import EVENT_WINNER_DECIDED
from custom_components.quizify.lights import QuizifyPartyLights

_REAL_SLEEP = asyncio.sleep


class _Bus:
    def __init__(self) -> None:
        self.listeners: dict[str, list] = {}

    def async_listen(self, event_type, cb):  # noqa: ANN001
        self.listeners.setdefault(event_type, []).append(cb)
        return lambda: self.listeners[event_type].remove(cb)

    def dispatch(self, event_type, data):  # noqa: ANN001
        class _Event:
            pass

        event = _Event()
        event.data = data
        for cb in list(self.listeners.get(event_type, [])):
            cb(event)


class _Hass:
    def __init__(self) -> None:
        self.bus = _Bus()

    def async_create_task(self, coro):  # noqa: ANN001
        return asyncio.ensure_future(coro)


class _Game:
    phase = GamePhase.FINALE
    round = 3
    game_id = "g"

    def register_state_callback(self, cb):  # noqa: ANN001
        pass

    def unregister_state_callback(self, cb):  # noqa: ANN001
        pass


def _setup(monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        lights_mod,
        "fire_and_forget_service",
        lambda _h, domain, service, _d, _c: calls.append((domain, service)),
    )
    gate = asyncio.Event()

    async def _sleep(_delay):
        # Each hold waits for the test to let one step through.
        await gate.wait()
        gate.clear()
        await _REAL_SLEEP(0)

    monkeypatch.setattr(asyncio, "sleep", _sleep)
    hass = _Hass()
    lights = QuizifyPartyLights(
        hass=hass, entity_ids=["light.party"], game_state=_Game()
    )
    lights._last_phase = GamePhase.FINALE
    lights.configure(enabled=True, light_entities=["light.party"])
    return hass, lights, calls, gate


@pytest.mark.asyncio
async def test_house_off_cancels_running_winner_sweep(monkeypatch):
    hass, lights, calls, gate = _setup(monkeypatch)
    hass.bus.dispatch(EVENT_WINNER_DECIDED, {})
    await _yield()
    assert len(calls) == 1  # first beat of the sweep fired while the house was on

    lights.configure(enabled=False)  # the reset: admin pushes enabled=False
    before = len(calls)
    for _ in range(10):
        gate.set()
        await _yield()
    assert len(calls) == before  # nothing after the reset
    assert lights._pulse_task is None


@pytest.mark.asyncio
async def test_pulse_step_does_not_call_a_light_once_master_is_off(monkeypatch):
    """Belt and braces: even a pulse that survived (not cancelled) stays quiet."""
    hass, lights, calls, gate = _setup(monkeypatch)
    hass.bus.dispatch(EVENT_WINNER_DECIDED, {})
    await _yield()
    task = lights._pulse_task
    lights._settings.enabled_override = False  # master off without configure()
    for _ in range(10):
        gate.set()
        await _yield()
    assert len(calls) == 1
    assert task is not None and task.done()


async def _yield() -> None:
    for _ in range(5):
        await _REAL_SLEEP(0)


class _State:
    def __init__(self, state, attributes):  # noqa: ANN001
        self.state = state
        self.attributes = attributes


def _snapshot_setup(monkeypatch):
    """House on, lights follow OFF (no phase baseline), a running accent."""
    calls: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(
        lights_mod,
        "fire_and_forget_service",
        lambda _h, domain, service, data, _c: calls.append((domain, service, data)),
    )
    gate = asyncio.Event()

    async def _sleep(_delay):
        await gate.wait()
        gate.clear()
        await _REAL_SLEEP(0)

    monkeypatch.setattr(asyncio, "sleep", _sleep)
    hass = _Hass()
    hass.states = type(
        "S",
        (),
        {
            "get": staticmethod(
                lambda _e: _State(
                    "on", {"brightness": 255, "rgb_color": [10, 20, 30]}
                )
            )
        },
    )()
    lights = QuizifyPartyLights(
        hass=hass, entity_ids=["light.party"], game_state=_Game()
    )
    lights._last_phase = None
    lights.configure(enabled=True, lights_follow=False, light_entities=["light.party"])
    return hass, lights, calls, gate


@pytest.mark.asyncio
async def test_house_off_mid_accent_restores_snapshot_once_1515(monkeypatch):
    hass, lights, calls, gate = _snapshot_setup(monkeypatch)
    hass.bus.dispatch(EVENT_WINNER_DECIDED, {})
    await _yield()
    assert lights._restore_snapshot  # snapshot taken before the accent
    before = len(calls)

    lights.configure(enabled=False, lights_follow=False)
    restores = [c for c in calls[before:] if c[2].get("rgb_color") == [10, 20, 30]]
    assert len(restores) == 1
    assert restores[0][1] == "turn_on"
    assert lights._restore_snapshot is None
    after = len(calls)
    for _ in range(10):
        gate.set()
        await _yield()
    assert len(calls) == after  # no further accent steps


@pytest.mark.asyncio
async def test_house_off_in_flight_and_queued_accent_one_restore_then_silence_1522(
    monkeypatch,
):
    """Accent in flight + queued accent, then House off: one restore, no more."""
    hass, lights, calls, gate = _snapshot_setup(monkeypatch)
    hass.bus.dispatch(EVENT_WINNER_DECIDED, {})
    await _yield()
    lights._queue_pulse(lights_mod._ACCENT_STREAK, 5.0)  # queued behind it
    await _yield()
    before = len(calls)

    lights.configure(enabled=False, lights_follow=False)
    restores = [c for c in calls[before:] if c[2].get("rgb_color") == [10, 20, 30]]
    assert len(restores) == 1
    after = len(calls)
    for _ in range(20):
        gate.set()
        await _yield()
    assert len(calls) == after  # zero light calls after the single restore
    assert lights._restore_snapshot is None


@pytest.mark.asyncio
async def test_surviving_pulse_never_restores_a_second_time_1522(monkeypatch):
    """A pulse not cancelled by configure() must not write on its way out."""
    hass, lights, calls, gate = _snapshot_setup(monkeypatch)
    hass.bus.dispatch(EVENT_WINNER_DECIDED, {})
    await _yield()
    lights._settings.enabled_override = False  # master off, no configure()
    before = len(calls)
    for _ in range(20):
        gate.set()
        await _yield()
    assert len(calls) == before


@pytest.mark.asyncio
async def test_off_master_blocks_every_light_write_1522(monkeypatch):
    """Winner scene, probe and a direct accent are silent while House is off."""
    hass, lights, calls, _gate = _snapshot_setup(monkeypatch)
    lights.configure(enabled=False, lights_follow=False)
    before = len(calls)
    lights._call("light", "turn_on", {"entity_id": ["light.party"]})
    lights._call("scene", "turn_on", {"entity_id": "scene.x"})
    lights.probe_reveal()
    hass.bus.dispatch(EVENT_WINNER_DECIDED, {})
    await _yield()
    assert len(calls) == before
