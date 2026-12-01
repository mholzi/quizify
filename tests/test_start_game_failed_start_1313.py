"""#1313: a start_game that fails on an empty question pool must not touch
game_id, settings or last_settings (rematch/voice start replay last_settings).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.const import ERR_NO_QUESTIONS_REMAINING  # noqa: E402
from custom_components.quizify.game.state import (  # noqa: E402
    GamePhase,
    QuizifyGameState,
)


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


@pytest.fixture
def game(tmp_path: Path) -> QuizifyGameState:
    return QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")


def test_empty_pool_start_leaves_state_and_last_settings(
    game: QuizifyGameState,
) -> None:
    game.start_game(category=None, language="en", num_rounds=7)
    good_settings = dict(game.last_settings)
    game.reset_to_lobby()
    assert game.phase == GamePhase.LOBBY
    before_id = game.game_id
    before_lang = game.language
    before_rounds = game.total_rounds

    with pytest.raises(ValueError, match=ERR_NO_QUESTIONS_REMAINING):
        game.start_game(category="no-such-pack", language="en", num_rounds=3)

    assert game.phase == GamePhase.LOBBY
    assert game.game_id == before_id
    assert game.language == before_lang
    assert game.total_rounds == before_rounds
    assert game.last_settings == good_settings


def test_empty_pool_first_start_keeps_no_last_settings(
    game: QuizifyGameState,
) -> None:
    with pytest.raises(ValueError, match=ERR_NO_QUESTIONS_REMAINING):
        game.start_game(category="no-such-pack", language="en")
    assert game.last_settings is None
    assert not game.game_id
