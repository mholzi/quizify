"""The tenth French question pack, Kids & Family (#1286).

French UI landed in #1261, with Geography, History, Animals & Nature,
Technology, Music, Food & Drink, Christmas and Science as the first packs. These
tests pin that Kids & Family sits next to them without colliding with the German
pack, and the content rules every pack follows (durable facts, no answer in the title,
estimates inside their range, no pictures).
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
SLUG = "enfants-famille-fr"


def _pack() -> dict:
    return json.loads((QUESTIONS / f"{SLUG}.json").read_text(encoding="utf-8"))


def _loaded_bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


def test_pack_declares_french_kids_family() -> None:
    pack = _pack()
    assert pack["language"] == "fr"
    assert pack["theme"] == "trivia"
    assert pack["name"] == "Enfants & famille"
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[SLUG] == pack["version"]


def test_slug_does_not_collide_with_the_german_pack() -> None:
    bank = _loaded_bank()
    categories = bank.get_categories()
    assert SLUG in categories and "kinder-familie-de" in categories
    assert bank.get_pack_versions()[SLUG]["language"] == "fr"
    assert bank.get_pack_versions()["kinder-familie-de"]["language"] == "de"
    assert bank.get_question_count(SLUG) == len(_pack()["questions"])


def test_admin_offers_french_with_the_real_pack() -> None:
    pv = _loaded_bank().get_pack_versions()
    chips = views._render_language_chips(pv, default_lang="fr")
    assert 'class="chip active" data-value="fr"' in chips
    assert "🇫🇷" in chips and 'aria-label="Français"' in chips
    cards = views._render_category_chips(pv, default_lang="fr")
    assert f'data-value="{SLUG}"' in cards
    assert 'data-lang="fr"' in cards
    assert 'data-theme="trivia"' in cards
    assert f'data-count="{len(_pack()["questions"])}"' in cards
    # German and English keep their chips.
    assert 'data-value="de"' in chips and 'data-value="en"' in chips


def test_french_pool_is_playable_with_the_real_pack() -> None:
    pool = _loaded_bank().build_pool(category=SLUG, difficulty=None, language="fr")
    assert len(pool) == len(_pack()["questions"])
    assert all(q.id.startswith("enfants_fr_") for q in pool)


def test_shape_and_mix_match_the_other_kids_family_packs() -> None:
    qs = _pack()["questions"]
    assert 150 <= len(qs) <= 160
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("enfants_fr_") for i in ids)
    assert all(q["category"] == "Enfants & famille" for q in qs)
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


def test_difficulty_mix_and_estimates_match_the_other_kids_packs() -> None:
    def load(slug: str) -> list[dict]:
        path = QUESTIONS / f"{slug}.json"
        return json.loads(path.read_text(encoding="utf-8"))["questions"]

    def mix(qs: list[dict]) -> dict[str, int]:
        levels = ("easy", "medium", "hard")
        return {d: sum(q["difficulty"] == d for q in qs) for d in levels}

    fr = load(SLUG)
    for other in ("kids-family-en", "kinder-familie-de", "ninos-familia-es"):
        theirs = load(other)
        assert mix(fr) == mix(theirs), other
        fr_est = [q for q in fr if q.get("type") == "estimate"]
        their_est = [q for q in theirs if q.get("type") == "estimate"]
        assert [(q["answer"], q["min"], q["max"]) for q in fr_est] == [
            (q["answer"], q["min"], q["max"]) for q in their_est
        ], other
        assert [fr.index(q) for q in fr_est] == [theirs.index(q) for q in their_est]


def test_question_title_does_not_carry_its_answer() -> None:
    for q in _pack()["questions"]:
        if q.get("type") == "estimate":
            continue
        correct = next(a["text"] for a in q["answers"] if a["correct"])
        core = correct.lower()
        for article in ("le ", "la ", "les ", "l'", "un ", "une ", "des "):
            if core.startswith(article):
                core = core[len(article):]
        if len(core) >= 5:
            assert core not in q["question"].lower(), (q["id"], correct)
