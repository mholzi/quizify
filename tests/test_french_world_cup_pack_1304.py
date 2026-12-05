"""The nineteenth French question pack, World Cup (#1304).

French UI landed in #1261 and the first packs followed. The World Cup pack is
a seasonal pack, so besides the content rules every pack follows (no answer in
the title, estimates inside their range, pictures only where #1327 put them) these tests pin that it
carries the same 1 June to 31 July window as the German, English and Spanish
packs, that the featured-pack picker pins it for a French host in season, and
that it shares the five estimate facts of its siblings in the same order.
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
SLUG = "coupe-du-monde-fr"
SIBLINGS = ("weltmeisterschaft", "world-cup", "copa-mundial-es")
PREFIX = "coupe_du_monde_fr_"


def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


def _pack() -> dict:
    return _load(SLUG)


def _loaded_bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


def test_pack_declares_french_world_cup() -> None:
    pack = _pack()
    assert pack["language"] == "fr"
    assert pack["theme"] == "worldcup"
    assert pack["name"] == "Coupe du Monde"
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[SLUG] == pack["version"]


def test_season_window_matches_the_other_world_cup_packs() -> None:
    mine = parse_season(_pack()["season"])
    assert mine is not None and mine.label.strip()
    for other in SIBLINGS:
        theirs = parse_season(_load(other)["season"])
        assert theirs is not None
        assert (mine.start, mine.end) == (theirs.start, theirs.end), other


def test_pack_is_in_season_in_june_and_july_only() -> None:
    season = parse_season(_pack()["season"])
    assert season is not None
    assert is_in_season(season, date(2026, 6, 1))
    assert is_in_season(season, date(2026, 7, 15))
    assert is_in_season(season, date(2026, 7, 31))
    assert not is_in_season(season, date(2026, 5, 31))
    assert not is_in_season(season, date(2026, 8, 1))
    assert not is_in_season(season, date(2026, 12, 31))


def test_picker_pins_the_french_pack_in_season_and_not_around_it() -> None:
    """The same call the featured-pack view makes, over the French library."""
    bank = _loaded_bank()
    library = {
        slug: parse_season(meta.get("season"))
        for slug, meta in bank.get_pack_versions().items()
        if meta.get("language") == "fr"
    }
    assert pick_active_season(library, date(2026, 6, 20)) == SLUG
    assert pick_active_season(library, date(2026, 7, 19)) == SLUG
    assert pick_active_season(library, date(2026, 12, 10)) == "noel-fr"
    assert pick_active_season(library, date(2026, 12, 30)) == "nouvel-an-fr"
    assert pick_active_season(library, date(2026, 9, 15)) is None


def test_season_reaches_the_pack_metadata() -> None:
    meta = _loaded_bank().get_pack_versions()[SLUG]
    assert meta["language"] == "fr"
    assert meta["season"]["start"] == "06-01"
    assert meta["season"]["end"] == "07-31"


def test_slug_does_not_collide_with_the_other_world_cup_packs() -> None:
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
    assert 'data-theme="worldcup"' in cards
    assert 'data-value="de"' in chips and 'data-value="en"' in chips


def test_french_pool_is_playable_with_the_real_pack() -> None:
    pool = _loaded_bank().build_pool(category=SLUG, difficulty=None, language="fr")
    assert len(pool) == len(_pack()["questions"])
    assert all(q.id.startswith(PREFIX) for q in pool)


def test_shape_and_mix() -> None:
    qs = _pack()["questions"]
    assert len(qs) == 160 + 1  # 1 picture questions (#1327)
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    assert all(i.startswith(PREFIX) for i in ids)
    assert all(q["category"] == "Coupe du Monde" for q in qs)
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
                "/quizify/static/img/packs/worldcup/"
            ), q["id"]
            assert q["reveal_style"] == "progressive", q["id"]
        if q.get("type") == "estimate":
            assert q["min"] <= q["answer"] <= q["max"], q["id"]
            assert q["unit"].strip()
            continue
        assert len(q["answers"]) == 3
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        texts = [a["text"] for a in q["answers"]]
        assert len(set(texts)) == 3, q["id"]


def test_difficulty_mix_and_estimates_match_the_spanish_pack() -> None:
    def mix(qs: list[dict]) -> dict[str, int]:
        return {
            d: sum(q["difficulty"] == d for q in qs) for d in ("easy", "medium", "hard")
        }

    # The French pack was cut to the length of the other languages' packs,
    # whose count already includes their pictures, so its written questions
    # are what compares (#1327 added the pictures on top).
    fr = [q for q in _pack()["questions"] if not q.get("image_url")]
    spanish = _load("copa-mundial-es")["questions"]
    assert mix(fr) == mix(spanish)
    for other in SIBLINGS:
        theirs = _load(other)["questions"]
        fr_est = [q for q in fr if q.get("type") == "estimate"]
        their_est = [q for q in theirs if q.get("type") == "estimate"]
        assert [(q["answer"], q["min"], q["max"], q["difficulty"]) for q in fr_est] == [
            (q["answer"], q["min"], q["max"], q["difficulty"]) for q in their_est
        ], other
    assert [fr.index(q) for q in fr_est] == [
        spanish.index(q) for q in [q for q in spanish if q.get("type") == "estimate"]
    ]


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
                core = core[len(article) :]
        if len(core) >= 5:
            assert core not in q["question"].lower(), (q["id"], correct)
