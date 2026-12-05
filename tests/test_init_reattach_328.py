"""Tests for the options-flow re-attach path in ``__init__`` (issue #328).

``async_setup_entry`` registers an ``_update_listener`` via
``entry.add_update_listener`` so that toggling the optional HA integrations
(party lights, TTS announcer, lobby music) and the community-pack submit
settings in the options flow takes effect live, without an HA restart. That
listener body (lines ~218-263 of ``custom_components/quizify/__init__``) sat
uncovered because no test ever updated the entry's options after setup.

These drive the real config-entries state machine: setup the entry, then call
``hass.config_entries.async_update_entry`` with new ``options`` — HA fires the
registered update listener — and assert the observable effects:

* the three optional-integration helpers in ``domain_view(hass)`` are *replaced*
  with fresh instances reflecting the new options,
* the new party-lights helper is wired to the new entity ids,
* ``game_state.lobby_music_url`` and the ``ctx`` community-submit fields are
  updated in place,
* the ws handler is re-pointed at the new TTS announcer.

Test-only, no behaviour change. Reuses the harness #313 established. Needs the
real ``homeassistant`` package + the harness; skipped (not errored) when those
aren't installed locally; CI installs them.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("tests.ha_harness").require()

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from tests.ctx_view import domain_view  # noqa: E402
from tests.ha_harness import MockConfigEntry  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.const import (  # noqa: E402
    CONF_COMMUNITY_SUBMIT_SECRET,
    CONF_COMMUNITY_SUBMIT_URL,
    CONF_LOBBY_MUSIC_URL,
    CONF_MEDIA_PLAYER_ENTITY,
    CONF_PARTY_LIGHT_ENTITIES,
    CONF_TTS_ENTITY,
    DEFAULT_COMMUNITY_SUBMIT_URL,
    DOMAIN,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def _stub_frontend_panel():
    """Patch the two frontend panel helpers the integration calls.

    Mirrors the harness in ``test_init_313`` — the ``frontend`` component can't
    be set up under the test harness, and ``__init__`` imports the panel
    helpers inside its setup/unload functions, so patch them at the source.
    """
    panels: dict = {}

    def _register_panel(_hass, *, frontend_url_path, **_kw):
        panels[frontend_url_path] = True

    def _remove_panel(_hass, path):
        if path not in panels:
            raise KeyError(path)
        del panels[path]

    with (
        patch(
            "homeassistant.components.frontend.async_register_built_in_panel",
            side_effect=_register_panel,
        ),
        patch(
            "homeassistant.components.frontend.async_remove_panel",
            side_effect=_remove_panel,
        ),
    ):
        yield panels


@pytest.fixture
async def http_hass(hass: HomeAssistant) -> HomeAssistant:
    """A hass with the HTTP component set up (setup mounts routes on it)."""
    assert await async_setup_component(hass, "http", {"http": {}})
    await hass.async_block_till_done()
    return hass


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    """Set the entry up through the real config-entries state machine.

    Going through ``async_setup`` registers the update listener exactly as it
    would in production, so a later ``async_update_entry`` fires it for real.
    """
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id) is True
    await hass.async_block_till_done()
    return entry


async def test_options_update_reaches_the_live_optional_integrations(
    http_hass: HomeAssistant,
) -> None:
    """Updating the entry options fires ``_update_listener``, and the new
    entities are live on the optional-integration helpers — without an HA
    restart.

    The helpers used to be REPLACED here: torn down, rebuilt from the fresh
    options, re-stashed and re-wired. Since #789 they are long-lived and read
    their config-entry defaults through the shared ``HouseSettings`` the
    listener refreshes, so the assertion that matters is that the same objects
    now see the new options — a rebuild would be the bug, not the mechanism.
    """
    hass = http_hass
    entry = await _setup(hass)
    data = domain_view(hass)

    # Capture the originally-attached helper instances (unconfigured at setup).
    old_pl = data["party_lights"]
    old_tts = data["tts_announcer"]
    old_lm = data["lobby_music"]
    assert old_pl.is_configured is False

    new_lights = ["light.living_room", "light.kitchen"]
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_PARTY_LIGHT_ENTITIES: new_lights,
            CONF_TTS_ENTITY: "tts.google_en",
            CONF_MEDIA_PLAYER_ENTITY: "media_player.living_room",
        },
    )
    await hass.async_block_till_done()

    data = domain_view(hass)
    # Same instances — nothing was rebuilt, so nothing can be left orphaned
    # subscribed to the bus or pointed at by a stale reference.
    assert data["party_lights"] is old_pl
    assert data["tts_announcer"] is old_tts
    assert data["lobby_music"] is old_lm

    # The party-lights helper reflects the freshly-configured entity ids…
    assert data["party_lights"]._entity_ids == new_lights
    assert data["party_lights"].is_configured is True
    # …and the TTS announcer is now fully configured too.
    assert data["tts_announcer"].is_configured is True

    # The ws handler still points at the live announcer.
    assert domain_view(hass)["ws_handler"]._tts_announcer is data["tts_announcer"]
    # The AppContext is where the consumers actually live (#789); hass.data
    # only mirrors it, and the two can no longer drift.
    house = domain_view(hass)["ctx"].house
    assert house.party_lights is data["party_lights"]
    assert house.tts_announcer is data["tts_announcer"]


async def test_options_update_propagates_url_and_community_fields(
    http_hass: HomeAssistant,
) -> None:
    """The listener also pushes the lobby-music URL onto the game state and the
    community-submit settings onto the AppContext in place (no new objects)."""
    hass = http_hass
    entry = await _setup(hass)
    data = domain_view(hass)
    game_state = data["game"]
    ctx = data["ctx"]

    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_LOBBY_MUSIC_URL: "http://example.test/lobby.mp3",
            CONF_COMMUNITY_SUBMIT_URL: "https://worker.example.test/submit",
            CONF_COMMUNITY_SUBMIT_SECRET: "s3cr3t",
        },
    )
    await hass.async_block_till_done()

    # ``ctx`` and ``game`` are mutated in place — same objects, new values.
    assert domain_view(hass)["ctx"] is ctx
    assert domain_view(hass)["game"] is game_state
    assert game_state.lobby_music_url == "http://example.test/lobby.mp3"
    assert ctx.community_submit_url == "https://worker.example.test/submit"
    assert ctx.community_submit_secret == "s3cr3t"


async def test_options_update_clears_fields_when_emptied(
    http_hass: HomeAssistant,
) -> None:
    """Emptying the options again resets the live state back to ``None`` — the
    ``(x or "").strip() or None`` normalisation in the listener is exercised."""
    hass = http_hass
    entry = await _setup(hass)

    # First populate, then clear with whitespace-only values.
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_LOBBY_MUSIC_URL: "http://example.test/lobby.mp3",
            CONF_COMMUNITY_SUBMIT_URL: "https://worker.example.test/submit",
        },
    )
    await hass.async_block_till_done()
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_LOBBY_MUSIC_URL: "   ",
            CONF_COMMUNITY_SUBMIT_URL: "",
        },
    )
    await hass.async_block_till_done()

    data = domain_view(hass)
    assert data["game"].lobby_music_url is None
    # An emptied URL option falls back to the built-in worker (#1127), with no
    # secret — it is an override, not an on/off switch.
    assert data["ctx"].community_submit_url == DEFAULT_COMMUNITY_SUBMIT_URL
    assert data["ctx"].community_submit_secret is None
    # The party-lights helper reads the cleared option and reports unconfigured.
    assert data["party_lights"].is_configured is False


async def test_options_reload_preserves_live_narration_config(
    http_hass: HomeAssistant,
) -> None:
    """An options change mid-game must NOT silently kill narration (#411).

    ``configure()`` (called from the admin start_game payload) flips the master
    switch on and stores per-game entity overrides. Before the fix, the reload
    rebuilt the announcer from the config entry, resetting ``_enabled`` back to
    ``False`` — so narration went silent until the next game. The listener now
    refreshes only the config-entry defaults the announcer reads (#789), so
    there is nothing left that could reset the live narration config.
    """
    hass = http_hass
    entry = await _setup(hass)

    old_tts = domain_view(hass)["tts_announcer"]
    # Simulate a start_game turning narration ON with per-game entity overrides.
    old_tts.configure(
        enabled=True,
        announce_question=True,
        announce_reveal=False,
        announce_standings=True,
        announce_options=False,
        announce_join=True,
        announce_countdown=False,
        tts_entity="tts.game_engine",
        media_player="media_player.party",
    )

    # An unrelated options change (party lights) fires the reload listener.
    hass.config_entries.async_update_entry(
        entry, options={CONF_PARTY_LIGHT_ENTITIES: ["light.den"]}
    )
    await hass.async_block_till_done()

    new_tts = domain_view(hass)["tts_announcer"]
    assert new_tts is old_tts
    # Master switch and per-event toggles survived the reload…
    assert new_tts._enabled is True
    assert new_tts._announce_reveal is False
    assert new_tts._announce_options is False
    assert new_tts._announce_countdown is False
    # …and so did the per-game entity overrides.
    assert new_tts._active_tts_entity == "tts.game_engine"
    assert new_tts._active_media_player == "media_player.party"


async def test_options_reload_resumes_lobby_music_on_attach(
    http_hass: HomeAssistant,
) -> None:
    """LOBBY music must resume after a reload while still in the lobby (#411).

    The state-callback path only reacts to a phase *change*; a freshly-built
    lobby-music instance starts with ``_last_phase=None`` and would never emit a
    start until the phase moved away and back. ``attach()`` now evaluates the
    current phase once, so a reload mid-lobby restarts the music immediately.
    """
    hass = http_hass
    entry = await _setup(hass)

    # Configure a media player + lobby URL; the game sits in LOBBY at setup.
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_MEDIA_PLAYER_ENTITY: "media_player.living_room",
            CONF_LOBBY_MUSIC_URL: "http://example.test/lobby.mp3",
        },
    )
    await hass.async_block_till_done()

    lm = domain_view(hass)["lobby_music"]
    assert lm.is_configured is True
    # The re-attached instance evaluated the LOBBY phase on attach and started.
    assert lm._playing is True


async def test_fresh_install_uses_the_default_worker(http_hass: HomeAssistant) -> None:
    """#1127: with no options at all, pack requests point at the built-in
    worker, so the feature is on out of the box — and no secret travels."""
    hass = http_hass
    await _setup(hass)
    ctx = domain_view(hass)["ctx"]
    assert ctx.community_submit_url == DEFAULT_COMMUNITY_SUBMIT_URL
    assert ctx.community_submit_secret is None


async def test_secret_never_goes_to_the_default_worker(
    http_hass: HomeAssistant,
) -> None:
    """#1127: a secret left behind after clearing the URL belongs to the host's
    own worker; it must not be sent to the maintainer's."""
    hass = http_hass
    entry = await _setup(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_COMMUNITY_SUBMIT_URL: "",
            CONF_COMMUNITY_SUBMIT_SECRET: "s3cr3t",
        },
    )
    await hass.async_block_till_done()
    ctx = domain_view(hass)["ctx"]
    assert ctx.community_submit_url == DEFAULT_COMMUNITY_SUBMIT_URL
    assert ctx.community_submit_secret is None
