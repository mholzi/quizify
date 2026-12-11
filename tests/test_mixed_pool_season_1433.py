"""Mixed mode skips packs whose season window is not active (#1433)."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.quizify.game.questions import (  # noqa: E402
    Question,
    QuestionBank,
)

XMAS = {"start": "12-01", "end": "12-31", "label": "Xmas"}
HALLOWEEN = {"start": "10-15", "end": "11-02", "label": "Halloween"}


def _bank() -> QuestionBank:
    bank = QuestionBank()
    for slug, season in (("xmas", XMAS), ("halloween", HALLOWEEN), ("plain", None)):
        bank._categories[slug] = [
            Question(id=f"{slug}-{i}", question="q", category=slug) for i in range(3)
        ]
        bank._pack_versions[slug] = {"season": season} if season else {}
    return bank


def _cats(pool: list[Question]) -> set[str]:
    return {q.category for q in pool}


def test_mixed_skips_out_of_season_packs() -> None:
    pool = _bank().build_pool(today=date(2026, 12, 24))
    assert _cats(pool) == {"xmas", "plain"}


def test_mixed_keeps_windowless_packs_out_of_season_everywhere() -> None:
    pool = _bank().build_pool(today=date(2026, 6, 1))
    assert _cats(pool) == {"plain"}


def test_explicit_out_of_season_pack_still_works() -> None:
    bank = _bank()
    today = date(2026, 12, 24)
    assert _cats(bank.build_pool(category="halloween", today=today)) == {"halloween"}
    assert _cats(bank.build_pool(categories=["halloween"], today=today)) == {
        "halloween"
    }


def test_mixed_falls_back_when_every_pack_is_out_of_season() -> None:
    bank = _bank()
    del bank._categories["plain"]
    pool = bank.build_pool(today=date(2026, 6, 1))
    assert _cats(pool) == {"xmas", "halloween"}
