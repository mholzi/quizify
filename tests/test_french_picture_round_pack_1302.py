"""The seventeenth French question pack, Picture Round (#1302).

``images-fr`` is the French counterpart of ``picture-round-en``,
``bilderraetsel-de`` and ``imagenes-es``. It ships no images of its own: every
question points at the shared ``picture-round`` folder, so credits.md and the
licence checks already cover it. These tests pin that it mirrors the siblings
(same 40 images in the same order, same difficulty split, same position of the
correct answer) and carries the content rules every pack follows.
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
SLUG = "images-fr"
SIBLINGS = ("bilderraetsel-de", "picture-round-en", "imagenes-es")


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


def _pack() -> dict:
    return _load(SLUG)


def _loaded_bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


def test_pack_declares_french_picture_round() -> None:
    pack = _pack()
    assert pack["language"] == "fr"
    assert pack["theme"] == "trivia"
    assert pack["name"] == "Jeu d'images"
    assert "season" not in pack
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[SLUG] == pack["version"]


def test_slug_does_not_collide_with_the_other_picture_packs() -> None:
    bank = _loaded_bank()
    for slug in (SLUG, *SIBLINGS):
        assert slug in bank.get_categories()
    meta = bank.get_pack_versions()
    assert meta[SLUG]["language"] == "fr"
    assert meta["picture-round-en"]["language"] == "en"
    assert bank.get_question_count(SLUG) == 40


def test_admin_offers_french_with_the_real_pack() -> None:
    pv = _loaded_bank().get_pack_versions()
    cards = views._render_category_chips(pv, default_lang="fr")
    assert f'data-value="{SLUG}"' in cards
    assert 'data-lang="fr"' in cards
    assert 'data-count="40"' in cards


def test_french_pool_is_playable_with_the_real_pack() -> None:
    pool = _loaded_bank().build_pool(category=SLUG, difficulty=None, language="fr")
    assert len(pool) == 40
    assert all(q.id.startswith("pic-fr-") for q in pool)


def test_shape_and_mirror_of_the_english_pack() -> None:
    fr = _pack()["questions"]
    en = _load("picture-round-en")["questions"]
    assert len(fr) == len(en) == 40
    assert [q["image_url"] for q in fr] == [q["image_url"] for q in en]
    assert [q["difficulty"] for q in fr] == [q["difficulty"] for q in en]
    assert len({q["question"] for q in fr}) == 40
    assert all(q["id"].startswith("pic-fr-") for q in fr)
    for q, e in zip(fr, en, strict=True):
        assert q["reveal_style"] == "progressive"
        assert q["fun_fact"].strip()
        assert "type" not in q
        assert len(q["answers"]) == 3
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        assert len({a["text"] for a in q["answers"]}) == 3, q["id"]
        pos = [a["correct"] for a in q["answers"]].index(True)
        assert pos == [a["correct"] for a in e["answers"]].index(True), q["id"]


def test_question_title_does_not_carry_its_answer() -> None:
    for q in _pack()["questions"]:
        correct = next(a["text"] for a in q["answers"] if a["correct"])
        core = correct.lower()
        for article in ("le ", "la ", "les ", "l'", "un ", "une ", "des ", "d'", "à "):
            if core.startswith(article):
                core = core[len(article):]
        if len(core) >= 5:
            assert core not in q["question"].lower(), (q["id"], correct)
