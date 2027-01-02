"""Mardi Gras (English), Carnaval (French, Dutch) packs (#1543)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.quizify.game.questions import QuestionBank
from custom_components.quizify.game.seasons import parse_season

QUESTIONS = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "quizify"
    / "questions"
)

PACKS = {
    "mardi-gras-en": ("en", "mardi_gras_en_", "Mardi Gras & Carnival"),
    "carnaval-fr": ("fr", "carnaval_fr_", "Carnaval"),
    "carnaval-nl": ("nl", "carnaval_nl_", "Carnaval"),
}
ESTIMATE_POSITIONS = {26, 52, 78, 104, 130}


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("slug", PACKS)
def test_pack_shape(slug: str) -> None:
    lang, prefix, name = PACKS[slug]
    pack = _load(slug)
    assert (pack["language"], pack["name"], pack["theme"]) == (lang, name, "trivia")
    assert pack["icon"] == "mask"
    questions = pack["questions"]
    assert [q["id"] for q in questions] == [f"{prefix}{i:03d}" for i in range(1, 161)]
    assert len({q["question"] for q in questions}) == 160
    estimates = {int(q["id"][-3:]) for q in questions if q.get("type") == "estimate"}
    assert estimates == ESTIMATE_POSITIONS
    for q in questions:
        assert q["category"] == name
        assert q["question"].strip() and q["fun_fact"].strip(), q["id"]
        if q.get("type") == "estimate":
            # The loader silently drops an estimate whose answer is out of range.
            assert q["min"] < q["answer"] < q["max"], q["id"]
            continue
        texts = [a["text"] for a in q["answers"]]
        assert len(texts) == len(set(texts)) == 3, q["id"]
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]


@pytest.mark.parametrize("slug", PACKS)
def test_season_matches_the_other_carnival_packs(slug: str) -> None:
    mine = parse_season(_load(slug)["season"])
    reference = parse_season(_load("karneval-de")["season"])
    assert mine is not None and reference is not None
    assert (mine.start, mine.end) == (reference.start, reference.end)
    assert mine.priority_easter == reference.priority_easter


@pytest.mark.parametrize("slug", PACKS)
@pytest.mark.parametrize("difficulty", ["easy", "medium", "hard"])
def test_every_difficulty_fills_a_long_game(slug: str, difficulty: str) -> None:
    bank = QuestionBank()
    bank.load_all_categories()
    pool = bank.build_pool(
        category=slug, language=PACKS[slug][0], difficulty=difficulty
    )
    assert len(pool) >= 25
