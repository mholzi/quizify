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
