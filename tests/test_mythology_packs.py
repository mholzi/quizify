"""Mythology & Legends packs in German, English, Spanish and French."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.quizify.game.questions import QuestionBank

QUESTIONS = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "quizify"
    / "questions"
)

PACKS = {
    "mythologie-sagen-de": ("de", "myth_de_", "Mythologie & Sagen"),
    "mythology-legends-en": ("en", "myth_en_", "Mythology & Legends"),
    "mitologia-leyendas-es": ("es", "myth_es_", "Mitología y Leyendas"),
    "mythologie-legendes-fr": ("fr", "myth_fr_", "Mythologie et Légendes"),
}

#: Slider answers shared by all four packs; nothing else may give them away.
ESTIMATES = {32: 12, 64: 9, 96: 10, 128: 100, 160: 1934}


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("slug", PACKS)
def test_pack_shape(slug: str) -> None:
    lang, prefix, name = PACKS[slug]
    pack = _load(slug)
    assert (pack["language"], pack["name"], pack["theme"]) == (lang, name, "trivia")
    assert "season" not in pack
    questions = pack["questions"]
    assert [q["id"] for q in questions] == [f"{prefix}{i:03d}" for i in range(1, 161)]
    assert len({q["question"] for q in questions}) == 160
    for q in questions:
        assert q["category"] == name
        assert q["question"].strip() and q["fun_fact"].strip(), q["id"]
        if q.get("type") == "estimate":
            continue
        texts = [a["text"] for a in q["answers"]]
        assert len(texts) == len(set(texts)) == 3, q["id"]
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]


@pytest.mark.parametrize("slug", PACKS)
def test_the_sliders_sit_at_the_same_places(slug: str) -> None:
    found = {
        int(q["id"][-3:]): q["answer"]
        for q in _load(slug)["questions"]
        if q.get("type") == "estimate"
    }
    assert found == ESTIMATES


@pytest.mark.parametrize("slug", PACKS)
@pytest.mark.parametrize("difficulty", ["easy", "medium", "hard"])
def test_every_difficulty_fills_a_long_game(slug: str, difficulty: str) -> None:
    bank = QuestionBank()
    bank.load_all_categories()
    pool = bank.build_pool(
        category=slug, language=PACKS[slug][0], difficulty=difficulty
    )
    assert len(pool) >= 25
