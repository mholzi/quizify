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
    from aiohttp import web

    from custom_components.quizify.game.state import QuizifyGameState
    from custom_components.quizify.server.broadcasters import (
        HotSeatBroadcaster,
        LightningBroadcaster,
    )
    from custom_components.quizify.server.connection import ConnectionManager
    from custom_components.quizify.server.round_message_builder import (
        RoundMessageBuilder,
    )


class ConnectionPort(Protocol):
    """Just the connection manager."""

    @property
    def conn(self) -> ConnectionManager: ...


class PlayerLookupPort(ConnectionPort, Protocol):
    """Connection manager plus the socket-to-player lookup."""

    def player_for_ws(
        self, game_state: QuizifyGameState, ws: web.WebSocketResponse
    ) -> Any: ...


class HotSeatPort(PlayerLookupPort, Protocol):
    """What ``hot_seat_handlers`` needs."""

    @property
    def hot_seat_out(self) -> HotSeatBroadcaster: ...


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


class AdminAuthPort(HostRolePort, Protocol):
    """What ``admin_auth`` needs (grant, reset rule, admin_connect payload)."""

    @property
    def runtime(self) -> Any: ...

    def snapshot(self, game_state: QuizifyGameState) -> dict: ...

    def cancel_admin_pause(self) -> None: ...
