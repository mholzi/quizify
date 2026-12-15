"""Party Lights integration for Quizify.

Subscribes to ``QuizifyGameState`` state callbacks and pushes a colour
preset to a configured set of HA light entities each time the game
phase changes — the room glows coral while a question is live, sage
on reveal, sun on the finale. Off when the game returns to lobby.

On top of that phase-driven *ambient* glow, the lights also react to the
``quizify_*`` HA bus events (the #366 event backbone) with momentary
"accent" effects — Variant B "Game Show" choreography (#494 Phase 2). A
question appearing bumps the coral; a reveal flashes green (crowd got it)
or amber (they missed); a streak double-pulses; the winner triggers a
victory sweep. Every accent is transient and RESTORES to the current phase
baseline afterwards, so the ambient recipe stays the single source of the
resting colour — accents only layer on top.

Colours come straight from DESIGN.md (Soft Parlor palette) so the
lights match the on-screen accent. Brightness/transition are
intentionally subtle — single gentle pulses, no strobing, every accent
well under ~1.5s. This is a cozy family-board-game party, not a club.

The service no-ops cleanly when:
- no light entities are configured
- the runtime has no HA instance (standalone dev server)
- the configured light entity is unavailable
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING

from .game.state import GamePhase, QuizifyGameState
from .game_events import (
    EVENT_ANSWER_REVEALED,
    EVENT_QUESTION_SHOWN,
    EVENT_STREAK_MILESTONE,
    EVENT_TIME_RUNNING_OUT,
    EVENT_WINNER_DECIDED,
)
from .ha_service import fire_and_forget_service, hass_callback
from .house_settings import HouseSettings, clean_entity_ids, clean_str
from .phase_feed import PhaseFeed, PhaseSubscription

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import Event, HomeAssistant


# Per-phase light recipe. Colours are RGB triples matching DESIGN.md.
# brightness_pct is 0-100; transition is seconds. None for ``state`` =
# leave the light alone (used in PAUSED so the room doesn't flicker
# when the host steps away).
#
# The three "a question is live" / "a result is up" recipes are named, because
# the detour modes reuse them rather than inventing a look of their own (#708):
# the chair's question IS a question and its settlement IS a reveal, so the
# room should say the same thing it says in an ordinary round. Only the two
# moments a normal round has no equivalent for — an auction and the fast round
# — get a colour of their own.
_RECIPE_QUESTION: dict[str, object] = {
    "rgb_color": [232, 138, 127],  # coral #E88A7F — primary accent, "go!"
    "brightness_pct": 70,
    "transition": 0.5,
}
_RECIPE_REVEAL: dict[str, object] = {
    "rgb_color": [127, 168, 151],  # sage #7FA897 — calm, "result"
    "brightness_pct": 60,
    "transition": 1.0,
}
_RECIPE_LOBBY: dict[str, object] = {
    "rgb_color": [232, 196, 127],  # sun #E8C47F — warm anticipation
    "brightness_pct": 40,
    "transition": 1.5,
}

# The auction (#616): amber, low and slow. Sealed bids are the one moment of
# the evening where nothing is happening on screen and everyone is deciding in
# private, so the room drops rather than pushes.
_RECIPE_AUCTION: dict[str, object] = {
    "rgb_color": [235, 175, 95],  # amber — the same one the "missed" accent uses
    "brightness_pct": 35,
    "transition": 1.5,
}

# The betting window (#656): sun, held back. Same anticipation as the lobby,
# one notch brighter, because the money is already on the table.
_RECIPE_WAGER: dict[str, object] = {
    "rgb_color": [232, 196, 127],  # sun — "place your bets"
    "brightness_pct": 50,
    "transition": 1.2,
}

# Lightning (#42): the question coral, driven hard and snapped into place
# instead of faded. Five questions in seventy-five seconds get no per-question
# accent — the mode is the beat.
_RECIPE_LIGHTNING: dict[str, object] = {
    "rgb_color": [232, 138, 127],  # coral, at full tilt
    "brightness_pct": 90,
    "transition": 0.2,
}

_PHASE_LIGHT_RECIPES: dict[GamePhase, dict[str, object] | None] = {
    GamePhase.LOBBY: _RECIPE_LOBBY,
    GamePhase.QUESTION_ACTIVE: _RECIPE_QUESTION,
    GamePhase.ANSWER_REVEAL: _RECIPE_REVEAL,
    GamePhase.FINALE: {
        "rgb_color": [232, 196, 127],  # sun — celebration
        "brightness_pct": 90,
        "transition": 2.0,
    },
    # --- the detours (#708) ---------------------------------------------
    # Without these the lookup below returned None and the room simply froze on
    # whatever colour the previous phase had left it — for the whole auction,
    # the whole betting window and the whole lightning round.
    GamePhase.WAGER_ACTIVE: _RECIPE_WAGER,
    GamePhase.HOT_SEAT_AUCTION: _RECIPE_AUCTION,
    # The chair answers a question and then gets a result: the same two looks
    # the normal round uses, deliberately not a third and fourth.
    GamePhase.HOT_SEAT: _RECIPE_QUESTION,
    GamePhase.HOT_SEAT_REVEAL: _RECIPE_REVEAL,
    GamePhase.LIGHTNING: _RECIPE_LIGHTNING,
    GamePhase.LIGHTNING_RECAP: _RECIPE_REVEAL,
    # PAUSED: leave the room as-is. Restoring on resume would surprise.
    GamePhase.PAUSED: None,
}


# --- Accent choreography (Variant B "Game Show", #494 Phase 2) ----------------
# Momentary effects layered on top of the ambient phase glow. Each accent is a
# short list of pulse steps: (command, hold_seconds). ``command`` is either a
# ``light.turn_on`` payload (rgb/brightness/transition, entity_id is added at
# call time) or the ``_BASELINE`` sentinel, which re-applies the current phase
# recipe so the room settles back to its resting colour. ``hold_seconds`` is how
# long to wait before the next step (asyncio.sleep). Total accent stays < ~1.5s;
# single gentle pulses only — no strobing (physical bulbs, no reduced-motion).
_BASELINE = "baseline"

# question_shown: brief brightness bump on the *current* coral (no colour set →
# keeps whatever the QUESTION_ACTIVE recipe is showing), then settle back.
_ACCENT_QUESTION_SHOWN: list[tuple[object, float]] = [
    ({"brightness_pct": 88, "transition": 0.2}, 0.5),
    (_BASELINE, 0.0),
]

# time_running_out (#280): a faster "breathing" brightness pulse for the final
# seconds of a round. Brightness ONLY (no rgb) so it breathes on whatever colour
# the live phase recipe is showing, then settles to _BASELINE. Two quick
# down/up beats — shorter holds than the other accents to read as urgency —
# kept subtle (no strobing) and well under ~2s total.
_COUNTDOWN_DOWN: dict[str, object] = {"brightness_pct": 45, "transition": 0.15}
_COUNTDOWN_UP: dict[str, object] = {"brightness_pct": 85, "transition": 0.15}
_ACCENT_COUNTDOWN: list[tuple[object, float]] = [
    (_COUNTDOWN_DOWN, 0.25),
    (_COUNTDOWN_UP, 0.25),
    (_COUNTDOWN_DOWN, 0.25),
    (_COUNTDOWN_UP, 0.25),
    (_BASELINE, 0.0),
]

# answer_revealed reactions — one pulse, then restore. Green when the crowd
# mostly got it, amber when they mostly missed.
_ACCENT_REVEAL_GREEN: list[tuple[object, float]] = [
    ({"rgb_color": [120, 200, 140], "brightness_pct": 85, "transition": 0.3}, 0.5),
    (_BASELINE, 0.0),
]
_ACCENT_REVEAL_AMBER: list[tuple[object, float]] = [
    ({"rgb_color": [235, 175, 95], "brightness_pct": 85, "transition": 0.3}, 0.5),
    (_BASELINE, 0.0),
]

# streak_milestone: double-pulse bright coral — up, baseline, up, settle.
_STREAK_UP: dict[str, object] = {
    "rgb_color": [255, 150, 120],
    "brightness_pct": 92,
    "transition": 0.15,
}
_ACCENT_STREAK: list[tuple[object, float]] = [
    (_STREAK_UP, 0.2),
    (_BASELINE, 0.25),
    (_STREAK_UP, 0.2),
    (_BASELINE, 0.0),
]

# Since #1185 the milestone fires with the reveal, a hair after the green or
# amber flash. Started on its own it would cancel that flash before it showed,
# so it queues behind it and starts this long after the reveal began: first
# the verdict, then the streak.
_STREAK_AFTER_REVEAL_S = 1.2
# How long after a reveal a milestone still belongs to it.
_REVEAL_MOMENT_S = 3.0

# winner_decided: victory sweep in sun — 3-beat up/down/up/down/up, then settle
# to a steady 90% sun. Settles to an explicit sun 90% rather than the phase
# baseline because it fires alongside the FINALE transition, whose recipe is
# also sun 90% — settling explicitly keeps the two in agreement.
_WINNER_UP: dict[str, object] = {
    "rgb_color": [232, 196, 127],
    "brightness_pct": 100,
    "transition": 0.15,
}
_WINNER_DOWN: dict[str, object] = {
    "rgb_color": [232, 196, 127],
    "brightness_pct": 55,
    "transition": 0.15,
}
_WINNER_SETTLE: dict[str, object] = {
    "rgb_color": [232, 196, 127],
    "brightness_pct": 90,
    "transition": 0.3,
}
_ACCENT_WINNER: list[tuple[object, float]] = [
    (_WINNER_UP, 0.2),
    (_WINNER_DOWN, 0.2),
    (_WINNER_UP, 0.2),
    (_WINNER_DOWN, 0.2),
    (_WINNER_UP, 0.2),
    (_WINNER_SETTLE, 0.0),
]

# NOTE: there is deliberately NO finale_started accent. The FINALE phase recipe
# already drives the room to sun 90% at the same instant quizify_finale_started
# fires; a competing accent build would race the ambient transition. The winner
# sweep (above) is the finale's celebration instead.


# Kept as a module-local alias: the cleaning rule now lives with the config-entry
# defaults it normalises (:mod:`house_settings`), but this name is referenced from
# the domain-allowlist notes in the WS layer and the #724 tests.
_clean_entity_ids = clean_entity_ids


class QuizifyPartyLights:
    """Pushes phase-based light presets to HA light entities."""

    def __init__(
        self,
        hass: HomeAssistant | None,
        game_state: QuizifyGameState,
        entity_ids: list[str] | None = None,
        finale_scene: str | None = None,
        enabled: bool = True,
        settings: HouseSettings | None = None,
        phases: PhaseFeed | None = None,
    ) -> None:
        """Build the light choreography.

        ``settings`` is the shared :class:`HouseSettings` the integration builds
        once per config entry (#789); the lights read the configured entities,
        finale scene and house master through it, so an options reload updates
        them in place instead of rebuilding this object. The ``entity_ids`` /
        ``finale_scene`` / ``enabled`` arguments are the standalone form used by
        the dev server and the unit tests — they seed a private settings object
        that behaves identically. Passing both ignores the loose arguments.
        """
        self._hass = hass
        # Config-entry values (entities, the optional #280 finale scene, the
        # CONF_HOUSE_EVENTS_ENABLED master) are read lazily off this object.
        self._settings = settings or HouseSettings(
            house_enabled=bool(enabled),
            light_entities=clean_entity_ids(entity_ids),
            finale_scene=clean_str(finale_scene),
        )
        self._game = game_state
        # Phase transitions arrive from the shared feed (#1347). What is kept
        # here is the phase the room's ambient colour was last applied for:
        # the accents settle back onto it, and None means "no baseline".
        self._phases = phases if phases is not None else PhaseFeed(game_state)
        self._phase_sub: PhaseSubscription | None = None
        self._last_phase: GamePhase | None = None
        # Accent choreography (#494). Unsub handles for the four bus listeners
        # and the single in-flight multi-step pulse task (cancel-safe: only one
        # accent runs at a time — a new accent cancels the old).
        self._event_unsubs: list[Callable[[], None]] = []
        self._pulse_task: asyncio.Task | None = None
        # The reveal moment (#1185): when the last reveal flash began, and
        # whether a streak already pulsed in it — one streak accent per reveal,
        # however many players hit a milestone.
        self._reveal_at: float | None = None
        self._reveal_streaked = False
        # When the running accent started, so a streak can line up behind it.
        self._pulse_started: float | None = None
        # Pre-accent state of each light, kept while no phase baseline applies
        # (#1220) so the settle step can put the room back as the host had it.
        self._restore_snapshot: dict[str, dict[str, object]] | None = None
        # True only while configure() does the single House-off restore (#1522).
        self._allow_off_write = False

        # --- "House Plays Along" runtime config (#494 Phase 4) ---------------
        # The master switch for the EVENT-DRIVEN ACCENTS lives on the shared
        # settings object in two layers (the config-entry value plus the admin
        # panel's tri-state override) so a host toggling
        # CONF_HOUSE_EVENTS_ENABLED in the options UI takes effect immediately
        # on a never-panelled install, while a panel-set master survives an
        # unrelated options change (#411). See
        # :attr:`HouseSettings.master_enabled
        # <custom_components.quizify.house_settings.HouseSettings.master_enabled>`.
        #
        # Per-accent toggles, all default ON so flipping the master on gives the
        # full choreography out of the box (the TTS posture, #281).
        self._light_question: bool = True
        self._light_countdown: bool = True
        self._light_reveal: bool = True
        self._light_streak: bool = True
        self._light_winner: bool = True
        # Whether the winner sweep also activates the configured finale scene.
        self._winner_scene: bool = True
        # Per-game entity overrides from the admin panel. ``None`` → fall back to
        # the construction-time config-entry values. Stored normalized (empty
        # list / empty string → None) so a blank override never masks the
        # fallback — mirrors ``tts.QuizifyTTSAnnouncer._active_tts_entity``.
        self._entity_ids_override: list[str] | None = None
        self._finale_scene_override: str | None = None

    # ------------------------------------------------------------------
    # Per-game configuration (#494 Phase 4 — the "House Plays Along" panel)
    # ------------------------------------------------------------------

    def configure(
        self,
        *,
        enabled: bool,
        light_question: bool = True,
        light_countdown: bool = True,
        light_reveal: bool = True,
        light_streak: bool = True,
        light_winner: bool = True,
        winner_scene: bool = True,
        light_entities: list[str] | None = None,
        winner_scene_entity: str | None = None,
        lights_follow: bool = True,
    ) -> None:
        """Apply the admin panel's house-lights settings (#494 P4).

        The master gates the accents AND the phase-driven resting colour
        (#1185: off means off); the resting colour has a switch of its own on
        top, ``lights_follow`` ("lights follow the game"). The per-accent
        toggles leave the resting colour alone — turning the accents off should
        calm the room, not leave it dark mid-question.

        ``light_entities`` / ``winner_scene_entity`` are the panel's entity
        pickers. Non-empty → they win for this game; empty/``None`` → fall back
        to the config-entry values. Re-runs ``attach_events`` so an override that
        makes the integration configured for the first time (no lights in the
        options flow, lights picked in the panel) still gets its accent
        listeners.
        """
        # The master is the one panel value shared with the SFX player and the
        # event emitter, so it is written to the shared settings (#789).
        self._settings.enabled_override = bool(enabled)
        self._settings.lights_follow = bool(lights_follow)
        self._light_question = bool(light_question)
        self._light_countdown = bool(light_countdown)
        self._light_reveal = bool(light_reveal)
        self._light_streak = bool(light_streak)
        self._light_winner = bool(light_winner)
        self._winner_scene = bool(winner_scene)
        if not self._settings.master_enabled:
            # House off (#1509): an accent started while it was on must not
            # keep walking its steps after the reset.
            self._cancel_pulse()
            # The ONE reset to the pre-accent look (#1515, #1522); nothing else
            # writes to the lights until the master is switched on again.
            self._restore_snapshot_state(allow_off=True)
            self._restore_snapshot = None
        self._entity_ids_override = _clean_entity_ids(light_entities) or None
        self._finale_scene_override = clean_str(winner_scene_entity)
        # Idempotent; a no-op when already attached or still unconfigured.
        self.attach_events()

    # ------------------------------------------------------------------
    # Entity resolution — override wins, else the config-entry value
    # ------------------------------------------------------------------
    #
    # There is deliberately no export/restore_runtime_config pair any more
    # (#789). It existed only because an options reload tore this object down
    # and built a new one from the fresh config entry; the settings object is
    # now updated in place, this instance outlives the reload, and every panel
    # override below survives simply by not being touched.

    @property
    def _entity_ids(self) -> list[str]:
        """The config-entry light entities, read live off the settings."""
        return self._settings.light_entities

    @property
    def _finale_scene(self) -> str | None:
        """The config-entry finale scene (#280), read live off the settings."""
        return self._settings.finale_scene

    @property
    def _active_entity_ids(self) -> list[str]:
        """Panel override if set, else the config-entry lights."""
        return self._entity_ids_override or self._entity_ids

    @property
    def _active_finale_scene(self) -> str | None:
        """Panel override if set, else the config-entry finale scene."""
        return self._finale_scene_override or self._finale_scene

    @property
    def is_configured(self) -> bool:
        # Deliberately NOT gated on the master: the master is checked where
        # the light is driven (accents, and the resting colour since #1185),
        # so flipping it back on mid-game needs no re-attach.
        return self._hass is not None and bool(self._active_entity_ids)

    def attach(self) -> None:
        self._phase_sub = self._phases.subscribe(self._on_phase)

    def refresh_from_settings(self) -> None:
        """Re-sync after the config entry's options changed (#789).

        The old reload path rebuilt this object, which had two side effects
        worth keeping now that it does not: a fresh instance started with
        ``_last_phase = None``, so the next state change re-applied the ambient
        recipe and re-synced the bulbs; and it ran ``attach_events()``, which is
        what arms the accent listeners for a host who just configured their
        first light entity. Both are reproduced here, and both are idempotent.
        """
        self._last_phase = None
        if self._phase_sub is not None:
            self._phase_sub.resync()
        self.attach_events()

    def attach_events(self) -> None:
        """Subscribe to the ``quizify_*`` bus events for accent choreography.

        Registers the accent listeners (#494 Phase 2 + the #280 countdown pulse).
        Idempotent, and a no-op unless configured (needs a hass bus + at least
        one entity). The emitter (#366) only fires these when the host has opted
        into house events, so an off toggle means the listeners simply never
        trigger.
        """
        if not self.is_configured or self._event_unsubs:
            return
        hass = self._hass
        if hass is None:  # narrow for type-checkers; is_configured already guards
            return
        self._event_unsubs = [
            hass.bus.async_listen(EVENT_QUESTION_SHOWN, self._on_question_shown),
            hass.bus.async_listen(
                EVENT_TIME_RUNNING_OUT, self._on_time_running_out
            ),
            hass.bus.async_listen(EVENT_ANSWER_REVEALED, self._on_answer_revealed),
            hass.bus.async_listen(EVENT_STREAK_MILESTONE, self._on_streak_milestone),
            hass.bus.async_listen(EVENT_WINNER_DECIDED, self._on_winner_decided),
        ]

    def detach(self) -> None:
        if self._phase_sub is not None:
            self._phase_sub.close()
            self._phase_sub = None
        # Tear down accent choreography: drop the bus listeners and cancel any
        # in-flight pulse so the reload path (which already calls detach()) or an
        # unload leaves nothing dangling.
        for unsub in self._event_unsubs:
            # Never let an unsub failure escape the reload/unload path.
            with contextlib.suppress(Exception):
                unsub()
        self._event_unsubs = []
        self._cancel_pulse()
        self._restore_snapshot = None

    @property
    def _base_colour_on(self) -> bool:
        """Off means off (#1185): the resting colour follows the game only
        while the house master is on AND "lights follow the game" is on.

        It used to depend on nothing but configured lights, so "house off" and
        "events only" still recoloured the room about thirty times a game.
        """
        return self._settings.master_enabled and self._settings.lights_follow

    def _on_state_changed(self) -> None:
        """Re-read the game's phase (a state callback fired)."""
        self._phases.notify(self._on_phase)

    def _on_phase(self, prev: GamePhase | None, phase: GamePhase) -> None:
        if not self.is_configured:
            if self._phase_sub is not None:
                self._phase_sub.resync()
            return
        if not self._base_colour_on:
            # Leave the lights as they are, and re-sync on the next change
            # once the switch is back on.
            self._last_phase = None
            if self._phase_sub is not None:
                self._phase_sub.resync()
            return
        self._last_phase = phase

        recipe = _PHASE_LIGHT_RECIPES.get(phase)
        if recipe is None:
            return

        hass = self._hass
        if hass is None:
            return

        # Game went LOBBY → LOBBY-via-reset? Turn the lights off so the
        # party glow doesn't linger after a session ends. Done by special-
        # casing LOBBY when the round just rolled back to 0 (i.e. came
        # from FINALE/reset, not a fresh boot).
        if (
            phase == GamePhase.LOBBY
            and self._game.round == 0
            and self._game.game_id is None
        ):
            self._call("light", "turn_off", {
                "entity_id": self._active_entity_ids,
                "transition": 1.5,
            })
            return

        data: dict[str, object] = {"entity_id": self._active_entity_ids, **recipe}
        self._call("light", "turn_on", data)

    def _call(self, domain: str, service: str, data: dict[str, object]) -> None:
        if not (self._settings.master_enabled or self._allow_off_write):
            # Off means off (#1152/#1185/#1522): the one House-off restore in
            # configure() is the only write allowed while the master is off.
            return
        ceiling = self._settings.max_brightness_pct
        level = data.get("brightness_pct")
        if ceiling is not None and isinstance(level, (int, float)):
            # "Quiet evening" (#1185): no light above the ceiling.
            data = {**data, "brightness_pct": min(level, ceiling)}
        fire_and_forget_service(
            self._hass,
            domain,
            service,
            data,
            f"Party lights {domain}.{service} (entities={self._active_entity_ids})",
        )

    # ------------------------------------------------------------------
    # Accent choreography (#494 Phase 2) — bus-event handlers
    # ------------------------------------------------------------------

    @hass_callback
    def _on_question_shown(self, event: Event) -> None:  # noqa: ARG002
        """Brightness bump on the live coral when a question appears."""
        if not (self._settings.master_enabled and self._light_question):
            return
        self._start_pulse(_ACCENT_QUESTION_SHOWN)

    @hass_callback
    def _on_time_running_out(self, event: Event) -> None:  # noqa: ARG002
        """Faster breathing brightness pulse in the final seconds of a round.

        Brightness-only, so it breathes on whatever colour the live phase is
        showing, then settles back to the baseline (#280).
        """
        if not (self._settings.master_enabled and self._light_countdown):
            return
        self._start_pulse(_ACCENT_COUNTDOWN)

    @hass_callback
    def _on_answer_revealed(self, event: Event) -> None:
        """Green when the crowd mostly nailed it, amber when they mostly missed.

        Guards ``total_players == 0`` (no div-by-zero) → treated as the minority
        case (amber). A strict majority (> half) flips it green.
        """
        self._reveal_at = time.monotonic()
        self._reveal_streaked = False
        if not (self._settings.master_enabled and self._light_reveal):
            return
        data = event.data or {}
        correct = data.get("correct_count") or 0
        total = data.get("total_players") or 0
        majority = total > 0 and correct > total / 2
        self._start_pulse(_ACCENT_REVEAL_GREEN if majority else _ACCENT_REVEAL_AMBER)

    @hass_callback
    def _on_streak_milestone(self, event: Event) -> None:  # noqa: ARG002
        """Double-pulse bright coral to celebrate a hot streak.

        Once per reveal, and queued behind the reveal flash (#1185): green or
        amber first, the double pulse 1.2 s after the reveal began.
        """
        if not (self._settings.master_enabled and self._light_streak):
            return
        in_reveal = (
            self._reveal_at is not None
            and time.monotonic() - self._reveal_at < _REVEAL_MOMENT_S
        )
        if not in_reveal:
            self._start_pulse(_ACCENT_STREAK)
            return
        if self._reveal_streaked:
            return
        self._reveal_streaked = True
        self._queue_pulse(_ACCENT_STREAK, _STREAK_AFTER_REVEAL_S)

    @hass_callback
    def _on_winner_decided(self, event: Event) -> None:  # noqa: ARG002
        """Victory sweep in sun, settling to a steady celebratory glow.

        When the host has configured a finale scene (#280), also fire it
        alongside the sweep so a whole-room "victory" look layers on top of the
        party lights. No-op when no scene is set.

        The sweep and the scene have SEPARATE toggles (``light_winner`` /
        ``winner_scene``): the panel lets a host keep their own hand-built
        victory scene while switching Quizify's own bulb sweep off, and vice
        versa. Both still sit under the master.
        """
        if not self._settings.master_enabled:
            return
        if self._light_winner:
            self._start_pulse(_ACCENT_WINNER)
        self._activate_finale_scene()

    def probe_reveal(self) -> None:
        """The setup's probe (#1185): the green reveal flash, then the
        streak double pulse behind it — exactly a reveal with a streak."""
        if not (self._settings.master_enabled and self._light_reveal):
            return
        self._reveal_at = time.monotonic()
        self._reveal_streaked = True
        self._start_pulse(_ACCENT_REVEAL_GREEN)
        if self._light_streak:
            self._queue_pulse(_ACCENT_STREAK, _STREAK_AFTER_REVEAL_S)

    def _activate_finale_scene(self) -> None:
        """Turn on the configured finale scene, if any (#280).

        Fire-and-forget via ``scene.turn_on`` through the same ``_call`` path the
        light services use. No-op when no scene is configured, when the panel's
        ``winner_scene`` toggle is off, or when the integration isn't configured
        (no hass / no lights), so a bare install never touches an unset scene.
        """
        if not (self._settings.master_enabled and self._winner_scene):
            return
        scene = self._active_finale_scene
        if scene is None or not self.is_configured:
            return
        self._call("scene", "turn_on", {"entity_id": scene})

    # ------------------------------------------------------------------
    # Accent choreography — pulse scheduling
    # ------------------------------------------------------------------

    def _apply_phase_baseline(self) -> None:
        """Re-apply the current phase's ambient recipe (no-op if None).

        The restore target for every accent: after a momentary effect the room
        settles back onto the phase-driven glow, so the ambient recipe stays the
        single owner of the resting colour.
        """
        phase = self._last_phase
        if phase is None:
            # No phase baseline (master on, "lights follow" off, #1220): put
            # each light back the way it was before the accent.
            self._restore_snapshot_state()
            return
        self._restore_snapshot = None
        recipe = _PHASE_LIGHT_RECIPES.get(phase)
        if recipe is None:
            return
        self._call(
            "light", "turn_on", {"entity_id": self._active_entity_ids, **recipe}
        )

    def _take_snapshot(self) -> None:
        """Remember each light's state before the first accent step (#1220).

        Only while no phase baseline applies, and only once per accent run: a
        cancelled accent leaves its snapshot in place so the next one does not
        record the flash as the "original" state.
        """
        if self._last_phase is not None or self._restore_snapshot is not None:
            return
        hass = self._hass
        if hass is None:
            return
        snapshot: dict[str, dict[str, object]] = {}
        for entity_id in self._active_entity_ids:
            state = hass.states.get(entity_id)
            if state is None or state.state in ("unavailable", "unknown"):
                continue
            attrs: dict[str, object] = dict(state.attributes or {})
            entry: dict[str, object] = {"on": state.state == "on"}
            brightness = attrs.get("brightness")
            if isinstance(brightness, (int, float)):
                entry["brightness_pct"] = max(1, round(brightness * 100 / 255))
            rgb = attrs.get("rgb_color")
            kelvin = attrs.get("color_temp_kelvin")
            mode = attrs.get("color_mode")
            if mode in ("color_temp",) and isinstance(kelvin, (int, float)):
                entry["color_temp_kelvin"] = int(kelvin)
            elif isinstance(rgb, (list, tuple)) and len(rgb) == 3:
                entry["rgb_color"] = [int(c) for c in rgb]
            elif isinstance(kelvin, (int, float)):
                entry["color_temp_kelvin"] = int(kelvin)
            snapshot[entity_id] = entry
        self._restore_snapshot = snapshot

    def _restore_snapshot_state(self, *, allow_off: bool = False) -> None:
        """Put the lights back as snapshotted (#1220); the ceiling still caps.

        The snapshot is kept: a multi-beat accent (streak double pulse) settles
        more than once and every settle must restore (#1233). ``_run_pulse``
        drops it once the accent finishes.
        """
        snapshot = self._restore_snapshot
        if not snapshot:
            return
        self._allow_off_write = allow_off
        try:
            for entity_id, entry in snapshot.items():
                if not entry.get("on"):
                    self._call_for(entity_id, "turn_off", {"transition": 0.4})
                    continue
                data = {k: v for k, v in entry.items() if k != "on"}
                self._call_for(entity_id, "turn_on", {**data, "transition": 0.4})
        finally:
            self._allow_off_write = False

    def _call_for(self, entity_id: str, service: str, data: dict[str, object]) -> None:
        self._call("light", service, {"entity_id": [entity_id], **data})

    def _start_pulse(self, steps: list[tuple[object, float]]) -> None:
        """Kick off a multi-step accent as a cancel-safe background task.

        Cancels any in-flight accent first (no stacking), then schedules the new
        one. No-op unless configured. Gated so an off/unconfigured integration
        never touches the lights.
        """
        if not self.is_configured:
            return
        hass = self._hass
        if hass is None:  # narrow for type-checkers; is_configured already guards
            return
        self._cancel_pulse()
        self._pulse_started = time.monotonic()
        self._pulse_task = hass.async_create_task(self._run_pulse(steps))

    def _queue_pulse(self, steps: list[tuple[object, float]], offset: float) -> None:
        """Run ``steps`` once the running accent is done, ``offset`` seconds
        after it started (#1185). With nothing running, start right away."""
        if not self.is_configured:
            return
        hass = self._hass
        if hass is None:
            return
        previous = self._pulse_task
        if previous is None or previous.done():
            self._start_pulse(steps)
            return
        started = self._pulse_started or time.monotonic()

        async def _after() -> None:
            try:
                await previous
            except asyncio.CancelledError:
                # Cancelling this task must not leave ``previous`` running (#1522).
                previous.cancel()
                return
            wait = offset - (time.monotonic() - started)
            if wait > 0:
                await asyncio.sleep(wait)
            if not self._settings.master_enabled:
                return
            await self._run_pulse(steps)

        self._pulse_task = hass.async_create_task(_after())

    def _cancel_pulse(self) -> None:
        """Cancel any pending accent pulse (re-entrant, safe if none running)."""
        if self._pulse_task is not None and not self._pulse_task.done():
            self._pulse_task.cancel()
        self._pulse_task = None

    async def _run_pulse(self, steps: list[tuple[object, float]]) -> None:
        """Walk the accent steps, sleeping between each.

        Each step is ``(command, hold_seconds)``; ``command`` is either a
        ``light.turn_on`` payload or ``_BASELINE`` (restore the phase recipe).
        A cancel (a newer accent, or detach) unwinds cleanly — the
        ``CancelledError`` is swallowed so it never leaks onto the loop.
        """
        try:
            self._take_snapshot()
            for command, hold in steps:
                if not self._settings.master_enabled:
                    # House switched off mid-accent (#1509): just stop. The one
                    # restore is configure()'s (#1515); a second one here wrote
                    # to the lights after the reset (#1522).
                    break
                if command == _BASELINE:
                    self._apply_phase_baseline()
                elif isinstance(command, dict):
                    self._call(
                        "light",
                        "turn_on",
                        {"entity_id": self._active_entity_ids, **command},
                    )
                if hold:
                    await asyncio.sleep(hold)
            # Accent finished: the room is back, forget the snapshot (#1233).
            # A cancelled accent skips this so the next one keeps the original.
            self._restore_snapshot = None
        except asyncio.CancelledError:
            # Normal path: a newer accent or detach cancelled us. Stay quiet.
            pass
