"""Guard for #1344: the three god objects must not grow.

``websocket.py``, ``game/state.py`` and ``www/js/admin.js`` keep collecting
code. This test caps each at its current line count. The numbers may only go
DOWN: when you move code out of one of these files, lower its cap here.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "custom_components/quizify"

# Only ever lower these. (state.py was 3026 before the PowerUpController
# split, 2831 before the out-of-scoring and round-close splits, 2526 before the
# end-game and team-roster splits, 2327 before the auto-advance split,
# 2268 before the submit-path split.
# websocket.py was 1933 before the #1343 delegate removal.
# admin.js was 5736 before the pack-news panel moved to www/js/admin/pack-news.js,
# 5536 before the house panel moved to www/js/admin/house.js, 4625 before the
# live-control panel moved to www/js/admin/live-control.js, 3487 before the setup
# panel moved to www/js/admin/setup.js.)
MAX_LINES = {
    "server/websocket.py": 1473,
    "game/state.py": 1921,
    "www/js/admin.js": 1726,
}


def test_god_objects_do_not_grow() -> None:
    """Each tracked file stays at or below its cap."""
    over = {}
    for rel, cap in MAX_LINES.items():
        lines = len((ROOT / rel).read_text(encoding="utf-8").splitlines())
        if lines > cap:
            over[rel] = f"{lines} > {cap}"
    assert not over, (
        f"God objects grew (#1344): {over}. Move code into its own module "
        "instead, or, if you split code out, lower the cap in this test."
    )
