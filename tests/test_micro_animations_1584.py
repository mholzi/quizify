"""#1584: micro-animations on the pack count, the TV board and the join fields.

Static checks on the wiring; the motion itself is CSS.
"""

from __future__ import annotations

import re
from pathlib import Path

WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"


def _read(rel: str) -> str:
    return (WWW / rel).read_text(encoding="utf-8")


def test_join_fields_float_their_placeholder_as_a_label_in_every_language():
    html = _read("player.html")
    for input_id, key in (("name-input", "join.namePlaceholder"),
                          ("team-name-input", "teams.namePlaceholder")):
        tag = re.search(r'<input[^>]*id="' + input_id + r'"[^>]*>', html, re.S).group(0)
        assert f'data-i18n-placeholder="{key}"' in tag
        label = re.search(r'<label for="' + input_id + r'"[^>]*>', html).group(0)
        assert 'class="float-label"' in label
        assert f'data-i18n="{key}"' in label


def test_question_count_sits_under_the_tiles_the_host_taps():
    html = _read("admin.html")
    hero = html.index('id="hero-pack-chips"')
    count = html.index('id="question-count-summary"')
    hidden_step = html.index('id="vF-step-topics"')
    assert hero < count < hidden_step


def test_tv_thinking_dots_only_read_whether_a_row_answered():
    js = _read("js/dashboard.js")
    body = js[js.index("function noteAnswered"):js.index("function stopThinking")]
    fields = set(re.findall(r"row\.(\w+)", body))
    assert fields == {"entrant_id", "name", "submitted"}


def test_tv_thinking_dots_start_only_on_a_normal_question():
    js = _read("js/dashboard.js")
    assert js.count("startThinking(") == 3  # definition, question_started, snapshot
    hot_seat = js[js.index("function handleHotSeatQuestion"):]
    hot_seat = hot_seat[:hot_seat.index("\n    }\n")]
    assert "startThinking" not in hot_seat
