"""Lunar New Year packs in German, English, Spanish and French (#1629)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from custom_components.quizify.game.questions import QuestionBank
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

PACKS = {
    "mondneujahr-de": ("de", "mondneujahr_de_", "Mondneujahr"),
    "lunar-new-year-en": ("en", "lunar_new_year_en_", "Lunar New Year"),
    "ano-nuevo-lunar-es": ("es", "ano_nuevo_lunar_es_", "Año Nuevo Lunar"),
    "nouvel-an-lunaire-fr": ("fr", "nouvel_an_lunaire_fr_", "Nouvel An lunaire"),
}


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("slug", PACKS)
def test_pack_shape(slug: str) -> None:
    lang, prefix, name = PACKS[slug]
    pack = _load(slug)
    assert (pack["language"], pack["name"], pack["theme"]) == (lang, name, "trivia")
    questions = pack["questions"]
    assert len(questions) >= 30
    assert [q["id"] for q in questions] == [
        f"{prefix}{i:03d}" for i in range(1, len(questions) + 1)
    ]
    assert len({q["question"] for q in questions}) == len(questions)
    for q in questions:
        assert q["category"] == name
        assert q["question"].strip() and q["fun_fact"].strip(), q["id"]
        assert "image_url" not in q
        if q.get("type") == "estimate":
            # The loader silently drops an estimate whose answer is out of range.
            assert q["min"] < q["answer"] < q["max"], q["id"]
            continue
        texts = [a["text"] for a in q["answers"]]
        assert len(texts) == len(set(texts)) == 3, q["id"]
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        correct = next(a["text"] for a in q["answers"] if a["correct"])
        assert correct.lower() not in q["question"].lower(), q["id"]


def test_languages_ask_the_same_number_at_the_same_difficulty() -> None:
    shapes = {
        slug: [(q.get("type"), q["difficulty"]) for q in _load(slug)["questions"]]
        for slug in PACKS
    }
    assert len({tuple(s) for s in shapes.values()}) == 1


@pytest.mark.parametrize("slug", PACKS)
def test_season_covers_every_possible_new_year_date(slug: str) -> None:
    season = parse_season(_load(slug)["season"])
    assert season is not None and season.label.strip()
    # Lunar New Year falls between 21 January and 20 February.
    assert is_in_season(season, date(2027, 1, 23))
    assert is_in_season(season, date(2027, 2, 6))
    assert is_in_season(season, date(2027, 2, 20))
    assert not is_in_season(season, date(2027, 1, 20))
    assert not is_in_season(season, date(2027, 2, 21))


@pytest.mark.parametrize("slug", PACKS)
def test_pack_loads_completely(slug: str) -> None:
    bank = QuestionBank()
    bank.load_all_categories()
    pool = bank.build_pool(category=slug, language=PACKS[slug][0], difficulty=None)
    assert len(pool) == len(_load(slug)["questions"])


@pytest.mark.parametrize("slug", PACKS)
def test_picker_priority_against_the_neighbouring_seasons(slug: str) -> None:
    """Late January and after Valentine's it leads; carnival days still win."""
    lang = PACKS[slug][0]
    bank = QuestionBank()
    bank.load_all_categories()
    library = {
        s: parse_season(meta.get("season"))
        for s, meta in bank.get_pack_versions().items()
        if meta.get("language") == lang
    }
    assert pick_active_season(library, date(2027, 1, 23)) == slug
    assert pick_active_season(library, date(2027, 2, 6)) != slug  # carnival
    assert pick_active_season(library, date(2027, 2, 16)) == slug
