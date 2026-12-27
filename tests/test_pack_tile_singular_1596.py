"""#1596: a pack with exactly one question reads "1 question", not "1 questions"."""

from __future__ import annotations

import re

from custom_components.quizify.server import views


def test_single_question_pack_tile_reads_singular() -> None:
    pack_versions = {
        "solo": {
            "language": "en",
            "name": "Solo",
            "question_count": 1,
        },
        "many": {
            "language": "en",
            "name": "Many",
            "question_count": 2,
        },
    }

    chips = views._render_category_chips(pack_versions, "en")

    counts = re.findall(r'<span class="pack-card-count">([^<]*)</span>', chips)
    assert "1 question" in counts
    assert "1 questions" not in counts
    assert "2 questions" in counts

    featured = views._build_featured_response(
        "en",
        "solo",
        {"language": "en", "name": "Solo", "question_count": 1},
        "default",
        None,
    )
    assert featured["meta"].startswith("1 question ")
    assert "1 questions" not in featured["meta"]
