"""The fourth French question pack, Christmas (#1268).

French UI landed in #1261 with Geography, History and Animals & Nature as the
first packs. Christmas is also a seasonal pack, so besides the content rules
every pack follows (durable facts, no answer in the title, estimates inside
their range, no pictures) these tests pin that it carries the same 1 to 26
December window as the German, English and Spanish Christmas packs and that
the featured-pack picker pins it for a French host in season.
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
SLUG = "noel-fr"


def _pack() -> dict:
    return json.loads((QUESTIONS / f"{SLUG}.json").read_text(encoding="utf-8"))


def _loaded_bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


def test_pack_declares_french_christmas() -> None:
    pack = _pack()
    assert pack["language"] == "fr"
    assert pack["theme"] == "trivia"
    assert pack["name"] == "Noël"
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[SLUG] == pack["version"]


def test_season_window_matches_the_other_christmas_packs() -> None:
    mine = parse_season(_pack()["season"])
    assert mine is not None and mine.label.strip()
    for other in ("weihnachten-de", "christmas-en", "navidad-es"):
        raw = json.loads((QUESTIONS / f"{other}.json").read_text("utf-8"))
        theirs = parse_season(raw["season"])
        assert theirs is not None
        assert (mine.start, mine.end) == (theirs.start, theirs.end), other


def test_pack_is_in_season_only_in_december_window() -> None:
    season = parse_season(_pack()["season"])
    assert season is not None
    assert is_in_season(season, date(2026, 12, 1))
    assert is_in_season(season, date(2026, 12, 26))
    assert not is_in_season(season, date(2026, 11, 30))
    assert not is_in_season(season, date(2026, 12, 27))
    assert not is_in_season(season, date(2026, 7, 15))


def test_picker_pins_the_french_pack_in_season() -> None:
    """The same call the featured-pack view makes, over the French library."""
    bank = _loaded_bank()
    library = {
        slug: parse_season(meta.get("season"))
        for slug, meta in bank.get_pack_versions().items()
        if meta.get("language") == "fr"
    }
    assert pick_active_season(library, date(2026, 12, 10)) == SLUG
    assert pick_active_season(library, date(2026, 6, 10)) is None


def test_season_reaches_the_pack_metadata() -> None:
    meta = _loaded_bank().get_pack_versions()[SLUG]
    assert meta["language"] == "fr"
    assert meta["season"]["start"] == "12-01"
    assert meta["season"]["end"] == "12-26"


def test_slug_does_not_collide_with_the_other_christmas_packs() -> None:
    bank = _loaded_bank()
    categories = bank.get_categories()
    for slug in (SLUG, "weihnachten-de", "christmas-en", "navidad-es"):
        assert slug in categories
    assert bank.get_question_count(SLUG) == len(_pack()["questions"])


def test_admin_offers_the_french_christmas_card() -> None:
    pv = _loaded_bank().get_pack_versions()
    cards = views._render_category_chips(pv, default_lang="fr")
    assert f'data-value="{SLUG}"' in cards
    assert f'data-count="{len(_pack()["questions"])}"' in cards


def test_french_pool_is_playable_with_the_real_pack() -> None:
    pool = _loaded_bank().build_pool(category=SLUG, difficulty=None, language="fr")
    assert len(pool) == len(_pack()["questions"])
    assert all(q.id.startswith("noel_fr_") for q in pool)


def test_shape_and_mix_match_the_other_christmas_packs() -> None:
    qs = _pack()["questions"]
    assert len(qs) == 160
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("noel_fr_") for i in ids)
    assert all(q["category"] == "Noël" for q in qs)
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
