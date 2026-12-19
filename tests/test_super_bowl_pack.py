"""The English Super Bowl pack is wired into the season mechanism."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from custom_components.quizify.game.seasons import (
    is_in_season,
    parse_season,
    pick_active_season,
)

QUESTIONS = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "quizify"
    / "questions"
)


def _pack(slug: str = "super-bowl-en") -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


def test_window_runs_from_31_january_to_14_february() -> None:
    season = parse_season(_pack().get("season"))
    assert season is not None
    assert (season.start, season.end) == ((1, 31), (2, 14))
    # Super Bowl LXI is on 14 February 2027.
    assert is_in_season(season, date(2027, 2, 14))
    assert is_in_season(season, date(2027, 2, 7))
    assert not is_in_season(season, date(2027, 1, 30))
    assert not is_in_season(season, date(2027, 2, 15))


@pytest.mark.parametrize(
    "today,expected",
    [
        (date(2027, 1, 30), None),
        (date(2027, 1, 31), "super-bowl-en"),
        (date(2027, 2, 14), "super-bowl-en"),
        (date(2027, 2, 15), None),
    ],
)
def test_picker_pins_super_bowl_in_its_window(
    today: date, expected: str | None
) -> None:
    library = {"super-bowl-en": parse_season(_pack().get("season"))}
    assert pick_active_season(library, today) == expected


def test_pack_shape() -> None:
    qs = _pack()["questions"]
    assert len(qs) == 100
    ids = [q["id"] for q in qs]
    assert len(set(ids)) == 100
    choice = [q for q in qs if q.get("type") != "estimate"]
    assert len(choice) == 95
    for q in choice:
        assert len(q["answers"]) == 3
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        assert q["question"].strip() and q["fun_fact"].strip(), q["id"]
