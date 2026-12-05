"""The TV streak chip's data survives the round summary (#1335).

``_close_round`` rebuilt every ``AnswerResult`` without the milestone fields, so
``round_summary`` never carried ``streak_milestones``. These run the real
``QuizifyGameState`` instead of a fake game with hand-built results.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.quizify.game.state import QuizifyGameState
from custom_components.quizify.server.round_message_builder import (
    RoundMessageBuilder,
)


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


@pytest.fixture
def state(tmp_path: Path) -> QuizifyGameState:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    gs.add_player("Alice")
    gs.add_player("Bob")
    gs.start_game(language="de", num_rounds=3, difficulty="easy")
    gs.start_next_question()
    gs.arm_round_timers()
    return gs


def _answer(gs: QuizifyGameState, name: str, *, correct: bool) -> None:
    question = gs._current_question
    idx = next(i for i, a in enumerate(question.answers) if a.correct is correct)
    gs.submit_answer(name, idx)


def test_milestone_reaches_the_round_summary_frame(state: QuizifyGameState) -> None:
    state.get_player("Alice").streak = 2
    _answer(state, "Alice", correct=True)
    _answer(state, "Bob", correct=False)
    state.evaluate_round()

    results = {r.player_id: r for r in state.get_round_summary().results}
    assert results["Alice"].milestone_bonus > 0
    assert results["Alice"].milestone_streak == 3
    assert results["Bob"].milestone_bonus == 0

    msg = RoundMessageBuilder().build_round_summary(state)
    assert msg is not None
    assert [m["name"] for m in msg["streak_milestones"]] == ["Alice"]
    assert msg["streak_milestones"][0]["streak"] == 3


def test_no_milestone_leaves_the_frame_key_out(state: QuizifyGameState) -> None:
    _answer(state, "Alice", correct=True)
    _answer(state, "Bob", correct=True)
    state.evaluate_round()
    msg = RoundMessageBuilder().build_round_summary(state)
    assert msg is not None
    assert "streak_milestones" not in msg


def test_a_milestone_does_not_leak_into_the_next_round(
    state: QuizifyGameState,
) -> None:
    state.get_player("Alice").streak = 2
    _answer(state, "Alice", correct=True)
    state.evaluate_round()
    state.start_next_question()
    state.arm_round_timers()
    _answer(state, "Alice", correct=True)
    state.evaluate_round()
    alice = next(r for r in state.get_round_summary().results if r.player_id == "Alice")
    assert alice.milestone_bonus == 0
    assert alice.milestone_streak == 0
