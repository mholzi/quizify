"""The English Super Bowl pack (#1533): season wiring and pack shape."""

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


def _english_library() -> dict:
    """Season of every shipped English pack, as the picker sees the library."""
    library = {}
    for path in sorted(QUESTIONS.glob("*-en.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("language") == "en":
            library[path.stem] = parse_season(data.get("season"))
    return library


def test_window_is_super_bowl_week() -> None:
    season = parse_season(_pack().get("season"))
    assert season is not None
    assert (season.start, season.end) == ((2, 8), (2, 14))
    # Super Bowl LXI is on 14 February 2027.
    assert is_in_season(season, date(2027, 2, 14))
    assert is_in_season(season, date(2027, 2, 8))
    assert not is_in_season(season, date(2027, 2, 7))
    assert not is_in_season(season, date(2027, 2, 15))


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2027, 2, 3), "valentines-day-en"),
        # Carnival priority: 4 Feb (Easter -52) to Ash Wednesday, 10 Feb (#1543).
        (date(2027, 2, 4), "mardi-gras-en"),
        (date(2027, 2, 9), "mardi-gras-en"),
        (date(2027, 2, 10), "mardi-gras-en"),
        (date(2027, 2, 11), "super-bowl-en"),
        (date(2027, 2, 14), "super-bowl-en"),
        # Lunar New Year (#1629) ends 20 February, before carnival does.
        (date(2027, 2, 15), "lunar-new-year-en"),
        (date(2027, 2, 21), "mardi-gras-en"),
        (date(2027, 3, 11), None),
        # 2028: Ash Wednesday is 1 March, so Super Bowl week is undisturbed.
        (date(2028, 2, 7), "valentines-day-en"),
        (date(2028, 2, 8), "super-bowl-en"),
        (date(2028, 2, 29), "mardi-gras-en"),
    ],
)
def test_real_english_library_arbitration(today: date, expected: str | None) -> None:
    library = _english_library()
    assert "super-bowl-en" in library and "valentines-day-en" in library
    assert pick_active_season(library, today) == expected


def test_valentines_is_pinned_before_carnival_days() -> None:
    library = _english_library()
    for day in range(1, 4):
        assert pick_active_season(library, date(2027, 2, day)) == "valentines-day-en"


def test_pack_shape() -> None:
    pack = _pack()
    qs = pack["questions"]
    assert pack["language"] == "en" and pack["theme"] == "trivia"
    assert len(qs) == 100
    ids = [q["id"] for q in qs]
    assert len(set(ids)) == 100
    assert all(i.startswith("super_bowl_en_") for i in ids)
    assert len({q["question"] for q in qs}) == 100
    estimates = [q for q in qs if q.get("type") == "estimate"]
    assert len(estimates) == 5
    for q in estimates:
        # The loader silently drops an estimate whose answer is out of range.
        assert q["min"] <= q["answer"] <= q["max"], q["id"]
    for q in qs:
        assert "image_url" not in q
        assert q["category"] == "Super Bowl"
        assert q["difficulty"] in {"easy", "medium", "hard"}
        assert q["question"].strip() and q["fun_fact"].strip(), q["id"]
        if q.get("type") == "estimate":
            continue
        assert len(q["answers"]) == 3
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        assert len({a["text"] for a in q["answers"]}) == 3, q["id"]


def test_correct_answer_position_is_balanced() -> None:
    positions = [0, 0, 0]
    for q in _pack()["questions"]:
        if q.get("type") == "estimate":
            continue
        positions[[a["correct"] for a in q["answers"]].index(True)] += 1
    assert max(positions) - min(positions) <= 5, positions
