"""The eleventh French question pack, New Year's Eve (#1290).

French UI landed in #1261 and the first packs followed. New Year's Eve is a
seasonal pack, so besides the content rules every pack follows (durable facts,
no answer in the title, estimates inside their range, no pictures) these tests
pin that it carries the same 27 December to 6 January window as the German,
English and Spanish packs, that the featured-pack picker pins it for a French
host in season, and that it sits next to Christmas without colliding.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from custom_components.quizify.game.questions import QuestionBank  # noqa: E402
from custom_components.quizify.game.seasons import (  # noqa: E402
    is_in_season,
    parse_season,
    pick_active_season,
)
from custom_components.quizify.server import views  # noqa: E402

QUESTIONS = REPO / "custom_components" / "quizify" / "questions"
SLUG = "nouvel-an-fr"
SIBLINGS = ("silvester-de", "new-years-eve-en", "nochevieja-es")


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


def _pack() -> dict:
    return _load(SLUG)


def _loaded_bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


def test_pack_declares_french_new_year() -> None:
    pack = _pack()
    assert pack["language"] == "fr"
    assert pack["theme"] == "trivia"
    assert pack["name"] == "Nouvel An"
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[SLUG] == pack["version"]


def test_season_window_matches_the_other_new_year_packs() -> None:
    mine = parse_season(_pack()["season"])
    assert mine is not None and mine.label.strip()
    for other in SIBLINGS:
        theirs = parse_season(_load(other)["season"])
        assert theirs is not None
        assert (mine.start, mine.end) == (theirs.start, theirs.end), other


def test_pack_is_in_season_across_the_year_end() -> None:
    season = parse_season(_pack()["season"])
    assert season is not None
    assert is_in_season(season, date(2026, 12, 27))
    assert is_in_season(season, date(2026, 12, 31))
    assert is_in_season(season, date(2027, 1, 1))
    assert is_in_season(season, date(2027, 1, 6))
    assert not is_in_season(season, date(2026, 12, 26))
    assert not is_in_season(season, date(2027, 1, 7))
    assert not is_in_season(season, date(2026, 7, 15))


def test_picker_pins_the_french_pack_in_season_and_christmas_before() -> None:
    """The same call the featured-pack view makes, over the French library."""
    bank = _loaded_bank()
    library = {
        slug: parse_season(meta.get("season"))
        for slug, meta in bank.get_pack_versions().items()
        if meta.get("language") == "fr"
    }
    assert pick_active_season(library, date(2026, 12, 30)) == SLUG
    assert pick_active_season(library, date(2027, 1, 3)) == SLUG
    assert pick_active_season(library, date(2026, 12, 10)) == "noel-fr"
    assert pick_active_season(library, date(2026, 6, 10)) is None


def test_season_reaches_the_pack_metadata() -> None:
    meta = _loaded_bank().get_pack_versions()[SLUG]
    assert meta["language"] == "fr"
    assert meta["season"]["start"] == "12-27"
    assert meta["season"]["end"] == "01-06"


def test_slug_does_not_collide_with_the_other_new_year_packs() -> None:
    bank = _loaded_bank()
    categories = bank.get_categories()
    for slug in (SLUG, *SIBLINGS):
        assert slug in categories
    assert bank.get_pack_versions()[SLUG]["language"] == "fr"
    assert bank.get_question_count(SLUG) == len(_pack()["questions"])


def test_admin_offers_french_with_the_real_pack() -> None:
    pv = _loaded_bank().get_pack_versions()
    chips = views._render_language_chips(pv, default_lang="fr")
    assert 'class="chip active" data-value="fr"' in chips
    cards = views._render_category_chips(pv, default_lang="fr")
    assert f'data-value="{SLUG}"' in cards
    assert f'data-count="{len(_pack()["questions"])}"' in cards
    assert 'data-value="de"' in chips and 'data-value="en"' in chips


def test_french_pool_is_playable_with_the_real_pack() -> None:
    pool = _loaded_bank().build_pool(category=SLUG, difficulty=None, language="fr")
    assert len(pool) == len(_pack()["questions"])
    assert all(q.id.startswith("nouvel_an_fr_") for q in pool)


def test_shape_and_mix_match_the_other_new_year_packs() -> None:
    qs = _pack()["questions"]
    assert len(qs) == 160
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("nouvel_an_fr_") for i in ids)
    assert all(q["category"] == "Nouvel An" for q in qs)
    assert len({q["question"] for q in qs}) == len(qs)
    estimates = [q for q in qs if q.get("type") == "estimate"]
    assert len(estimates) == 5
    for q in qs:
        assert q["difficulty"] in {"easy", "medium", "hard"}
        assert q["fun_fact"].strip()
        assert "image_url" not in q
        if q.get("type") == "estimate":
            assert q["min"] <= q["answer"] <= q["max"], q["id"]
            continue
        assert len(q["answers"]) == 3
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        texts = [a["text"] for a in q["answers"]]
        assert len(set(texts)) == 3, q["id"]


def test_difficulty_mix_and_estimates_match_the_german_and_english_packs() -> None:
    def mix(qs: list[dict]) -> dict[str, int]:
        return {
            d: sum(q["difficulty"] == d for q in qs)
            for d in ("easy", "medium", "hard")
        }

    fr = _pack()["questions"]
    for other in SIBLINGS:
        theirs = _load(other)["questions"]
        fr_est = [q for q in fr if q.get("type") == "estimate"]
        their_est = [q for q in theirs if q.get("type") == "estimate"]
        assert [(q["answer"], q["min"], q["max"]) for q in fr_est] == [
            (q["answer"], q["min"], q["max"]) for q in their_est
        ], other
        assert [fr.index(q) for q in fr_est] == [theirs.index(q) for q in their_est]
        if other != "nochevieja-es":
            assert mix(fr) == mix(theirs), other


def test_question_title_does_not_carry_its_answer() -> None:
    for q in _pack()["questions"]:
        if q.get("type") == "estimate":
            continue
        correct = next(a["text"] for a in q["answers"] if a["correct"])
        core = correct.lower()
        for article in ("le ", "la ", "les ", "l'", "un ", "une ", "des ", "à "):
            if core.startswith(article):
                core = core[len(article):]
        if len(core) >= 5:
            assert core not in q["question"].lower(), (q["id"], correct)
