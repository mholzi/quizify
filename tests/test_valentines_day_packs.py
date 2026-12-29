"""Valentine's Day occasion packs in German, English, Spanish and French.

Pack-as-pack rules (duplicates, estimates, versions) are covered by the shared
tests; what is pinned here is the wiring and the shape every occasion pack
follows: the 1 to 14 February season window, identical in all four languages
and clear of every other seasonal pack, plus the pack shape itself.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from custom_components.quizify.game.questions import QuestionBank
from custom_components.quizify.game.seasons import (
    easter_sunday,
    is_in_season,
    parse_season,
    pick_active_season,
)

REPO = Path(__file__).resolve().parent.parent
QUESTIONS = REPO / "custom_components" / "quizify" / "questions"

PACKS = {
    "de": ("valentinstag-de", "valentinstag_de_", "Valentinstag"),
    "en": ("valentines-day-en", "valentines_day_en_", "Valentine's Day"),
    "es": ("san-valentin-es", "san_valentin_es_", "San Valentín"),
    "fr": ("saint-valentin-fr", "saint_valentin_fr_", "Saint-Valentin"),
}
WINDOW = ((2, 1), (2, 14))


LUNAR_NEW_YEAR = (
    "mondneujahr-de",
    "lunar-new-year-en",
    "ano-nuevo-lunar-es",
    "nouvel-an-lunaire-fr",
)

def _load(slug: str) -> dict:
    return json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))


def _bank() -> QuestionBank:
    bank = QuestionBank(questions_dir=QUESTIONS)
    bank.load_all_categories()
    return bank


@pytest.mark.parametrize("lang", PACKS)
def test_pack_declares_its_metadata(lang: str) -> None:
    slug, _, name = PACKS[lang]
    pack = _load(slug)
    assert pack["language"] == lang
    assert pack["theme"] == "trivia"
    assert pack["name"] == name
    versions = json.loads((QUESTIONS / "versions.json").read_text("utf-8"))
    assert versions[slug] == pack["version"]


@pytest.mark.parametrize("lang", PACKS)
def test_every_language_shares_the_february_window(lang: str) -> None:
    season = parse_season(_load(PACKS[lang][0])["season"])
    assert season is not None and season.label.strip()
    assert (season.start, season.end) == WINDOW


def test_picker_pins_the_pack_in_its_window_only() -> None:
    bank = _bank()
    for lang, (slug, _, _) in PACKS.items():
        library = {
            s: parse_season(meta.get("season"))
            for s, meta in bank.get_pack_versions().items()
            if meta.get("language") == lang
            # The Super Bowl pack (8-14 Feb, #1533) takes the 8-14 Feb week
            # from Valentine's; that arbitration lives in test_super_bowl_pack.
            and not s.startswith(
                ("karneval-", "mardi-gras-", "carnaval-", "super-bowl-")
            )
            # Lunar New Year (21 Jan - 20 Feb, #1629) ends later, so it never
            # takes a Valentine's day; arbitration: its own test file.
            and s not in LUNAR_NEW_YEAR
        }
        assert pick_active_season(library, date(2027, 2, 1)) == slug
        assert pick_active_season(library, date(2027, 2, 14)) == slug
        assert pick_active_season(library, date(2027, 1, 31)) is None
        assert pick_active_season(library, date(2027, 2, 15)) is None


def _full_library(lang: str) -> dict:
    return {
        s: parse_season(meta.get("season"))
        for s, meta in _bank().get_pack_versions().items()
        if meta.get("language") == lang
    }


def test_easter_sunday_known_dates() -> None:
    assert easter_sunday(2027) == date(2027, 3, 28)
    assert easter_sunday(2026) == date(2026, 4, 5)
    assert easter_sunday(2028) == date(2028, 4, 16)


@pytest.mark.parametrize(
    ("lang", "valentine", "carnival"),
    [
        ("de", "valentinstag-de", "karneval-de"),
        ("es", "san-valentin-es", "carnaval-es"),
        # English is pinned in test_super_bowl_pack: Super Bowl week joins there.
        ("fr", "saint-valentin-fr", "carnaval-fr"),
    ],
)
def test_carnival_beats_valentines_from_weiberfastnacht_to_ash_wednesday(
    lang: str, valentine: str, carnival: str
) -> None:
    library = _full_library(lang)
    # 2027: Easter 28 Mar -> Weiberfastnacht 4 Feb (-52), Ash Wednesday 10 Feb (-46).
    assert pick_active_season(library, date(2027, 2, 1)) == valentine
    assert pick_active_season(library, date(2027, 2, 3)) == valentine
    for day in (4, 7, 9, 10):
        assert pick_active_season(library, date(2027, 2, day)) == carnival
    # Valentine's keeps the rest of its window, carnival the tail after.
    assert pick_active_season(library, date(2027, 2, 11)) == valentine
    assert pick_active_season(library, date(2027, 2, 14)) == valentine
    # After the carnival days the sooner-ending Lunar New Year (#1629) leads
    # until 20 February, then carnival has its tail.
    assert pick_active_season(library, date(2027, 2, 15)) in LUNAR_NEW_YEAR
    assert pick_active_season(library, date(2027, 2, 21)) == carnival
    # Late Easter 2038 (25 Apr): carnival priority is 5-11 Mar, no Valentine overlap.
    assert pick_active_season(library, date(2038, 3, 8)) == carnival
    assert pick_active_season(library, date(2038, 2, 10)) == valentine


def test_priority_is_data_driven_and_optional() -> None:
    assert parse_season(_load("valentinstag-de")["season"]).priority_easter is None
    assert parse_season(_load("karneval-de")["season"]).priority_easter == (-52, -46)
    bad = {"start": "01-29", "end": "03-10", "label": "x", "priority_easter": "no"}
    assert parse_season(bad).priority_easter is None


def test_priority_survives_pack_metadata_and_mixed_filter() -> None:
    bank = _bank()
    meta = bank.get_pack_versions()["karneval-de"]["season"]
    assert meta["priority_easter"] == [-52, -46]
    # Mixed mode (#1433) filters on window membership only: unchanged.
    assert bank._pack_in_season("karneval-de", date(2027, 2, 5))
    assert bank._pack_in_season("valentinstag-de", date(2027, 2, 5))


def test_window_overlaps_no_other_seasonal_pack() -> None:
    mine = parse_season(_load("valentinstag-de")["season"])
    for path in QUESTIONS.glob("*.json"):
        # Carnival is movable (Ash Wednesday: 4 Feb - 10 Mar), so its window
        # must overlap February; the picker arbitrates by soonest-ending.
        if path.stem == "versions" or path.stem in {p[0] for p in PACKS.values()}:
            continue
        if path.stem.startswith(("karneval-", "mardi-gras-", "carnaval-")):
            continue
        # Super Bowl week (8-14 Feb, #1533) overlaps the 14 February end by
        # design: both packs end that day, so the picker breaks the tie by slug
        # and the Super Bowl pack wins that week. Valentine's is still pinned
        # 1-7 Feb; tests/test_super_bowl_pack.py pins the arbitration.
        if path.stem == "super-bowl-en":
            continue
        # Lunar New Year spans the whole stretch the holiday can fall in
        # (#1629); it ends later than 14 February, so Valentine's stays pinned.
        if path.stem in LUNAR_NEW_YEAR:
            continue
        other = parse_season(json.loads(path.read_text("utf-8")).get("season"))
        if other is None:
            continue
        for day in (date(2027, 2, 1), date(2027, 2, 14)):
            assert not is_in_season(other, day), path.stem
    assert mine is not None


@pytest.mark.parametrize("lang", PACKS)
def test_shape_and_mix(lang: str) -> None:
    slug, prefix, name = PACKS[lang]
    qs = _load(slug)["questions"]
    assert len(qs) == 160
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    assert all(i.startswith(prefix) for i in ids)
    assert all(q["category"] == name for q in qs)
    assert len({q["question"] for q in qs}) == len(qs)
    assert len([q for q in qs if q.get("type") == "estimate"]) == 5
    for q in qs:
        assert q["difficulty"] in {"easy", "medium", "hard"}
        assert q["fun_fact"].strip()
        assert "image_url" not in q
        if q.get("type") == "estimate":
            assert q["min"] <= q["answer"] <= q["max"], q["id"]
            continue
        assert len(q["answers"]) == 3
        assert sum(a["correct"] for a in q["answers"]) == 1, q["id"]
        assert len({a["text"] for a in q["answers"]}) == 3, q["id"]


@pytest.mark.parametrize("lang", PACKS)
def test_texts_use_straight_apostrophes(lang: str) -> None:
    raw = (QUESTIONS / f"{PACKS[lang][0]}.json").read_text(encoding="utf-8")
    assert "’" not in raw


@pytest.mark.parametrize("lang", PACKS)
def test_correct_answer_position_is_balanced(lang: str) -> None:
    counts = [0, 0, 0]
    for q in _load(PACKS[lang][0])["questions"]:
        if q.get("type") == "estimate":
            continue
        counts[next(i for i, a in enumerate(q["answers"]) if a["correct"])] += 1
    assert max(counts) - min(counts) <= 2, counts


@pytest.mark.parametrize("lang", PACKS)
def test_pool_is_playable(lang: str) -> None:
    slug, prefix, _ = PACKS[lang]
    pool = _bank().build_pool(category=slug, difficulty=None, language=lang)
    assert len(pool) == 160
    assert all(q.id.startswith(prefix) for q in pool)
