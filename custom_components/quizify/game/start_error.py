"""The typed refusal of ``QuizifyGameState.start_game`` (#1429)."""

from __future__ import annotations


class StartGameError(ValueError):
    """``start_game`` refused; ``code`` is the wire error code (#1429).

    Subclasses ValueError so existing ``except ValueError`` callers keep
    working, but the code travels as an attribute: callers no longer have
    to compare the message text to a constant to find out why it failed.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
