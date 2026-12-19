"""Lightning and Hot Seat share one detour question pool (#1534).

Both modes used to build it by hand, and the "auto" difficulty bug (an empty
pool, because no question is tagged "auto") had to be fixed in each copy.
"""

from __future__ import annotations

import pytest

from custom_components.quizify.game.hot_seat import HotSeatRound
from custom_components.quizify.game.lightning import LightningRound
from custom_components.quizify.game.questions import QuestionBank

PLAYERS = ["Anna", "Ben", "Cem"]


@pytest.fixture
def bank() -> QuestionBank:
    bank = QuestionBank()
    bank.load_all_categories()
    return bank


def _hot_seat(bank: QuestionBank, difficulty: str | None) -> HotSeatRound:
    return HotSeatRound(
        bank, dict.fromkeys(PLAYERS, 40), language="en", difficulty=difficulty
    )


def _lightning(bank: QuestionBank, difficulty: str | None) -> LightningRound:
    return LightningRound(bank, PLAYERS, language="en", difficulty=difficulty)


@pytest.mark.parametrize("mode", [_hot_seat, _lightning])
def test_both_modes_start_on_auto_difficulty(bank: QuestionBank, mode) -> None:
    assert mode(bank, "auto").start() is True


@pytest.mark.parametrize("mode", [_hot_seat, _lightning])
def test_both_modes_take_the_shared_pool(
    bank: QuestionBank, mode, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict] = []
    real = bank.detour_pool

    def _spy(**kwargs):
        calls.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(bank, "detour_pool", _spy)
    assert mode(bank, "hard").start() is True
    assert len(calls) == 1
    assert calls[0]["difficulty"] == "hard"
    assert calls[0]["language"] == "en"


def test_auto_spans_every_difficulty(bank: QuestionBank) -> None:
    auto = bank.detour_pool(language="en", difficulty="auto")
    assert {q.difficulty for q in auto} == {"easy", "medium", "hard"}
    hard = bank.detour_pool(language="en", difficulty="hard")
    assert {q.difficulty for q in hard} == {"hard"}


def test_pool_leaves_out_estimates_and_shown_questions(bank: QuestionBank) -> None:
    everything = bank.build_pool(language="en")
    assert any(q.is_estimate for q in everything), "fixture lost its premise"
    pool = bank.detour_pool(language="en")
    assert not any(q.is_estimate for q in pool)

    shown = pool[0].id
    bank.record_shown(shown)
    assert shown not in {q.id for q in bank.detour_pool(language="en")}


def test_building_the_pool_leaves_the_main_queue_alone(bank: QuestionBank) -> None:
    bank.reset(language="en")
    bank.get_next_question()
    before = (list(bank._queue), bank._queue_index)
    bank.detour_pool(language="en", difficulty="auto")
    assert (bank._queue, bank._queue_index) == before
