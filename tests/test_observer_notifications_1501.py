"""Pin #1501: observers hear each transition exactly once, from one place."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from custom_components.quizify.game.phase_controller import GamePhase
from custom_components.quizify.game.state import QuizifyGameState

GAME_DIR = Path(__file__).parent.parent / "custom_components" / "quizify" / "game"


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


@pytest.fixture
def game(tmp_path: Path) -> QuizifyGameState:
    st = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Ben", "Mira"):
        st.add_player(name)
    return st


def _count(game: QuizifyGameState) -> list[int]:
    box = [0]
    game.register_state_callback(lambda: box.__setitem__(0, box[0] + 1))
    return box


def test_start_next_question_and_reveal_notify_once_each(
    game: QuizifyGameState,
) -> None:
    n = _count(game)
    game.start_game(
        category="picture-round-en", difficulty="easy", num_rounds=5, language="en"
    )
    assert n[0] == 1
    game.start_next_question()
    assert n[0] == 2
    assert game.phase == GamePhase.QUESTION_ACTIVE
    game.evaluate_round()
    assert n[0] == 3
    assert game.phase == GamePhase.ANSWER_REVEAL


def test_pause_resume_notify_once_each(game: QuizifyGameState) -> None:
    game.start_game(
        category="picture-round-en", difficulty="easy", num_rounds=5, language="en"
    )
    game.start_next_question()
    n = _count(game)
    assert game.pause()
    assert n[0] == 1
    assert game.resume()
    assert n[0] == 2


def test_lightning_notifies_once_per_transition(game: QuizifyGameState) -> None:
    n = _count(game)
    assert game.start_lightning_round()
    assert n[0] == 1
    game.finish_lightning_round()
    assert n[0] == 2


def test_hot_seat_notifies_once_per_transition(game: QuizifyGameState) -> None:
    game.start_game(
        category="picture-round-en", difficulty="easy", num_rounds=5, language="en"
    )
    for p in game.get_players():
        p.score = 40
    game.phase = GamePhase.ANSWER_REVEAL
    n = _count(game)
    assert game.start_hot_seat_auction()
    assert n[0] == 1
    game.abort_hot_seat()
    assert n[0] == 2


def test_roster_changes_notify_once(game: QuizifyGameState) -> None:
    n = _count(game)
    assert game.add_player("Zoe")[0]
    assert n[0] == 1
    game.remove_player("Zoe")
    assert n[0] == 2


def test_no_private_notify_name_remains() -> None:
    for path in GAME_DIR.glob("*.py"):
        assert not re.search(
            r"_notify_state_callbacks", path.read_text(encoding="utf-8")
        ), path.name
