"""Quizify's Home Assistant services (#367, #743, #744, #789).

A safe subset of the admin game controls, exposed as HA services so hosts can
drive the game from Assist voice ("Hey Nabu, start the quiz"), a Zigbee remote,
a dashboard button or an automation — instead of only the admin WebSocket UI.
Each delegates to the SAME socket-independent core the admin WS handler uses
(the ``admin_action_*`` methods), so there is one implementation and the
broadcast that refreshes entities + connected clients always fires.

These handlers used to be seven nested closures inside ``async_setup_entry``
(#789). They close over nothing but ``hass``, which is what let them move out
whole; the entry-scoped state they need is looked up per call, which is also
what makes the "Quizify is not set up" guard below possible at all.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .const import (
    DOMAIN,
    MAX_NUM_ROUNDS,
    MAX_TIMER_DURATION,
    MIN_NUM_ROUNDS,
    MIN_TIMER_DURATION,
)
from .game.powerup_controller import grant_powerup
from .game.powerups import PowerUpType

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

    from .game.state import QuizifyGameState
    from .server.context import AppContext
    from .server.websocket import QuizifyWebSocketHandler

# Home Assistant 2026.9 moved its schema layer from voluptuous to probatio and
# types its APIs (``async_show_form``, ``services.async_register``) accordingly.
# probatio is a drop-in with the same public API, and core aliases
# ``import voluptuous`` to it at startup, so this changes nothing at runtime —
# it names the library the installed core actually uses, which is what mypy
# checks against. Older cores do not ship probatio and keep voluptuous.
try:
    import probatio as vol
except ImportError:  # Home Assistant before 2026.9
    import voluptuous as vol  # type: ignore[no-redef]

_LOGGER = logging.getLogger(__name__)

#: Everything ``quizify.start_game`` accepts (#744). Every field is optional —
#: the service with no data at all still starts a game, it just starts the one
#: the host last configured instead of a hard-coded default one.
START_GAME_SCHEMA = vol.Schema(
    {
        vol.Optional("preset"): cv.string,
        # A single pack slug, a list of them, or the literal "mixed" to clear
        # the pack selection. The admin UI sends exactly these three shapes.
        vol.Optional("category"): vol.Any(cv.string, [cv.string]),
        vol.Optional("difficulty"): cv.string,
        vol.Optional("num_rounds"): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_NUM_ROUNDS, max=MAX_NUM_ROUNDS)
        ),
        vol.Optional("language"): cv.string,
        vol.Optional("timer_duration"): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_TIMER_DURATION, max=MAX_TIMER_DURATION)
        ),
    }
)


#: ``quizify.grant_powerup`` (#1627): only the two power-ups that need a target.
GRANT_POWERUP_SCHEMA = vol.Schema(
    {
        vol.Required("player"): cv.string,
        vol.Required("type"): vol.In(
            [PowerUpType.FREEZE.value, PowerUpType.STEAL.value]
        ),
    }
)


def _require_runtime(
    hass: HomeAssistant,
) -> tuple[QuizifyWebSocketHandler, QuizifyGameState]:
    """Return (ws_handler, game_state) or raise if setup isn't complete.

    Guards against a raw ``KeyError`` when a service fires before/without a
    loaded config entry (e.g. during teardown): the host sees a clear message
    in the HA UI / voice response instead of an opaque crash.
    """
    ctx = _live_ctx(hass)
    if ctx is None:
        raise ServiceValidationError(
            "Quizify is not set up. Add the Quizify integration first."
        )
    handler = getattr(ctx, "ws_handler", None)
    game = getattr(ctx, "game", None)
    if handler is None or game is None:
        raise ServiceValidationError("Quizify is not ready yet. Try again in a moment.")
    return handler, game


def _live_ctx(hass: HomeAssistant) -> AppContext | None:
    """The loaded entry's AppContext, or ``None`` while Quizify is unloaded.

    Read off the :class:`~.server.context.CtxHolder` on the HTTP app (#1342),
    the one cell setup fills and unload clears.
    """
    from .server.context import resolve_ctx  # noqa: PLC0415

    http = getattr(hass, "http", None)
    return resolve_ctx(http.app) if http is not None else None


async def _resolve_preset(hass: HomeAssistant, name: str) -> dict[str, Any]:
    """Look a saved preset up by name (case-insensitive) — #744.

    Saved presets (:mod:`server.preset_store`) were reachable only from the
    admin UI, so "start my Friday setup" by voice was impossible. Matching is on
    the host-visible NAME rather than the generated id, because the name is the
    only part of a preset a voice sentence or a dashboard button can carry.

    Raises :class:`ServiceValidationError` naming the presets that do exist, so
    a typo is self-correcting instead of silently starting the wrong game.
    """
    from .server.views import get_preset_store  # noqa: PLC0415

    presets = await get_preset_store(hass.http.app).list()
    wanted = name.strip().casefold()
    for preset in presets:
        if str(preset.get("name", "")).strip().casefold() == wanted:
            return preset
    known = ", ".join(str(p.get("name", "")) for p in presets) or "none saved yet"
    raise ServiceValidationError(
        f"No saved Quizify preset called {name!r}. Available presets: {known}."
    )


#: Every service ``async_register_services`` adds, so unload can remove them.
SERVICE_NAMES: tuple[str, ...] = (
    "reset_admin_session",
    "start_game",
    "next_round",
    "pause",
    "resume",
    "end_game",
    "reload_packs",
    "grant_powerup",
)


def async_unregister_services(hass: HomeAssistant) -> None:
    """Remove the ``quizify.*`` services (#1342); the unload counterpart."""
    for name in SERVICE_NAMES:
        hass.services.async_remove(DOMAIN, name)
    _LOGGER.debug("Quizify services removed")


def async_register_services(hass: HomeAssistant) -> None:
    """Register every ``quizify.*`` service on ``hass``.

    Called from ``async_setup_entry``; ``async_unload_entry`` removes them again
    through :func:`async_unregister_services`. ``hass.services.async_register``
    is idempotent per (domain, service) name, so a reload simply registers the
    same names again.
    """
    from .game.state import GamePhase  # noqa: PLC0415

    async def reset_admin_session(call: ServiceCall) -> None:  # noqa: ARG001
        ctx = _live_ctx(hass)
        handler = getattr(ctx, "ws_handler", None)
        if handler:
            await handler.conn.async_reset_admin_session()
            # #1416: the crown on a player slot was granted under the old
            # token too. Leaving it would keep a second set of host controls
            # alive (host_identity reads the crown off the slot, reconnects
            # re-seat it), so the revocation covers both host roles.
            game = getattr(ctx, "game", None)
            if game is not None:
                demoted = False
                while (crowned := game.get_admin()) is not None:
                    crowned.is_admin = False
                    demoted = True
                if demoted:
                    await handler.broadcast_state_projected(game)
                    # #1630: a crowned phone with no admin tab beside it was
                    # the room's only host. The admin sockets closing above
                    # announce nothing in that case, so the guests would keep
                    # ``host_connected: true`` from the ``host_presence``
                    # frame until some later edge. Tell them now.
                    await handler.announce_host_presence()
            _LOGGER.warning(
                "Quizify admin session token RESET via HA service. Every "
                "paired device is signed out; open Quizify from the Home "
                "Assistant sidebar to pair the host again."
            )

    async def start_game_service(call: ServiceCall) -> None:
        """Start a game honouring the host's settings (#744).

        Before this, the service and the Lovelace card both landed on a bare
        ``game_state.start_game()`` — mixed packs, medium, 10 rounds, German —
        and muted the narrator on the way. Now an optional saved ``preset`` and
        the five explicit fields ride the call, and anything still unspecified
        falls back to the settings of the host's last game rather than to the
        factory defaults.
        """
        handler, game = _require_runtime(hass)
        overrides = dict(call.data)
        preset_name = str(overrides.pop("preset", "") or "").strip()
        preset = await _resolve_preset(hass, preset_name) if preset_name else None
        try:
            await handler.admin_action_start_game(
                game, preset=preset, overrides=overrides
            )
        except ValueError as err:
            raise ServiceValidationError(
                "Cannot start a new quiz right now — a game is already in "
                "progress. End it first, then start a new one."
            ) from err

    async def next_round_service(call: ServiceCall) -> None:  # noqa: ARG001
        handler, game = _require_runtime(hass)
        try:
            await handler.admin_action_next_round(game)
        except ValueError as err:
            raise ServiceValidationError(
                "Cannot advance to the next question right now. Start a game "
                "first, or wait until the current question has been revealed."
            ) from err

    async def pause_service(call: ServiceCall) -> None:  # noqa: ARG001
        handler, game = _require_runtime(hass)
        if not await handler.admin_action_pause(game):
            raise ServiceValidationError(
                "Nothing is counting down right now, so there is nothing to pause. "
                "Pause works during a question, the final round's wagers, the "
                "hot seat and the lightning round."
            )

    async def resume_service(call: ServiceCall) -> None:  # noqa: ARG001
        handler, game = _require_runtime(hass)
        if not await handler.admin_action_resume(game):
            raise ServiceValidationError(
                "The game is not paused, so there is nothing to resume."
            )

    async def end_game_service(call: ServiceCall) -> None:  # noqa: ARG001
        handler, game = _require_runtime(hass)
        if game.phase == GamePhase.LOBBY:
            raise ServiceValidationError(
                "No game is currently running, so there is nothing to end."
            )
        await handler.admin_action_end_game(game)

    async def reload_packs_service(call: ServiceCall) -> None:  # noqa: ARG001
        """Re-read the question packs from disk (#743).

        The host-owned drop-in folder is ``<config>/quizify/packs``; a pack
        added there used to need a full Home Assistant restart, because
        ``reload_categories`` had no caller and no service. Reloading is
        refused outside the lobby: the running game's queue was built from the
        packs as they were, and swapping the bank underneath it would leave
        the round the players are answering pointing at questions that are no
        longer loaded.
        """
        _handler, game = _require_runtime(hass)
        if game.phase != GamePhase.LOBBY:
            raise ServiceValidationError(
                "Packs can only be reloaded from the lobby. End the running "
                "game first, then reload."
            )
        # Blocking disk I/O (glob + JSON parse of every pack) — off the loop.
        # ``HARuntime.run_in_executor`` is exactly this call, so going straight
        # to hass keeps the handler free of an entry-scoped dependency it would
        # otherwise have to look up and guard.
        categories = await hass.async_add_executor_job(
            game.question_bank.reload_categories
        )
        _LOGGER.info(
            "Quizify packs reloaded via service: %d packs available",
            len(categories),
        )

    async def grant_powerup_service(call: ServiceCall) -> None:
        """Hand a named player a targeted power-up (#1627).

        A test hook for the nightly live test: the normal deal is random. The
        phone gets the same ``powerup_assigned`` message a random deal sends.
        """
        handler, game = _require_runtime(hass)
        powerup = PowerUpType(call.data["type"])
        try:
            player = grant_powerup(game, call.data["player"], powerup)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await handler.conn.send_to_player(
            player, {"type": "powerup_assigned", "powerup_type": powerup.value}
        )

    # Admin-only (#1311): wiping the token signs the host out, so a non-admin
    # HA user (kid account, shared wall tablet) must get Unauthorized.
    async_register_admin_service(
        hass, DOMAIN, "reset_admin_session", reset_admin_session
    )
    hass.services.async_register(
        DOMAIN, "start_game", start_game_service, schema=START_GAME_SCHEMA
    )
    hass.services.async_register(DOMAIN, "next_round", next_round_service)
    hass.services.async_register(DOMAIN, "pause", pause_service)
    hass.services.async_register(DOMAIN, "resume", resume_service)
    hass.services.async_register(DOMAIN, "end_game", end_game_service)
    hass.services.async_register(DOMAIN, "reload_packs", reload_packs_service)
    # Admin-only (#1627): it changes who can win the running game.
    async_register_admin_service(
        hass,
        DOMAIN,
        "grant_powerup",
        grant_powerup_service,
        schema=GRANT_POWERUP_SCHEMA,
    )
    _LOGGER.debug("Quizify services registered (#367 / #743 / #744)")
