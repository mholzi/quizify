"""Pin #1500: the submit path uses only the game state's public surface."""

from __future__ import annotations

import re
from pathlib import Path

from custom_components.quizify.game.state import QuizifyGameState

SRC = (
    Path(__file__).parent.parent
    / "custom_components"
    / "quizify"
    / "game"
    / "submission_controller.py"
)


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


def test_submission_controller_touches_no_private_game_attribute() -> None:
    assert not re.search(r"\b(g|self\._game)\._[a-z]", SRC.read_text("utf-8"))


def test_public_handles_are_the_live_collaborators(tmp_path: Path) -> None:
    game = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="t")
    assert game.player_registry is game._player_registry
    assert game.powerup_manager is game._powerup_manager
    assert game.scoring_engine is game._scoring_engine
    assert game.team_registry is game._team_registry


def test_notify_state_changed_fires_observers_once(tmp_path: Path) -> None:
    game = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="t")
    seen: list[int] = []
    game.register_state_callback(lambda: seen.append(1))
    game.notify_state_changed()
    assert seen == [1]
