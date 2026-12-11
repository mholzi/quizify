"""#1495 — the setup hero card must not flash the static World Cup markup.

``admin.html`` ships the hero card with World Cup copy as a no-JS skeleton. The
card is revealed by ``syncHeroFeatureCardState`` once ``/featured-pack``
resolved (and stays hidden if it fails), so the markup must start hidden.
"""

from __future__ import annotations

import re
from pathlib import Path

_WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"


def test_hero_feature_card_starts_hidden_in_static_markup() -> None:
    html = (_WWW / "admin.html").read_text(encoding="utf-8")
    tag = re.search(r'<button[^>]*id="hero-feature-card"[^>]*>', html)
    assert tag, "admin.html must still ship #hero-feature-card"
    classes = re.search(r'class="([^"]*)"', tag.group(0))
    assert classes and "hidden" in classes.group(1).split()


def test_sync_reveals_card_only_with_a_featured_answer() -> None:
    js = (_WWW / "js" / "admin" / "setup.js").read_text(encoding="utf-8")
    head = js.split("function syncHeroFeatureCardState()", 1)[1]
    body = head.split("\n    }\n", 1)[0]
    assert "!pick || !pick.value" in body
    add = body.index("classList.add('hidden')")
    assert add < body.index("classList.remove('hidden')")
