"""French theme packs carry the same picture questions as the other languages (#1327).

German, English and Spanish each carry 44 picture questions inside their ten
theme packs. French shipped with none outside the Picture Round pack, so a
French game never showed a picture unless the host picked that pack. The
registry in ``test_pack_images_554.py`` guards the files and the shared picture
set; this module guards what only the French entries can get wrong: that they
mirror the English question one for one (same picture, difficulty and correct
answer position), are real French text, and have not collided with an id.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
QUESTIONS = REPO / "custom_components" / "quizify" / "questions"

# French pack -> English pack it mirrors, and the number of pictures.
PAIRS = {
    "geographie-fr": ("geography", 5),
    "histoire-fr": ("history-en", 5),
    "cuisine-fr": ("food-en", 5),
    "musique-fr": ("music-en", 5),
    "sciences-fr": ("science-en", 5),
    "technologie-fr": ("tech-en", 5),
    "animaux-nature-fr": ("animals-nature", 5),
    "sport-fr": ("sport-en", 4),
    "culture-pop-fr": ("pop-culture", 4),
    "coupe-du-monde-fr": ("world-cup", 1),
}


def _pictures(slug: str) -> list[dict]:
    data = json.loads((QUESTIONS / f"{slug}.json").read_text(encoding="utf-8"))
    return [q for q in data["questions"] if q.get("image_url")]


def test_forty_four_french_picture_questions_in_ten_packs() -> None:
    assert sum(len(_pictures(fr)) for fr in PAIRS) == 44


@pytest.mark.parametrize("fr", PAIRS)
def test_french_pictures_mirror_the_english_ones(fr: str) -> None:
    en, count = PAIRS[fr]
    french, english = _pictures(fr), _pictures(en)
    assert len(french) == len(english) == count
    # Same picture order, same difficulty, same position of the right answer.
    assert [q["image_url"] for q in french] == [q["image_url"] for q in english]
    assert [q["difficulty"] for q in french] == [q["difficulty"] for q in english]
    for fq, eq in zip(french, english, strict=True):
        mine = [a["correct"] for a in fq["answers"]]
        assert mine == [a["correct"] for a in eq["answers"]]
        assert fq["reveal_style"] == eq["reveal_style"]


@pytest.mark.parametrize("fr", PAIRS)
def test_french_picture_entries_are_translated_and_unique(fr: str) -> None:
    data = json.loads((QUESTIONS / f"{fr}.json").read_text(encoding="utf-8"))
    ids = [q["id"] for q in data["questions"]]
    assert len(ids) == len(set(ids))
    english = {q["question"] for q in _pictures(PAIRS[fr][0])}
    for q in _pictures(fr):
        assert q["question"] not in english, q["id"]
        assert q["question"].endswith(" ?"), q["id"]
        assert q["fun_fact"].strip()
        assert q["category"] == data["questions"][0]["category"]
