"""The twelfth French question pack, Pop Culture (#1292).

French UI landed in #1261 and the first packs followed. Pop Culture is an
ordinary (non-seasonal) pack, so these tests pin that it sits next to the
German, English and Spanish packs without colliding, that it carries the same
shape (160 text and estimate questions plus the picture questions of
#1327, five estimates at the same position and with the same
answer/min/max as the English pack, same easy/medium/hard split) and the
content rules every pack follows (no answer in the title, estimates inside
their range, pictures only where #1327 put them).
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
SLUG = "culture-pop-fr"
SIBLINGS = ("popkultur", "pop-culture", "cultura-pop-es")


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


def _pack() -> dict:
    return _load(SLUG)


def _loaded_bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


def test_pack_declares_french_pop_culture() -> None:
    pack = _pack()
    assert pack["language"] == "fr"
    assert pack["theme"] == "popculture"
    assert pack["name"] == "Culture pop"
    assert "season" not in pack
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[SLUG] == pack["version"]


def test_slug_does_not_collide_with_the_other_pop_culture_packs() -> None:
    bank = _loaded_bank()
    categories = bank.get_categories()
    for slug in (SLUG, *SIBLINGS):
        assert slug in categories
    meta = bank.get_pack_versions()
    assert meta[SLUG]["language"] == "fr"
    assert meta["pop-culture"]["language"] == "en"
    assert bank.get_question_count(SLUG) == len(_pack()["questions"])


def test_admin_offers_french_with_the_real_pack() -> None:
    pv = _loaded_bank().get_pack_versions()
    chips = views._render_language_chips(pv, default_lang="fr")
    assert 'class="chip active" data-value="fr"' in chips
    cards = views._render_category_chips(pv, default_lang="fr")
    assert f'data-value="{SLUG}"' in cards
    assert 'data-lang="fr"' in cards
    assert 'data-theme="popculture"' in cards
    assert f'data-count="{len(_pack()["questions"])}"' in cards
    assert 'data-value="de"' in chips and 'data-value="en"' in chips


def test_french_pool_is_playable_with_the_real_pack() -> None:
    pool = _loaded_bank().build_pool(category=SLUG, difficulty=None, language="fr")
    assert len(pool) == len(_pack()["questions"])
    assert all(q.id.startswith("pop_fr_") for q in pool)


def test_shape_and_mix() -> None:
    qs = _pack()["questions"]
    assert len(qs) == 160 + 4  # 4 picture questions (#1327)
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("pop_fr_") for i in ids)
    assert all(q["category"] == "Culture pop" for q in qs)
    assert len({q["question"] for q in qs}) == len(qs)
    estimates = [q for q in qs if q.get("type") == "estimate"]
    assert len(estimates) == 5
    for q in qs:
        assert q["difficulty"] in {"easy", "medium", "hard"}
        assert q["fun_fact"].strip()
        # Picture questions arrive in #1327; the pictures themselves are
        # guarded in test_pack_images_554.py, here only the shape.
        if "image_url" in q:
            assert q["image_url"].startswith(
                "/quizify/static/img/packs/popculture/"
            ), q["id"]
            assert q["reveal_style"] == "progressive", q["id"]
        if q.get("type") == "estimate":
            assert q["min"] <= q["answer"] <= q["max"], q["id"]
            continue
        assert len(q["answers"]) == 3
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        texts = [a["text"] for a in q["answers"]]
        assert len(set(texts)) == 3, q["id"]


def test_difficulty_mix_and_estimates_match_the_english_pack() -> None:
    def mix(qs: list[dict]) -> dict[str, int]:
        return {
            d: sum(q["difficulty"] == d for q in qs)
            for d in ("easy", "medium", "hard")
        }

    # The French pack was cut to the length of the other languages' packs,
    # whose count already includes their pictures, so its written questions
    # are what compares (#1327 added the pictures on top).
    fr = [q for q in _pack()["questions"] if not q.get("image_url")]
    en = _load("pop-culture")["questions"]
    assert mix(fr) == mix(en)
    fr_est = [q for q in fr if q.get("type") == "estimate"]
    for other in SIBLINGS:
        theirs = _load(other)["questions"]
        their_est = [q for q in theirs if q.get("type") == "estimate"]
        assert [(q["answer"], q["min"], q["max"]) for q in fr_est] == [
            (q["answer"], q["min"], q["max"]) for q in their_est
        ], other
    assert [fr.index(q) for q in fr_est] == [en.index(q) for q in en if q.get("type") == "estimate"]


def test_correct_answer_position_is_balanced() -> None:
    counts = [0, 0, 0]
    for q in _pack()["questions"]:
        if q.get("type") == "estimate":
            continue
        counts[next(i for i, a in enumerate(q["answers"]) if a["correct"])] += 1
    assert max(counts) - min(counts) <= 2, counts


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
