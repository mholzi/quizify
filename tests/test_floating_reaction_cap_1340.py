"""Floating reactions are capped per surface and carry no will-change (#1340)."""

from __future__ import annotations

import re
from pathlib import Path
from tests.admin_sources import ADMIN_SOURCES, read_js

import pytest

WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"

# (js file, cap) per surface; the phone is also checked in the built bundle.
SURFACES = {
    "dashboard.js": 24,
    "admin.js": 12,
    "player-core.js": 12,
}
FLOATER_RULES = {
    "css/src/10-tv.css": r"\.dashboard-floating-reaction\s*\{[^}]*\}",
    "css/src/06-admin.css": r"\.floating-reaction-board\s*\{[^}]*\}",
    "css/src/07-player.css": r"\.floating-reaction\s*\{[^}]*\}",
    "css/tv.css": r"\.dashboard-floating-reaction\s*\{[^}]*\}",
    "css/styles.css": r"\.floating-reaction(?:-board)?\s*\{[^}]*\}",
}


@pytest.mark.parametrize("name,cap", sorted(SURFACES.items()))
def test_cap_constant_and_oldest_drop(name: str, cap: int) -> None:
    src = read_js(name)
    assert re.search(rf"MAX_FLOATING_REACTIONS = {cap};", src)
    assert re.search(
        r"while \(\w+(?:\.\w+)?\.children\.length >= MAX_FLOATING_REACTIONS\) \{\s*"
        r"\w+(?:\.\w+)?\.removeChild\(\w+(?:\.\w+)?\.firstChild\);",
        src,
    ), f"{name} must drop the oldest floater when at the cap"


def test_player_bundle_carries_the_cap() -> None:
    bundle = (WWW / "js" / "player.bundle.js").read_text(encoding="utf-8")
    assert "MAX_FLOATING_REACTIONS = 12;" in bundle


@pytest.mark.parametrize("path,pattern", sorted(FLOATER_RULES.items()))
def test_floater_rules_have_no_will_change(path: str, pattern: str) -> None:
    css = (WWW / path).read_text(encoding="utf-8")
    rules = re.findall(pattern, css)
    assert rules, f"{path} lost its floater rule"
    for rule in rules:
        assert "will-change" not in rule, f"{path}: {rule}"
