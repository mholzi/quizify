"""Public members the narrow ports read off the handler (#1343).

Each name forwards to the handler's private member at call time (a
descriptor, so a test that replaces ``_conn`` or patches a private method is
still honoured). ``server/ports.py`` holds the typed contract; this module is
only the wiring that lets ``QuizifyWebSocketHandler`` satisfy it.
"""

from __future__ import annotations

import importlib
from functools import cached_property, partial, wraps
from inspect import signature
from typing import Any

from custom_components.quizify.server.host_identity import HostAbsenceClock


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


class _Bound:
    """``obj.<name>(...)`` runs ``<module>.<func>(obj, ...)`` (#1343).

    Replaces the one-line ``Delegate:`` methods on the handler. The module
    function is looked up on every access, so a test that patches
    ``module.func`` is still seen. Not a data descriptor: a test may put its
    own callable on one handler instance. Read off the class, it gives the
    same function with the first parameter named ``self``.
    """

    def __init__(self, module: str, func: str) -> None:
        self._module = module
        self._func = func

    def _resolve(self) -> Any:
        mod = importlib.import_module(
            f"custom_components.quizify.server.{self._module}"
        )
        return getattr(mod, self._func)

    def __get__(self, obj: Any, owner: type | None = None) -> Any:
        func = self._resolve()
        if obj is None:
            return self._unbound(func)
        return partial(func, obj)

    @staticmethod
    def _unbound(func: Any) -> Any:
        """Class-level view: ``func`` with its first parameter called ``self``."""

        @wraps(func)
        def unbound(*args: Any, **kwargs: Any) -> Any:
            return func(*args, **kwargs)

        params = list(signature(func).parameters.values())
        unbound.__signature__ = signature(func).replace(  # type: ignore[attr-defined]
            parameters=[params[0].replace(name="self"), *params[1:]]
        )
        return unbound


def _bound(module: str, func: str) -> Any:
    return _Bound(module, func)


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

    # #1417: the one piece of state here, kept off websocket.py (#1344). How
    # long the room has had no host; ``_host_connected`` feeds every reading.
    @cached_property
    def host_absence(self) -> HostAbsenceClock:
        return HostAbsenceClock()

    def host_gone_for(self, game_state: Any) -> float:
        """Seconds since the room last had a host, 0.0 while one is here."""
        return self.host_absence.gone_for(self.host_connected(game_state))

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
    reap_closed_connections = _fwd("_reap_closed_connections")
    get_game_state = _fwd("_get_game_state")
    log_task_exception = _fwd("_log_task_exception")
    REACTION_FLUSH_WINDOW = _fwd("_REACTION_FLUSH_WINDOW")
    ROUND_SCOPED_TASKS = _fwd("_ROUND_SCOPED_TASKS")
    wager_out = _fwd("_wager_out")
    # JoinService / GameCommandPort (step 4).

    # Handlers that used to be one-line ``Delegate:`` methods on the class (#1343):
    # the public name calls the module function with the handler as first arg.
    grant_admin = _bound("admin_auth", "grant_admin")
    handle_admin_connect = _bound("admin_auth", "handle_admin_connect")
    resolve_admin_claim = _bound("admin_claim", "resolve_admin_claim")
    handle_join = _bound("join_handlers", "handle_join")
    handle_reconnect = _bound("join_handlers", "handle_reconnect")
    handle_create_team = _bound("join_handlers", "handle_create_team")
    handle_join_team = _bound("join_handlers", "handle_join_team")
    handle_leave_team = _bound("join_handlers", "handle_leave_team")
    handle_submit_answer = _bound("answer_handlers", "handle_submit_answer")
    handle_reaction = _bound("answer_handlers", "handle_reaction")
    enqueue_reaction = _bound("batched_updates", "enqueue_reaction")
    ensure_reaction_flush = _bound("batched_updates", "ensure_reaction_flush")
    flush_reactions_after_window = _bound(
        "batched_updates", "flush_reactions_after_window"
    )
    cancel_reaction_flush = _bound("batched_updates", "cancel_reaction_flush")
    mark_roster_dirty = _bound("batched_updates", "mark_roster_dirty")
    ensure_roster_flush = _bound("batched_updates", "ensure_roster_flush")
    flush_roster_after_window = _bound("batched_updates", "flush_roster_after_window")
    mark_progress_dirty = _bound("batched_updates", "mark_progress_dirty")
    flush_progress_after_window = _bound(
        "batched_updates", "flush_progress_after_window"
    )
    cancel_progress_flush = _bound("batched_updates", "cancel_progress_flush")
    send_head_to_head = _bound("batched_updates", "send_head_to_head")
    dispatch_end_head_to_head = _bound("batched_updates", "dispatch_end_head_to_head")
    broadcast_head_to_head = _bound("batched_updates", "broadcast_head_to_head")
    cancel_roster_flush = _bound("batched_updates", "cancel_roster_flush")
    handle_submit_wager = _bound("wager_handlers", "handle_submit_wager")
    handle_use_powerup = _bound("answer_handlers", "handle_use_powerup")
    handle_start_game = _bound("game_commands", "handle_start_game")
    after_start_game = _bound("game_commands", "after_start_game")
    admin_action_start_game = _bound("game_commands", "admin_action_start_game")
    handle_next_question = _bound("game_commands", "handle_next_question")
    advance_round = _bound("game_commands", "advance_round")
    admin_action_next_round = _bound("game_commands", "admin_action_next_round")
    handle_admin_skip = _bound("game_commands", "handle_admin_skip")
    handle_end_game = _bound("game_commands", "handle_end_game")
    admin_action_end_game = _bound("game_commands", "admin_action_end_game")
    handle_pause_game = _bound("game_commands", "handle_pause_game")
    admin_action_pause = _bound("game_commands", "admin_action_pause")
    handle_resume_game = _bound("game_commands", "handle_resume_game")
    admin_action_resume = _bound("game_commands", "admin_action_resume")
    handle_play_again = _bound("game_commands", "handle_play_again")
    handle_back_to_lobby = _bound("game_commands", "handle_back_to_lobby")
    handle_set_lobby_settings = _bound("game_commands", "handle_set_lobby_settings")
    handle_reset_game = _bound("game_commands", "handle_reset_game")
    handle_guest_reset = _bound("game_commands", "handle_guest_reset")
    handle_kick_player = _bound("game_commands", "handle_kick_player")
    handle_set_scoring = _bound("game_commands", "handle_set_scoring")
    send_scoring_status = _bound("game_commands", "send_scoring_status")
    start_auto_lightning = _bound("round_flow", "start_auto_lightning")
    continue_normal_question = _bound("round_flow", "continue_normal_question")
    handle_lightning_answer = _bound("lightning_handlers", "handle_lightning_answer")
    start_lightning_loop = _bound("round_flow", "start_lightning_loop")
    cancel_lightning_loop = _bound("round_flow", "cancel_lightning_loop")
    cancel_hot_seat_loop = _bound("round_flow", "cancel_hot_seat_loop")
    start_hot_seat = _bound("round_flow", "start_hot_seat")
    start_hot_seat_loop = _bound("round_flow", "start_hot_seat_loop")
    broadcast_state_projected = _bound("round_flow", "broadcast_state_projected")
    start_next_question = _bound("round_flow", "start_next_question")
    deliver_question = _bound("round_flow", "deliver_question")
    open_wager_window = _bound("round_flow", "open_wager_window")
    start_wager_window = _bound("round_flow", "start_wager_window")
    cancel_wager_window = _bound("round_flow", "cancel_wager_window")
    close_wager_window = _bound("round_flow", "close_wager_window")
    emit_question = _bound("round_flow", "emit_question")
    start_timer_tick = _bound("round_flow", "start_timer_tick")
    cancel_timer_tick = _bound("round_flow", "cancel_timer_tick")
    cancel_task_group = _bound("round_flow", "cancel_task_group")
    cancel_round_tasks = _bound("round_flow", "cancel_round_tasks")
    maybe_evaluate_after_dropout = _bound("round_flow", "maybe_evaluate_after_dropout")
    schedule_admin_pause = _bound("round_flow", "schedule_admin_pause")
    cancel_admin_pause = _bound("round_flow", "cancel_admin_pause")
    schedule_auto_advance = _bound("round_flow", "schedule_auto_advance")
    cancel_auto_advance = _bound("round_flow", "cancel_auto_advance")
    may = _bound("host_identity", "may")
    is_authorized_admin = _bound("admin_auth", "is_authorized_admin")
    is_reset_authorized = _bound("admin_auth", "is_reset_authorized")
    announce_host_presence = _bound("game_broadcasts", "announce_host_presence")
    announce_host_presence_soon = _bound(
        "game_broadcasts", "announce_host_presence_soon"
    )
    cancel_host_presence = _bound("game_broadcasts", "cancel_host_presence")
    dispatch_analytics_followups = _bound(
        "game_broadcasts", "dispatch_analytics_followups"
    )
    dispatch_evening_tally = _bound("game_broadcasts", "dispatch_evening_tally")
    dispatch_all_time_standings = _bound(
        "game_broadcasts", "dispatch_all_time_standings"
    )
    all_time_standing = _bound("game_broadcasts", "all_time_standing")
    apply_tts_config = _bound("settings_handlers", "apply_tts_config")
    handle_configure_tts = _bound("settings_handlers", "handle_configure_tts")
    apply_house_config = _bound("settings_handlers", "apply_house_config")
    handle_configure_house = _bound("settings_handlers", "handle_configure_house")
    handle_set_language = _bound("settings_handlers", "handle_set_language")
    handle_set_difficulty = _bound("settings_handlers", "handle_set_difficulty")
    broadcast_finale = _bound("game_broadcasts", "broadcast_finale")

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
