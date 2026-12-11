"""Pin #1425: handler ports are plain typed references, not string lookups."""

from __future__ import annotations

import inspect
from pathlib import Path

from custom_components.quizify.server import (
    game_commands,
    handler_ports,
    join_handlers,
    round_flow,
)
from custom_components.quizify.server.handler_ports import PortForwardingMixin
from custom_components.quizify.server.websocket import QuizifyWebSocketHandler


def test_no_string_named_descriptors_left() -> None:
    src = Path(handler_ports.__file__).read_text(encoding="utf-8")
    assert "importlib" not in src
    assert "_bound(" not in src
    assert not hasattr(handler_ports, "_Bound")


def test_handler_functions_are_the_module_functions() -> None:
    cls = PortForwardingMixin
    assert inspect.getattr_static(cls, "handle_join") is join_handlers.handle_join
    assert inspect.getattr_static(cls, "advance_round") is game_commands.advance_round
    assert inspect.getattr_static(cls, "start_next_question") is (
        round_flow.start_next_question
    )


def test_handler_methods_bind_and_can_be_overridden_per_instance() -> None:
    h = QuizifyWebSocketHandler.__new__(QuizifyWebSocketHandler)
    assert h.handle_join.__func__ is join_handlers.handle_join  # type: ignore[attr-defined]
    sentinel = object()
    h.start_next_question = sentinel  # type: ignore[method-assign,assignment]
    assert h.start_next_question is sentinel
