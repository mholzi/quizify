"""Narrow interfaces the extracted server modules take instead of the handler (#1343).

The #1124 split moved message handlers out of ``QuizifyWebSocketHandler`` into
free functions, but those functions still took the whole handler and read its
private attributes (``handler._conn``, ``handler._player_for_ws``, ...). Each
Protocol here names exactly what one group of modules needs. The handler
satisfies them structurally through public members that forward to the
private ones, so a test that replaces ``handler._conn`` or patches a private
method is still seen.

Add a port here, move a module onto it, then lower the budget in
``tests/test_handler_coupling_1343.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncio

    from aiohttp import web

    from custom_components.quizify.analytics import PlayerStanding
    from custom_components.quizify.game.player import PlayerSession
    from custom_components.quizify.game.state import QuizifyGameState
    from custom_components.quizify.game_events import QuizifyEventEmitter
    from custom_components.quizify.house_beats import HouseBeats
    from custom_components.quizify.lights import QuizifyPartyLights
    from custom_components.quizify.runtime import Runtime
    from custom_components.quizify.server.broadcasters import (
        HotSeatBroadcaster,
        LightningBroadcaster,
        RoundBroadcaster,
        WagerBroadcaster,
    )
    from custom_components.quizify.server.connection import ConnectionManager
    from custom_components.quizify.server.flag_store import FlagStore
    from custom_components.quizify.server.interrupted_game import (
        InterruptedGameMarker,
    )
    from custom_components.quizify.server.round_message_builder import (
        RoundMessageBuilder,
    )
    from custom_components.quizify.server.round_tasks import RoundTasks
    from custom_components.quizify.sound_effects import QuizifySoundEffects
    from custom_components.quizify.tts import QuizifyTTSAnnouncer


class ConnectionPort(Protocol):
    """Just the connection manager."""

    @property
    def conn(self) -> ConnectionManager: ...


class PlayerLookupPort(ConnectionPort, Protocol):
    """Connection manager plus the socket-to-player lookup."""

    def player_for_ws(
        self, game_state: QuizifyGameState, ws: web.WebSocketResponse
    ) -> PlayerSession | None: ...


class HotSeatPort(PlayerLookupPort, Protocol):
    """What ``hot_seat_handlers`` needs."""

    @property
    def hot_seat_out(self) -> HotSeatBroadcaster: ...


class VoidPort(PlayerLookupPort, Protocol):
    """What ``void_handlers`` needs (#1560)."""

    @property
    def runtime(self) -> Runtime: ...

    @property
    def round_out(self) -> RoundBroadcaster: ...

    @property
    def hot_seat_out(self) -> HotSeatBroadcaster: ...

    def schedule_auto_advance(self, game_state: QuizifyGameState) -> None: ...

    def cancel_auto_advance(self) -> None: ...

    async def send_scoring_status(self, game_state: QuizifyGameState) -> None: ...

    @property
    def flag_store(self) -> FlagStore: ...


class LightningPort(PlayerLookupPort, Protocol):
    """What ``lightning_handlers`` needs."""

    @property
    def lightning_out(self) -> LightningBroadcaster: ...


class WagerPort(PlayerLookupPort, Protocol):
    """What ``wager_handlers`` needs."""

    @property
    def round_messages(self) -> RoundMessageBuilder: ...

    async def close_wager_window(self, game_state: QuizifyGameState) -> None: ...


class HostRolePort(PlayerLookupPort, Protocol):
    """What ``host_identity`` needs to decide who the host is."""

    def host_connected(self, game_state: QuizifyGameState) -> bool: ...

    def host_gone_for(self, game_state: QuizifyGameState) -> float: ...


class AdminAuthPort(HostRolePort, Protocol):
    """What ``admin_auth`` needs (grant, reset rule, admin_connect payload)."""

    @property
    def runtime(self) -> Runtime: ...

    def snapshot(self, game_state: QuizifyGameState) -> dict: ...

    def cancel_admin_pause(self) -> None: ...


class SettingsPort(ConnectionPort, Protocol):
    """What ``settings_handlers`` needs (TTS, house consumers, state push)."""

    @property
    def tts_announcer(self) -> QuizifyTTSAnnouncer | None: ...

    @property
    def party_lights(self) -> QuizifyPartyLights | None: ...

    @property
    def sound_effects(self) -> QuizifySoundEffects | None: ...

    @property
    def event_emitter(self) -> QuizifyEventEmitter | None: ...

    def apply_tts_config(self, tts: dict[str, Any]) -> None: ...

    def apply_house_config(self, house: dict[str, Any]) -> None: ...

    async def broadcast_state_projected(
        self,
        game_state: QuizifyGameState,
        *,
        extra: dict[str, Any] | None = None,
    ) -> None: ...


class AnswerPort(PlayerLookupPort, Protocol):
    """What ``answer_handlers`` needs (answers, reactions, power-ups)."""

    house_beats: HouseBeats
    REACTION_BONUS_CAP_PER_ROUND: int

    @property
    def round_out(self) -> RoundBroadcaster: ...

    @property
    def reaction_bonus_from(self) -> dict[str, None]: ...

    @property
    def reaction_bonus_to(self) -> dict[str, None]: ...

    def reap_closed_connections(self, game_state: QuizifyGameState) -> set[str]: ...

    def mark_progress_dirty(self) -> None: ...

    def enqueue_reaction(self, player_name: str, emoji: str) -> None: ...

    def ensure_reaction_flush(self) -> None: ...


class BroadcastPort(ConnectionPort, Protocol):
    """What ``game_broadcasts`` needs (host presence, analytics follow-ups)."""

    host_presence_sent: bool | None
    host_presence_task: asyncio.Task | None

    @property
    def runtime(self) -> Runtime: ...

    def get_game_state(self) -> QuizifyGameState | None: ...

    def host_connected(self, game_state: QuizifyGameState) -> bool: ...

    def log_task_exception(self, task: asyncio.Task) -> None: ...

    async def announce_host_presence(self) -> None: ...

    async def dispatch_all_time_standings(self) -> None: ...

    async def dispatch_evening_tally(self) -> None: ...

    async def dispatch_end_head_to_head(self) -> None: ...

    def all_time_standing(self, name: str) -> PlayerStanding | None: ...


class BatchPort(ConnectionPort, Protocol):
    """What ``batched_updates`` needs (coalesced reaction/roster/progress frames)."""

    REACTION_FLUSH_WINDOW: float

    @property
    def tasks(self) -> RoundTasks: ...

    @property
    def runtime(self) -> Runtime: ...

    @property
    def reaction_bonus_from(self) -> dict[str, None]: ...

    @property
    def reaction_bonus_to(self) -> dict[str, None]: ...

    def get_game_state(self) -> QuizifyGameState | None: ...

    def log_task_exception(self, task: asyncio.Task) -> None: ...

    def ensure_roster_flush(self) -> None: ...

    def ensure_reaction_flush(self) -> None: ...

    async def flush_reactions_after_window(self) -> None: ...

    async def flush_roster_after_window(self) -> None: ...

    async def flush_progress_after_window(self) -> None: ...

    async def send_head_to_head(self, game_state: QuizifyGameState) -> None: ...

    async def broadcast_head_to_head(
        self, game_state: QuizifyGameState, *, at: str
    ) -> None: ...

    async def send_scoring_status(self, game_state: QuizifyGameState) -> None: ...


class RoundFlowPort(ConnectionPort, Protocol):
    """What ``round_flow`` needs (question delivery, timers, detour loops)."""

    @property
    def runtime(self) -> Runtime: ...

    house_beats: HouseBeats
    ADMIN_REDIRECT_GRACE: float
    AUTO_LIGHTNING_SPLASH_HOLD: float
    HOT_SEAT_REVEAL_HOLD: float
    LIGHTNING_SPLASH_GRACE: float
    ROUND_SCOPED_TASKS: tuple[tuple[str, str], ...]

    @property
    def tasks(self) -> RoundTasks: ...

    @property
    def round_messages(self) -> RoundMessageBuilder: ...

    @property
    def round_out(self) -> RoundBroadcaster: ...

    @property
    def hot_seat_out(self) -> HotSeatBroadcaster: ...

    @property
    def lightning_out(self) -> LightningBroadcaster: ...

    @property
    def wager_out(self) -> WagerBroadcaster: ...

    def get_game_state(self) -> QuizifyGameState | None: ...

    def log_task_exception(self, task: asyncio.Task) -> None: ...

    def snapshot(self, game_state: QuizifyGameState) -> dict: ...

    def cancel_timer_tick(self) -> None: ...

    def cancel_wager_window(self) -> None: ...

    def cancel_lightning_loop(self) -> None: ...

    def cancel_hot_seat_loop(self) -> None: ...

    def cancel_admin_pause(self) -> None: ...

    def cancel_auto_advance(self) -> None: ...

    def cancel_task_group(self, group: tuple[tuple[str, str], ...]) -> None: ...

    async def advance_round(self, game_state: QuizifyGameState) -> str | None: ...

    async def send_scoring_status(self, game_state: QuizifyGameState) -> None: ...

    async def start_auto_lightning(self, game_state: QuizifyGameState) -> None: ...

    async def continue_normal_question(self, game_state: QuizifyGameState) -> None: ...

    async def start_hot_seat(self, game_state: QuizifyGameState) -> bool: ...

    async def deliver_question(
        self, game_state: QuizifyGameState, question: Any
    ) -> None: ...

    async def open_wager_window(
        self, game_state: QuizifyGameState, question: Any
    ) -> None: ...

    async def emit_question(
        self, game_state: QuizifyGameState, question: Any
    ) -> None: ...

    async def close_wager_window(self, game_state: QuizifyGameState) -> None: ...

    def start_wager_window(
        self, game_state: QuizifyGameState, *, resumed: bool = False
    ) -> None: ...

    def start_timer_tick(self, game_state: QuizifyGameState) -> None: ...

    def start_hot_seat_loop(self, game_state: QuizifyGameState) -> None: ...

    def start_lightning_loop(
        self,
        game_state: QuizifyGameState,
        *,
        auto_dismiss_splash: bool = False,
        resumed: bool = False,
    ) -> None: ...


class JoinService(PlayerLookupPort, Protocol):
    """What ``join_handlers`` needs (join, reconnect, teams).

    The session-token rules stay on ``conn.tokens`` (``token_registry.py``)
    and the crown decision on ``resolve_admin_claim`` (``admin_claim.py``);
    this port only names the calls, it decides nothing.
    """

    house_beats: HouseBeats

    @property
    def round_messages(self) -> RoundMessageBuilder: ...

    @property
    def round_out(self) -> RoundBroadcaster: ...

    def reap_closed_connections(self, game_state: QuizifyGameState) -> set[str]: ...

    def resolve_admin_claim(
        self,
        game_state: QuizifyGameState,
        player_obj: PlayerSession,
        name: str,
        data: dict,
    ) -> None: ...

    def cancel_admin_pause(self) -> None: ...

    async def announce_host_presence(self) -> None: ...

    def all_time_standing(self, name: str) -> PlayerStanding | None: ...

    def snapshot(self, game_state: QuizifyGameState) -> dict: ...

    def mark_roster_dirty(self, event_type: str) -> None: ...

    def start_timer_tick(self, game_state: QuizifyGameState) -> None: ...

    def maybe_evaluate_after_dropout(self, game_state: QuizifyGameState) -> bool: ...

    async def broadcast_state_projected(
        self,
        game_state: QuizifyGameState,
        *,
        extra: dict[str, Any] | None = None,
    ) -> None: ...

    async def send_head_to_head(self, game_state: QuizifyGameState) -> None: ...


class GameCommandPort(ConnectionPort, Protocol):
    """What ``game_commands`` needs (start, next, skip, end, pause, reset, kick).

    The admin gates are not here: ``_handle_message`` asks ``host_identity.may``
    before any of these commands is dispatched.
    """

    START_REDIRECT_GRACE: float
    interrupted_game: InterruptedGameMarker

    def resolve_start_settings(
        self,
        game_state: QuizifyGameState,
        preset: dict[str, Any] | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    def snapshot(self, game_state: QuizifyGameState) -> dict: ...

    def cancel_round_tasks(self) -> None: ...

    def cancel_timer_tick(self) -> None: ...

    def cancel_lightning_loop(self) -> None: ...

    def cancel_hot_seat_loop(self) -> None: ...

    def start_timer_tick(self, game_state: QuizifyGameState) -> None: ...

    def start_wager_window(
        self, game_state: QuizifyGameState, *, resumed: bool = False
    ) -> None: ...

    def start_hot_seat_loop(self, game_state: QuizifyGameState) -> None: ...

    def start_lightning_loop(
        self,
        game_state: QuizifyGameState,
        *,
        auto_dismiss_splash: bool = False,
        resumed: bool = False,
    ) -> None: ...

    def maybe_evaluate_after_dropout(self, game_state: QuizifyGameState) -> bool: ...

    def mark_roster_dirty(self, event_type: str) -> None: ...

    def apply_tts_config(self, tts: dict[str, Any]) -> None: ...

    def apply_house_config(self, house: dict[str, Any]) -> None: ...

    async def after_start_game(
        self,
        game_state: QuizifyGameState,
        tts_config: dict | None = None,
        house_config: dict | None = None,
    ) -> None: ...

    async def start_next_question(self, game_state: QuizifyGameState) -> None: ...

    async def advance_round(self, game_state: QuizifyGameState) -> str | None: ...

    async def handle_next_question(
        self, ws: web.WebSocketResponse, game_state: QuizifyGameState
    ) -> None: ...

    async def handle_reset_game(
        self, ws: web.WebSocketResponse, game_state: QuizifyGameState
    ) -> None: ...

    async def close_wager_window(self, game_state: QuizifyGameState) -> None: ...

    async def broadcast_state_projected(
        self,
        game_state: QuizifyGameState,
        *,
        extra: dict[str, Any] | None = None,
    ) -> None: ...

    async def admin_action_end_game(self, game_state: QuizifyGameState) -> None: ...

    async def admin_action_pause(self, game_state: QuizifyGameState) -> bool: ...

    async def admin_action_resume(self, game_state: QuizifyGameState) -> bool: ...
