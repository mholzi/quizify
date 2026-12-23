"""AutoAdvanceController — the pause after a reveal (#1249, #1344).

Extracted from ``QuizifyGameState`` (issue #1344, god-object split). The
setting (seconds, 0 = Off) and the pause that is running now: when it ends
(monotonic clock) and which round's reveal it belongs to. The socket layer
owns the task that acts on it; this is only what every client is told.

``QuizifyGameState.arm_auto_advance``, ``clear_auto_advance``,
``auto_advance_status`` and ``auto_advance_due`` stay as thin delegates, so
callers are unchanged. Method bodies are moved verbatim, with ``self`` of the
game spelled ``g``.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from .phase_controller import GamePhase

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import QuizifyGameState


class AutoAdvanceController:
    """Owns the auto-advance setting and the running pause."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game. Off, nothing running."""
        self._game = game
        self.seconds: int = 0
        self.deadline: float | None = None
        self.round: int | None = None
        # The host's "Hold" (#1558): the round whose reveal no longer counts
        # down. Only that reveal; the next one counts down again.
        self.held_round: int | None = None

    def arm(self) -> int:
        """Start the pause for the reveal on screen now (#1249).

        Returns the pause in seconds, or 0 when nothing was armed: the setting
        is Off, or the game is not on a normal reveal. Only ANSWER_REVEAL
        counts. The Lightning recap and the Hot Seat reveal keep waiting for
        the host, as they did before.
        """
        g = self._game
        if self.seconds <= 0 or g.phase != GamePhase.ANSWER_REVEAL:
            self.clear()
            return 0
        if self.held():
            # #1558: the host held this reveal. Closing the void sheet or
            # voiding the question re-arms through here and must not undo it.
            return 0
        self.deadline = time.monotonic() + self.seconds
        self.round = g.round
        return self.seconds

    def clear(self) -> None:
        """Forget the running pause (#1249). Safe when none is running.

        Forgets a hold too (#1558). Nothing that clears runs while a reveal
        is held: the void sheet's hold only clears a running countdown, and
        a held reveal has none.
        """
        self.deadline = None
        self.round = None
        self.held_round = None

    def hold(self) -> bool:
        """Stop this reveal's countdown for good: the host's "Hold" (#1558).

        Unlike ``clear`` it is remembered, so nothing re-arms the reveal. The
        next reveal is another round and counts down again. False when no
        countdown is running.
        """
        if self.status() is None:
            return False
        self.deadline = None
        self.held_round = self._game.round
        return True

    def held(self) -> bool:
        """Whether the reveal on screen is held (#1558)."""
        g = self._game
        return (
            self.held_round is not None
            and g.phase == GamePhase.ANSWER_REVEAL
            and self.held_round == g.round
        )

    def status(self) -> dict[str, Any] | None:
        """What the clients draw for the running pause, or None (#1249).

        ``remaining`` is relative, like ``time_remaining`` on a question, so
        a phone whose clock is off by a minute still counts the same seconds
        as the television. ``final`` says the pause ends in the final results
        rather than in another question.
        """
        g = self._game
        if (
            self.deadline is None
            or g.phase != GamePhase.ANSWER_REVEAL
            or self.round != g.round
        ):
            return None
        remaining = max(0.0, self.deadline - time.monotonic())
        return {
            "seconds": self.seconds,
            "remaining": round(remaining, 1),
            "final": g.round >= g.total_rounds,
        }

    def due(self, round_num: int) -> bool:
        """Whether the pause armed for ``round_num`` may advance now (#1249).

        False once anything has moved on: the next question started, the game
        ended or was reset, or a different reveal armed its own pause.
        """
        g = self._game
        return (
            self.deadline is not None
            and g.phase == GamePhase.ANSWER_REVEAL
            and self.round == round_num
            and g.round == round_num
        )
