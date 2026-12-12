"""Pin #1450: detour phase changes notify observers from one place, once."""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.quizify.game import hot_seat_controller, lightning_controller
from custom_components.quizify.game.phase_controller import GamePhase
from custom_components.quizify.game.state import QuizifyGameState


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


@pytest.fixture
def game(tmp_path: Path) -> QuizifyGameState:
    st = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Ben", "Mira"):
        st.add_player(name)
    return st


def _watch(game: QuizifyGameState) -> list[GamePhase]:
    seen: list[GamePhase] = []
    game.register_state_callback(lambda: seen.append(game.phase))
    return seen


def test_lightning_transitions_notify_once_each(game: QuizifyGameState) -> None:
    seen = _watch(game)
    assert game.start_lightning_round()
    assert seen == [GamePhase.LIGHTNING]
    game.finish_lightning_round()
    assert seen == [GamePhase.LIGHTNING, GamePhase.LIGHTNING_RECAP]


def test_hot_seat_transitions_notify_once_each(game: QuizifyGameState) -> None:
    game.start_game(
        category="picture-round-en", difficulty="easy", num_rounds=5, language="en"
    )
    for p in game.get_players():
        p.score = 40
    game.phase = GamePhase.ANSWER_REVEAL
    seen = _watch(game)
    assert game.start_hot_seat_auction()
    assert seen == [GamePhase.HOT_SEAT_AUCTION]
    game.abort_hot_seat()
    assert seen == [GamePhase.HOT_SEAT_AUCTION, GamePhase.ANSWER_REVEAL]


def test_detour_controllers_do_not_set_the_phase_by_hand() -> None:
    for module in (lightning_controller, hot_seat_controller):
        src = Path(module.__file__).read_text(encoding="utf-8")
        assert "_game.phase = " not in src, module.__name__
        assert "enter_phase" in src, module.__name__


def test_remaining_manual_notifies_are_not_phase_changes() -> None:
    """Only the splash dismissal and the unchanged-phase abort still notify,
    through the public ``notify_state_changed`` (#1501)."""
    count = 0
    for module in (lightning_controller, hot_seat_controller):
        count += (
            Path(module.__file__).read_text(encoding="utf-8").count("notify_state_changed()")
        )
    assert count == 2
