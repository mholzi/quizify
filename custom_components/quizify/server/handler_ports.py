"""Public members the narrow ports read off the handler (#1343).

Each name forwards to the handler's private member at call time (a
descriptor, so a test that replaces ``_conn`` or patches a private method is
still honoured). ``server/ports.py`` holds the typed contract; this module is
only the wiring that lets ``QuizifyWebSocketHandler`` satisfy it.
"""

from __future__ import annotations

from typing import Any


class _Forward:
    """Read (and write) ``obj.<private>`` under a public name."""

    def __init__(self, private: str) -> None:
        self._private = private

    def __get__(self, obj: Any, owner: type | None = None) -> Any:
        if obj is None:
            return self
        return getattr(obj, self._private)

    def __set__(self, obj: Any, value: Any) -> None:
        setattr(obj, self._private, value)


def _fwd(private: str) -> Any:
    """Typed as ``Any`` so the Protocols in ports.py are the checked contract."""
    return _Forward(private)


class _TaskSlot:
    """Read (and write) ``obj.tasks.<name>``: the old private task names."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __get__(self, obj: Any, owner: type | None = None) -> Any:
        if obj is None:
            return self
        return getattr(obj.tasks, self._name)

    def __set__(self, obj: Any, value: Any) -> None:
        setattr(obj.tasks, self._name, value)


def _slot(name: str) -> Any:
    return _TaskSlot(name)


class PortForwardingMixin:
    """The handler's public surface for ``server/ports.py``."""

    # Typed contract: ports.py. These only forward.
    runtime = _fwd("_runtime")
    round_messages = _fwd("_round_messages")
    hot_seat_out = _fwd("_hot_seat_out")
    lightning_out = _fwd("_lightning_out")
    round_out = _fwd("_round_out")
    tts_announcer = _fwd("_tts_announcer")
    party_lights = _fwd("_party_lights")
    sound_effects = _fwd("_sound_effects")
    event_emitter = _fwd("_event_emitter")
    REACTION_BONUS_CAP_PER_ROUND = _fwd("_REACTION_BONUS_CAP_PER_ROUND")
    reaction_bonus_from = _fwd("_reaction_bonus_from")
    reaction_bonus_to = _fwd("_reaction_bonus_to")
    host_presence_sent = _fwd("_host_presence_sent")
    host_presence_task = _fwd("_host_presence_task")
    player_for_ws = _fwd("_player_for_ws")
    host_connected = _fwd("_host_connected")
    snapshot = _fwd("_snapshot")
    cancel_admin_pause = _fwd("_cancel_admin_pause")
    close_wager_window = _fwd("_close_wager_window")
    apply_tts_config = _fwd("_apply_tts_config")
    apply_house_config = _fwd("_apply_house_config")
    broadcast_state_projected = _fwd("_broadcast_state_projected")
    reap_closed_connections = _fwd("_reap_closed_connections")
    mark_progress_dirty = _fwd("_mark_progress_dirty")
    enqueue_reaction = _fwd("_enqueue_reaction")
    ensure_reaction_flush = _fwd("_ensure_reaction_flush")
    get_game_state = _fwd("_get_game_state")
    log_task_exception = _fwd("_log_task_exception")
    announce_host_presence = _fwd("_announce_host_presence")
    dispatch_all_time_standings = _fwd("_dispatch_all_time_standings")
    dispatch_evening_tally = _fwd("_dispatch_evening_tally")
    dispatch_end_head_to_head = _fwd("_dispatch_end_head_to_head")
    all_time_standing = _fwd("_all_time_standing")
    REACTION_FLUSH_WINDOW = _fwd("_REACTION_FLUSH_WINDOW")
    ROUND_SCOPED_TASKS = _fwd("_ROUND_SCOPED_TASKS")
    wager_out = _fwd("_wager_out")
    advance_round = _fwd("_advance_round")
    broadcast_head_to_head = _fwd("_broadcast_head_to_head")
    cancel_auto_advance = _fwd("_cancel_auto_advance")
    cancel_hot_seat_loop = _fwd("_cancel_hot_seat_loop")
    cancel_lightning_loop = _fwd("_cancel_lightning_loop")
    cancel_task_group = _fwd("_cancel_task_group")
    cancel_timer_tick = _fwd("_cancel_timer_tick")
    cancel_wager_window = _fwd("_cancel_wager_window")
    continue_normal_question = _fwd("_continue_normal_question")
    deliver_question = _fwd("_deliver_question")
    emit_question = _fwd("_emit_question")
    ensure_roster_flush = _fwd("_ensure_roster_flush")
    flush_progress_after_window = _fwd("_flush_progress_after_window")
    flush_reactions_after_window = _fwd("_flush_reactions_after_window")
    flush_roster_after_window = _fwd("_flush_roster_after_window")
    open_wager_window = _fwd("_open_wager_window")
    send_head_to_head = _fwd("_send_head_to_head")
    send_scoring_status = _fwd("_send_scoring_status")
    start_auto_lightning = _fwd("_start_auto_lightning")
    start_hot_seat = _fwd("_start_hot_seat")
    start_hot_seat_loop = _fwd("_start_hot_seat_loop")
    start_lightning_loop = _fwd("_start_lightning_loop")
    start_timer_tick = _fwd("_start_timer_tick")
    start_wager_window = _fwd("_start_wager_window")
    # JoinService / GameCommandPort (step 4).
    resolve_admin_claim = _fwd("_resolve_admin_claim")
    mark_roster_dirty = _fwd("_mark_roster_dirty")
    cancel_round_tasks = _fwd("_cancel_round_tasks")
    after_start_game = _fwd("_after_start_game")
    start_next_question = _fwd("_start_next_question")
    handle_next_question = _fwd("_handle_next_question")
    handle_reset_game = _fwd("_handle_reset_game")

    # The task/flush state lives in ``RoundTasks`` (``server/round_tasks.py``).
    # Created lazily so a handler assembled with ``__new__`` in a test has it.
    @property
    def tasks(self) -> Any:
        found = self.__dict__.get("_round_tasks")
        if found is None:
            from custom_components.quizify.server.round_tasks import RoundTasks

            found = self.__dict__["_round_tasks"] = RoundTasks()
        return found

    _timer_tick_task = _slot("timer_tick_task")
    _wager_window_task = _slot("wager_window_task")
    _admin_pause_task = _slot("admin_pause_task")
    _auto_advance_task = _slot("auto_advance_task")
    _lightning_task = _slot("lightning_task")
    _hot_seat_task = _slot("hot_seat_task")
    _reaction_buffer = _slot("reaction_buffer")
    _reaction_flush_task = _slot("reaction_flush_task")
    _roster_dirty = _slot("roster_dirty")
    _roster_last_type = _slot("roster_last_type")
    _roster_flush_task = _slot("roster_flush_task")
    _progress_dirty = _slot("progress_dirty")
    _progress_flush_task = _slot("progress_flush_task")
