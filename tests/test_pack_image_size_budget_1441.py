"""No single pack picture may exceed the per-file budget (#1441).

Every phone and the TV fetch the same file at each picture question, so one
heavy picture is multiplied by the number of connected clients (84 files,
mean 99 KB, the worst one 339 KB x 21 clients = 7 MB in one burst). The five
files above 200 KB were re-encoded by ``scripts/shrink_pack_images.py`` with
their pixel dimensions untouched, so the TV keeps the full-size picture.

A new picture over the budget fails here; run the script to bring it under.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import shrink_pack_images  # noqa: E402

IMAGES = REPO / "custom_components" / "quizify" / "www" / "img" / "packs"


def test_budget_is_the_one_in_the_issue() -> None:
    assert shrink_pack_images.MAX_BYTES == 200_000


def test_no_pack_picture_is_over_the_per_file_budget() -> None:
    images = sorted(IMAGES.rglob("*.webp"))
    assert images, "no pack pictures found"
    heavy = [
        f"{p.relative_to(IMAGES)} ({p.stat().st_size} B)"
        for p in images
        if p.stat().st_size > shrink_pack_images.MAX_BYTES
    ]
    assert not heavy, (
        f"over {shrink_pack_images.MAX_BYTES} B: {heavy}; "
        "run python3 scripts/shrink_pack_images.py"
    )


def test_shrinking_keeps_the_full_size_dimensions() -> None:
    """The longest edge stays at the original size, so the TV is not downscaled."""
    for name in ("self-portrait-straw-hat", "wheat-field-cypresses"):
        data = (IMAGES / "picture-round" / f"{name}.webp").read_bytes()
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        # VP8 lossy bitstream: 14-bit width/height at offset 26/28.
        assert data[12:16] == b"VP8 "
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        assert max(width, height) >= 1100
