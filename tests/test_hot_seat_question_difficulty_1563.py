"""The Hot Seat question shows its own difficulty and category (#1563).

``_broadcast_hot_seat_question`` sends ``difficulty`` to every phone, and
``handleQuestion`` in player-hotseat.js never read it. The difficulty pill
therefore kept the previous round's value ("Medium" on a hard question), and
the category was blanked rather than filled, because the frame did not carry
it. The fix paints the pill from ``msg.difficulty`` through the same
``paintDifficultyBadge`` the ordinary round uses, and fills the category from
``msg.category``, which the server now sends.

Run under node with the DOM stub, so the assertion is on what the handler
actually does, not on the shape of its source.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO))

_JS = _REPO / "custom_components" / "quizify" / "www" / "js"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_SCRIPT = """
require({stub});
QZ.els([
    'hotseat-panel', 'hotseat-title', 'hotseat-hint', 'hotseat-bank',
    'hotseat-bid-stage', 'hotseat-bet-stage', 'hotseat-bid-btn',
    'hotseat-bid-count', 'hotseat-slider', 'hotseat-value',
    'hotseat-bet-slider', 'hotseat-bet-value',
    'question-text', 'question-category', 'answer-buttons',
    'answers-container'
]);

var painted = [];
window.QuizifyI18n = {{ t: function (k) {{ return k; }} }};
window.QuizifyPlayer = {{ send: function () {{}} }};
window.QuizifyPlayerUtils = {{ state: {{ playerName: 'Anna' }} }};
window.QuizifyPlayerGame = {{
    updateTimer: function () {{}},
    renderQuestionImageBanner: function () {{}},
    paintDifficultyBadge: function (difficulty) {{ painted.push(difficulty); }}
}};

QZ.load({hotseat});
var hs = window.QuizifyPlayerHotSeat;

hs.handleQuestion({{
    question: 'Which river is longest?',
    difficulty: 'hard',
    category: 'Geography',
    you_are_seated: false,
    winner: 'Bea',
    score: 80
}});

console.log(JSON.stringify({{
    pill: painted[painted.length - 1] === undefined ? null : painted[painted.length - 1],
    category: QZ.el('question-category').textContent
}}));
"""


def _run() -> dict:
    script = _SCRIPT.format(
        stub=json.dumps(str(_STUB)),
        hotseat=json.dumps(str(_JS / "player-hotseat.js")),
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


@_NEEDS_NODE
def test_the_hot_seat_question_paints_its_own_difficulty_and_category() -> None:
    result = _run()

    assert result["pill"] == "hard", (
        f"hot seat pill shows {result['pill']!r}, not the question's 'hard'"
    )
    assert result["category"] == "Geography", (
        f"hot seat category shows {result['category']!r}, not 'Geography'"
    )
