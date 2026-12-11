#!/usr/bin/env python3
"""Re-encode pack pictures that exceed the per-file budget (#1441).

Every phone and the TV fetch the same file at each picture question, so one
heavy picture is multiplied by the number of connected clients. The budget is
``MAX_BYTES`` per file (see ``tests/test_pack_image_size_budget_1441.py``). This
script brings an over-budget file under it by lowering the WebP quality in
steps, keeping the pixel dimensions: the TV still gets the full-size picture,
and no question, URL or credits row changes.

    python3 scripts/shrink_pack_images.py          # shrink what is over budget
    python3 scripts/shrink_pack_images.py --check  # list over-budget files, exit 1

Files at or under the budget are never touched, so running it twice is a no-op.
Needs ``dwebp`` and ``cwebp`` (libwebp) on PATH.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

#: Largest pack picture the repo accepts, in bytes.
MAX_BYTES = 200_000
#: Quality ladder tried in order; the first encode under the budget wins.
QUALITIES = (80, 75, 70, 65, 60, 55, 50)

IMAGES = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "quizify"
    / "www"
    / "img"
    / "packs"
)


def over_budget() -> list[Path]:
    return sorted(p for p in IMAGES.rglob("*.webp") if p.stat().st_size > MAX_BYTES)


def shrink(path: Path) -> int:
    """Re-encode ``path`` below the budget; return the new size in bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "src.png"
        out = Path(tmp) / "out.webp"
        subprocess.run(
            ["dwebp", str(path), "-o", str(png)],
            check=True,
            capture_output=True,
        )
        for quality in QUALITIES:
            subprocess.run(
                ["cwebp", "-q", str(quality), "-m", "6", str(png), "-o", str(out)],
                check=True,
                capture_output=True,
            )
            if out.stat().st_size <= MAX_BYTES:
                break
        else:
            raise SystemExit(f"{path.name}: still over budget at q={QUALITIES[-1]}")
        path.write_bytes(out.read_bytes())
    return path.stat().st_size


def main(argv: list[str]) -> int:
    todo = over_budget()
    if "--check" in argv:
        for p in todo:
            print(f"{p.relative_to(IMAGES)}: {p.stat().st_size} B > {MAX_BYTES} B")
        return 1 if todo else 0
    for p in todo:
        before = p.stat().st_size
        print(f"{p.relative_to(IMAGES)}: {before} -> {shrink(p)} B")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
