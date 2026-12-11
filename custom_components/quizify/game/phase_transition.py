"""The one place a detour controller changes the phase AND tells observers (#1450).

Lightning and Hot Seat used to write ``game.phase = X`` and then call
``game._notify_state_callbacks()`` by hand, nine times. A new transition that
forgot the second line left the HA sensors on the old phase. They now call
:func:`enter_phase`, so the phase can never change without the notification.

Every other side effect of a transition happens BEFORE the call: observers
fire last and see the finished state, exactly as they did when the notify
call was the last line of each method.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .phase_controller import GamePhase
    from .state import QuizifyGameState


def enter_phase(game: QuizifyGameState, phase: GamePhase) -> None:
    """Set ``game.phase`` and notify the state observers once."""
    game.phase = phase
    game._notify_state_callbacks()  # noqa: SLF001 - the one sanctioned call
