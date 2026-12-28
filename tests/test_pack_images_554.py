"""Image questions inside ordinary packs (#554).

Until #554 pictures lived only in packs that are nothing *but* pictures (#537).
These five per pack sit inside a 150-question themed pack, which changes what
can go wrong: the pack still loads, the questions still play, and a broken
picture simply never shows up in the 3% of draws that would have revealed it.

So the guards here are the same shape as the picture-round ones — the link
between question and file, both languages carrying the same set, no orphaned
weight in a repository every install downloads — plus the two rules that only
matter once a pack is mixed:

* a question that declares ``reveal_style`` must actually have an image, since
  an unblur with nothing to unblur is the trap #434 sat on;
* the text questions around them must stay untouched.

The nature pair was the pilot; geography and history followed. Rather than copy
a hundred lines per pair, the pairs are a registry and every guard runs over all
of them — a new pack pair is one ``ImageSet`` entry, and it inherits the whole
checklist instead of whatever its author remembers to repeat.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.test_pack_image_licences_795 import parse_credits

REPO = Path(__file__).resolve().parent.parent
COMPONENT = REPO / "custom_components" / "quizify"
QUESTIONS = COMPONENT / "questions"
IMAGES = COMPONENT / "www" / "img" / "packs"


@dataclass(frozen=True)
class ImageSet:
    """One theme's packs and the folder of pictures they all share.

    Started as a pair; the Spanish packs join their theme as a third member
    rather than getting a folder of their own, which is the whole reason the
    six of them cost question text and no licence work at all. The French
    packs are the fourth member for the same reason (#1327).
    """

    folder: str
    packs: tuple[str, ...]
    text_question_floor: int
    image_questions: int = 5

    @property
    def image_dir(self) -> Path:
        return IMAGES / self.folder

    @property
    def prefix(self) -> str:
        return f"/quizify/static/img/packs/{self.folder}/"


PACK_SETS = (
    ImageSet(
        "nature",
        (
            "tiere-natur.json",
            "animals-nature.json",
            "naturaleza-es.json",
            "animaux-nature-fr.json",
            "dieren-natuur-nl.json",
        ),
        # 149 -> 147: the English pack lost off-topic physics and word-origin
        # questions on purpose (#1054).
        147,
    ),
    ImageSet(
        "geography",
        (
            "geographie.json",
            "geography.json",
            "geografia-es.json",
            "geographie-fr.json",
            "geografie-nl.json",
        ),
        149,
    ),
    ImageSet(
        "history",
        (
            "geschichte-de.json",
            "history-en.json",
            "historia-es.json",
            "histoire-fr.json",
            "geschiedenis-nl.json",
        ),
        149,
    ),
    ImageSet(
        "science",
        (
            "wissenschaft-de.json",
            "science-en.json",
            "ciencia-es.json",
            "sciences-fr.json",
            "wetenschap-nl.json",
        ),
        150,
    ),
    ImageSet(
        "tech",
        (
            "technik-de.json",
            "tech-en.json",
            "tecnologia-es.json",
            "technologie-fr.json",
            "techniek-nl.json",
        ),
        150,
    ),
    ImageSet(
        "food",
        (
            "essen-de.json",
            "food-en.json",
            "comida-es.json",
            "cuisine-fr.json",
            "eten-drinken-nl.json",
        ),
        150,
    ),
    # Three sets carry fewer than five. A picture whose licence stops at a
    # border cannot ship (#793, #794, #739, #817), and where no
    # worldwide-public-domain replacement was found the question stayed and
    # lost its picture — which is what #739 asked for. The count is per set so
    # that a picture going missing for any other reason still fails.
    #
    # The World Cup set is down to one. Free photography of the first four
    # tournaments is held almost entirely by South American state archives,
    # whose releases carry a national tag and nothing wider (#817); three of
    # its four questions are now text questions, and the fourth shows the
    # Estadio Centenario as it stands today rather than in 1930.
    ImageSet(
        "sport",
        (
            "sport-de.json",
            "sport-en.json",
            "deportes-es.json",
            "sport-fr.json",
            "sport-nl.json",
        ),
        148, 4,
    ),
    ImageSet(
        "worldcup",
        (
            "weltmeisterschaft.json",
            "world-cup.json",
            "copa-mundial-es.json",
            "coupe-du-monde-fr.json",
        ),
        99,
        1,
    ),
    ImageSet(
        "music",
        (
            "musik-de.json",
            "music-en.json",
            "musica-es.json",
            "musique-fr.json",
            "muziek-nl.json",
        ),
        150,
    ),
    ImageSet(
        "popculture",
        (
            "popkultur.json",
            "pop-culture.json",
            "cultura-pop-es.json",
            "culture-pop-fr.json",
            "popcultuur-nl.json",
        ),
        # 149 -> 144 -> 132: twelve English questions that duplicate a fact
        # already asked in a fitting pack, then twelve more off-topic ones,
        # were removed on purpose (#1054).
        132,
        4,
    ),
)

# (set, pack) for the guards that look at one pack at a time.
PACKS = [(s, name) for s in PACK_SETS for name in s.packs]

# pytest hands an ids callable one argvalue at a time, so with two argnames a
# callable cannot see the pair. Explicit id lists keep the readable names.
SET_IDS = [s.folder for s in PACK_SETS]
PACK_IDS = [f"{s.folder}/{name}" for s, name in PACKS]


def _pack(name: str) -> dict:
    return json.loads((QUESTIONS / name).read_text(encoding="utf-8"))


def _image_questions(iset: ImageSet, name: str) -> list[dict]:
    return [q for q in _pack(name)["questions"] if q.get("image_url")]


@pytest.mark.parametrize("iset,name", PACKS, ids=PACK_IDS)
def test_the_pack_carries_its_image_questions(iset: ImageSet, name: str) -> None:
    """The ask was five per pack — count it rather than trust the diff. Three
    sets are down to four; see the registry for why."""
    assert len(_image_questions(iset, name)) == iset.image_questions


@pytest.mark.parametrize("iset,name", PACKS, ids=PACK_IDS)
def test_every_image_question_points_at_a_file_that_exists(iset: ImageSet, name: str) -> None:
    for q in _image_questions(iset, name):
        url = q["image_url"]
        assert url.startswith(iset.prefix), f"{q['id']} points outside the pack: {url}"
        assert (iset.image_dir / url[len(iset.prefix):]).is_file(), f"{q['id']} → missing {url}"


@pytest.mark.parametrize("iset,name", PACKS, ids=PACK_IDS)
def test_a_reveal_style_never_stands_without_an_image(iset: ImageSet, name: str) -> None:
    """The #434 trap: a progressive reveal with nothing to unblur."""
    for q in _pack(name)["questions"]:
        if q.get("reveal_style"):
            assert q.get("image_url"), f"{q['id']} declares a reveal style but no image"


@pytest.mark.parametrize("iset", PACK_SETS, ids=SET_IDS)
def test_every_language_uses_the_same_pictures(iset: ImageSet) -> None:
    """A picture asked in German but not in English is a silent gap — and the
    whole reason a theme is cheaper than its packs counted separately is that
    they share the images. Spanish is held to the same rule."""
    sets = [{q["image_url"] for q in _image_questions(iset, name)} for name in iset.packs]
    assert all(s == sets[0] for s in sets), f"{iset.folder}: languages disagree on pictures"


@pytest.mark.parametrize("iset", PACK_SETS, ids=SET_IDS)
def test_no_image_is_shipped_without_a_question(iset: ImageSet) -> None:
    """Dead weight in a repository every install downloads."""
    used = {q["image_url"][len(iset.prefix):] for q in _image_questions(iset, iset.packs[0])}
    on_disk = {p.name for p in iset.image_dir.glob("*.webp")}
    assert on_disk == used, f"unused images in {iset.folder}: {sorted(on_disk - used)}"


@pytest.mark.parametrize("iset", PACK_SETS, ids=SET_IDS)
def test_every_image_is_credited_with_a_verifiable_source(iset: ImageSet) -> None:
    """Every picture has a row, and every row names a licence template.

    This used to assert that the strings "Public domain" and "file record"
    appeared *somewhere* in the file, which is how five images that were public
    domain in the United States only got through it (#795). What the templates
    mean is now checked per row in test_pack_image_licences_795.py; what is
    checked here is the link between the folder and the table.
    """
    rows = {row.image: row for row in parse_credits(iset.image_dir / "credits.md")}
    for image in sorted(iset.image_dir.glob("*.webp")):
        assert image.name in rows, f"{image.name} is not recorded in credits.md"
        assert rows[image.name].templates, f"{image.name} has no licence template recorded"


@pytest.mark.parametrize("iset,name", PACKS, ids=PACK_IDS)
def test_the_text_questions_are_untouched(iset: ImageSet, name: str) -> None:
    """Five added, none replaced — the open question in #554, answered by
    keeping every question that was already in the pack."""
    plain = [q for q in _pack(name)["questions"] if not q.get("image_url")]
    assert len(plain) >= iset.text_question_floor, f"{name} lost text questions: {len(plain)} left"


@pytest.mark.parametrize("iset", PACK_SETS, ids=SET_IDS)
def test_images_stay_within_a_sane_budget(iset: ImageSet) -> None:
    """HACS downloads the whole repository on every install. Five pictures per
    pack across 30 packs is the part of #554 that has to stay bounded."""
    total_kb = sum(p.stat().st_size for p in iset.image_dir.glob("*.webp")) / 1024
    assert total_kb < 1024, f"{iset.folder} images grew to {total_kb:.0f} KB"


# The picture-round packs (#537) are pictures all the way down and carry their
# own guards in test_picture_round_537.py. They live in the same tree, so the
# registry check below has to know they are somebody else's business.
NOT_A_PACK_PAIR = {"picture-round"}


def test_no_pack_folder_is_missing_from_the_registry() -> None:
    """A pair added on disk but not here would ship unguarded — which is the
    failure mode a registry invites and the reason this test exists."""
    on_disk = {p.name for p in IMAGES.iterdir() if p.is_dir()} - NOT_A_PACK_PAIR
    assert on_disk == {s.folder for s in PACK_SETS}
