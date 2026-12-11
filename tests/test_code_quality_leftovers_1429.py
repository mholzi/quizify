"""#1429: typed start_game errors, one escape helper, one meaning per name limit."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.const import (  # noqa: E402
    ERR_GAME_ALREADY_STARTED,
    ERR_NO_QUESTIONS_REMAINING,
    MAX_NAME_LENGTH,
)
from custom_components.quizify.game.state import (  # noqa: E402
    GamePhase,
    QuizifyGameState,
    StartGameError,
)
from custom_components.quizify.server import preset_store  # noqa: E402
from custom_components.quizify.server.game_commands import (  # noqa: E402
    _start_error_code,
)

_JS = _REPO_ROOT / "custom_components" / "quizify" / "www" / "js"


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


def test_error_code_comes_from_the_exception_not_its_text() -> None:
    """Rewording the message must not turn 'no questions' into 'already started'."""
    err = StartGameError(ERR_NO_QUESTIONS_REMAINING)
    err.args = ("The pack is empty",)  # message reworded, code untouched
    assert _start_error_code(err) == ERR_NO_QUESTIONS_REMAINING
    assert _start_error_code(StartGameError(ERR_GAME_ALREADY_STARTED)) == (
        ERR_GAME_ALREADY_STARTED
    )
    # A plain ValueError that merely spells the code is no longer trusted.
    assert _start_error_code(ValueError(ERR_NO_QUESTIONS_REMAINING)) == (
        ERR_GAME_ALREADY_STARTED
    )


def test_start_game_raises_typed_errors(tmp_path: Path) -> None:
    game = QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")
    with pytest.raises(StartGameError) as empty:
        game.start_game(category="no-such-pack", language="en")
    assert empty.value.code == ERR_NO_QUESTIONS_REMAINING

    game.phase = GamePhase.QUESTION_ACTIVE
    with pytest.raises(StartGameError) as running:
        game.start_game(category=None, language="en", num_rounds=3)
    assert running.value.code == ERR_GAME_ALREADY_STARTED


def test_name_limits_have_distinct_names_and_the_client_matches_the_server() -> None:
    assert not hasattr(preset_store, "MAX_NAME_LENGTH")
    assert preset_store.MAX_PRESET_NAME_LENGTH == 40
    utils_js = (_JS / "utils.js").read_text(encoding="utf-8")
    match = re.search(r"var MAX_NAME_LENGTH = (\d+);", utils_js)
    assert match, "utils.js lost its player name limit"
    assert int(match.group(1)) == MAX_NAME_LENGTH
    # No second copy of the limit or of the English validateName fallback.
    player_utils = (_JS / "player-utils.js").read_text(encoding="utf-8")
    assert "MAX_NAME_LENGTH" not in player_utils
    assert "Name too long" not in player_utils


@pytest.mark.parametrize(
    "name", ["player-lobby.js", "player-team.js", "render-shared.js"]
)
def test_player_modules_use_the_shared_escape(name: str) -> None:
    src = (_JS / name).read_text(encoding="utf-8")
    assert "&#39;" not in src, f"{name} re-implements the HTML escape"
    assert "escapeHtml(" in src
