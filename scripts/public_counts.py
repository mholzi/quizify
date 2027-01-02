#!/usr/bin/env python3
"""The figures Quizify claims in public, counted from the packs (#987).

Four surfaces quote how much content ships: ``README.md``, the repository
description on GitHub, the landing page on the ``gh-pages`` branch, and the
release notes. Only the README was ever recounted at release time; the other
three were written once and carried forward. On 21.09.2026 they still said
**4,740 questions across 36 packs** while the repository held 5,796 across 45 —
the World Cup packs had grown to 160 each (#975) and three seasonal themes had
shipped since, so the line a stranger reads first in GitHub search, in HACS and
on the homepage undersold the project by a thousand questions.

Carrying a number forward is the failure. This script counts, so the release
step can paste rather than remember:

    python3 scripts/public_counts.py            # human-readable
    python3 scripts/public_counts.py --json     # for scripting

``--check`` compares the README against the packs and exits non-zero on drift;
``tests/test_docs_pack_counts.py`` already enforces that pairing in CI, and this
flag is the same check in a form a release run can call by hand.

The theme table is grouped by the three language siblings of one theme, which is
how the landing page lists them — a theme is a row there, not a file.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_PACKS = _REPO / "custom_components" / "quizify" / "questions"
_README = _REPO / "README.md"

# One entry per theme: the pack files that carry its languages (de, en, es,
# then optional fourth and fifth slots for fr and nl; a missing slot counts as
# zero). Kept
# explicit rather than derived from filenames — `sport-de`/`sport-en`/
# `deportes-es` share no stem, and guessing would silently drop a language.
THEMES: list[tuple[str, tuple[str, ...]]] = [
    ("Geographie / Geography",
     ("geographie", "geography", "geografia-es", "geographie-fr",
      "geografie-nl")),
    ("Tiere & Natur / Animals & Nature",
     ("tiere-natur", "animals-nature", "naturaleza-es", "animaux-nature-fr",
      "dieren-natuur-nl")),
    ("Popkultur / Pop Culture",
     ("popkultur", "pop-culture", "cultura-pop-es", "culture-pop-fr",
      "popcultuur-nl")),
    ("Sport",
     ("sport-de", "sport-en", "deportes-es", "sport-fr",
      "sport-nl")),
    ("Musik / Music",
     ("musik-de", "music-en", "musica-es", "musique-fr",
      "muziek-nl")),
    ("Wissenschaft / Science",
     ("wissenschaft-de", "science-en", "ciencia-es", "sciences-fr",
      "wetenschap-nl")),
    ("Geschichte / History",
     ("geschichte-de", "history-en", "historia-es", "histoire-fr",
      "geschiedenis-nl")),
    ("Essen & Trinken / Food & Drink",
     ("essen-de", "food-en", "comida-es", "cuisine-fr",
      "eten-drinken-nl")),
    ("Technik / Technology",
     ("technik-de", "tech-en", "tecnologia-es", "technologie-fr",
      "techniek-nl")),
    ("Film & Serien / Film & TV",
     ("film-serien-de", "film-tv-en", "cine-series-es", "cinema-series-fr",
      "film-tv-nl")),
    ("Kunst & Literatur / Art & Literature",
     ("kunst-literatur-de", "art-literature-en", "arte-literatura-es",
      "arts-litterature-fr")),
    ("Mythologie & Sagen / Mythology & Legends",
     ("mythologie-sagen-de", "mythology-legends-en", "mitologia-leyendas-es",
      "mythologie-legendes-fr")),
    ("Videospiele / Video Games",
     ("videospiele-de", "video-games-en", "videojuegos-es",
      "jeux-video-fr")),
    ("Kinder & Familie / Kids & Family",
     ("kinder-familie-de", "kids-family-en", "ninos-familia-es",
      "enfants-famille-fr",
      "kinderen-gezin-nl")),
    ("Weltmeisterschaft / World Cup",
     ("weltmeisterschaft", "world-cup", "copa-mundial-es",
      "coupe-du-monde-fr")),
    ("Bilderrätsel / Picture Round",
     ("bilderraetsel-de", "picture-round-en", "imagenes-es", "images-fr")),
    ("Schätzfragen / Estimation",
     ("schaetzfragen-de", "estimation-en", "estimacion-es", "estimation-fr")),
    ("Weihnachten / Christmas",
     ("weihnachten-de", "christmas-en", "navidad-es", "noel-fr")),
    ("Halloween",
     ("halloween-de", "halloween-en", "halloween-es", "halloween-fr")),
    ("Sankt Martin", ("sankt-martin-de", "", "")),
    ("Silvester / New Year's Eve",
     ("silvester-de", "new-years-eve-en", "nochevieja-es",
      "nouvel-an-fr")),
    ("Valentinstag / Valentine's Day",
     ("valentinstag-de", "valentines-day-en", "san-valentin-es",
      "saint-valentin-fr")),
    ("Karneval / Mardi Gras / Carnaval",
     ("karneval-de", "mardi-gras-en", "carnaval-es", "carnaval-fr",
      "carnaval-nl")),
    ("Mondneujahr / Lunar New Year",
     ("mondneujahr-de", "lunar-new-year-en", "ano-nuevo-lunar-es",
      "nouvel-an-lunaire-fr")),
    ("K-Pop", ("k-pop-de", "k-pop-en", "k-pop-es", "k-pop-fr")),
    ("Monarchie-Tratsch / Royal Gossip", ("monarchie-tratsch-de", "", "")),
    # English only (#1109): an empty slot counts as zero and is not "missing".
    ("Thanksgiving", ("", "thanksgiving-en", "")),
    ("Super Bowl", ("", "super-bowl-en", "")),
]


def pack_counts() -> dict[str, int]:
    """Questions per pack file, excluding the version registry."""
    out: dict[str, int] = {}
    for path in sorted(_PACKS.glob("*.json")):
        if path.name == "versions.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        out[path.stem] = len(data.get("questions", []))
    return out


def summary() -> dict[str, object]:
    counts = pack_counts()
    listed = {name for _, names in THEMES for name in names if name}
    # A pack that no theme lists would vanish from the table while still
    # counting towards the total — that mismatch is worth surfacing, not
    # smoothing over.
    unlisted = sorted(set(counts) - listed)
    missing = sorted(listed - set(counts))
    return {
        "packs": len(counts),
        "questions": sum(counts.values()),
        "themes": len(THEMES),
        "languages": 5,
        "per_theme": [
            {"theme": theme, "de": counts.get(names[0], 0),
             "en": counts.get(names[1], 0), "es": counts.get(names[2], 0),
             "fr": counts.get(names[3], 0) if len(names) > 3 else 0,
             "nl": counts.get(names[4], 0) if len(names) > 4 else 0}
            for theme, names in THEMES
        ],
        "unlisted_packs": unlisted,
        "missing_packs": missing,
    }


def readme_claim() -> tuple[int, int] | None:
    """The questions/packs pair the README states, or None if unparsable."""
    text = _README.read_text(encoding="utf-8")
    m = re.search(r"([\d,]+) questions across (\d+) themed packs", text)
    if not m:
        return None
    return int(m.group(1).replace(",", "")), int(m.group(2))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if the README disagrees with the packs")
    args = ap.parse_args(argv)

    s = summary()
    rows: list[dict[str, object]] = s["per_theme"]  # type: ignore[assignment]
    unlisted: list[str] = s["unlisted_packs"]  # type: ignore[assignment]
    missing: list[str] = s["missing_packs"]  # type: ignore[assignment]
    if args.json:
        json.dump(s, sys.stdout, ensure_ascii=False, indent=2)
        print()
    else:
        print(f"{s['questions']:,} questions across {s['packs']} themed packs "
              f"in {s['themes']} themes, {s['languages']} languages")
        for row in rows:
            print(f"  {row['theme']:36s} {row['de']:4d} {row['en']:4d} {row['es']:4d} {row['fr']:4d} {row['nl']:4d}")
        if unlisted:
            print("  ! packs in no theme:", ", ".join(unlisted))
        if missing:
            print("  ! themes naming a missing pack:", ", ".join(missing))

    if args.check:
        claim = readme_claim()
        if claim is None:
            print("README does not state a questions/packs pair", file=sys.stderr)
            return 1
        if claim != (s["questions"], s["packs"]):
            print(f"README says {claim[0]:,}/{claim[1]}, packs say "
                  f"{s['questions']:,}/{s['packs']}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
