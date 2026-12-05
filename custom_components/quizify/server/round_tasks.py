"""Round-scoped tasks and coalescing state (#1343).

``QuizifyWebSocketHandler`` used to hold every timer, loop and flush task as
a private attribute that ``round_flow`` and ``batched_updates`` reached into.
This object owns them instead; those modules take it through a narrow port
(``handler.tasks``). The handler keeps its old private names as forwarding
properties, because the #746 teardown registry names them and the tests
replace and read them there.

Pure state: nothing here starts, cancels or awaits anything. The cancel
semantics live, unchanged, in ``round_flow`` and ``batched_updates``.
"""

from __future__ import annotations

import asyncio


class RoundTasks:
    """The tasks a round (or the connection) owns, plus the flush buffers."""

    def __init__(self) -> None:
        # Round-scoped (#746): drive, time or interrupt THE CURRENT ROUND.
        self.timer_tick_task: asyncio.Task | None = None
        # Closes the final round's betting window at its deadline (#656).
        self.wager_window_task: asyncio.Task | None = None
        # Deferred pause when the admin-as-player socket closes mid-question.
        self.admin_pause_task: asyncio.Task | None = None
        # Starts the next question when the reveal's pause runs out (#1249).
        self.auto_advance_task: asyncio.Task | None = None
        # Fast lightning-round loop (#42) and hot-seat loop.
        self.lightning_task: asyncio.Task | None = None
        self.hot_seat_task: asyncio.Task | None = None
        # Connection-scoped broadcast coalescers (#304, #453, #619).
        self.reaction_buffer: dict[tuple[str, str], None] = {}
        self.reaction_flush_task: asyncio.Task | None = None
        self.roster_dirty: bool = False
        self.roster_last_type: str = "player_joined"
        self.roster_flush_task: asyncio.Task | None = None
        self.progress_dirty: bool = False
        self.progress_flush_task: asyncio.Task | None = None
