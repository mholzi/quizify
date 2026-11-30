"""The fourteenth French question pack, Estimation (#1296).

Estimation is a dedicated slider pack (#275): every question is an estimate.
These tests pin that the French pack sits next to the German, English and
Spanish ones without colliding, carries the same shape (40 estimates, same
easy/medium/hard split as the English pack) and keeps every answer inside its
range without the range handing the answer away.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from custom_components.quizify.game.questions import QuestionBank  # noqa: E402
from custom_components.quizify.server import views  # noqa: E402

QUESTIONS = REPO / "custom_components" / "quizify" / "questions"
SLUG = "estimation-fr"
SIBLINGS = ("schaetzfragen-de", "estimation-en", "estimacion-es")


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


def _pack() -> dict:
    return _load(SLUG)


def _loaded_bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


def test_pack_declares_french_estimation() -> None:
    pack = _pack()
    assert pack["language"] == "fr"
    assert pack["theme"] == "trivia"
    assert pack["name"] == "Estimation"
    assert "season" not in pack
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[SLUG] == pack["version"]


def test_slug_does_not_collide_with_the_other_estimation_packs() -> None:
    bank = _loaded_bank()
    categories = bank.get_categories()
    for slug in (SLUG, *SIBLINGS):
        assert slug in categories
    meta = bank.get_pack_versions()
    assert meta[SLUG]["language"] == "fr"
    assert meta["estimation-en"]["language"] == "en"
    assert bank.get_question_count(SLUG) == len(_pack()["questions"])


def test_admin_offers_french_with_the_real_pack() -> None:
    pv = _loaded_bank().get_pack_versions()
    chips = views._render_language_chips(pv, default_lang="fr")
    assert 'class="chip active" data-value="fr"' in chips
    cards = views._render_category_chips(pv, default_lang="fr")
    assert f'data-value="{SLUG}"' in cards
    assert 'data-lang="fr"' in cards
    assert f'data-count="{len(_pack()["questions"])}"' in cards


def test_french_pool_is_playable_with_the_real_pack() -> None:
    pool = _loaded_bank().build_pool(category=SLUG, difficulty=None, language="fr")
    assert len(pool) == len(_pack()["questions"])
    assert all(q.id.startswith("est-fr-") for q in pool)
    assert all(q.is_estimate for q in pool)


def test_shape() -> None:
    qs = _pack()["questions"]
    assert len(qs) == 40
    ids = [q["id"] for q in qs]
    assert len(set(ids)) == 40
    assert all(i.startswith("est-fr-") for i in ids)
    assert len({q["question"] for q in qs}) == 40
    for q in qs:
        assert q["type"] == "estimate"
        assert q["category"] == "Estimation"
        assert q["difficulty"] in {"easy", "medium", "hard"}
        assert q["fun_fact"].strip()
        assert "image_url" not in q
        assert q["min"] <= q["answer"] <= q["max"], q["id"]
        assert "’" not in q["question"] + q["fun_fact"]  # straight apostrophes


def test_difficulty_mix_matches_the_english_pack() -> None:
    def mix(qs: list[dict]) -> dict[str, int]:
        return {d: sum(q["difficulty"] == d for q in qs) for d in ("easy", "medium", "hard")}

    assert mix(_pack()["questions"]) == mix(_load("estimation-en")["questions"])

