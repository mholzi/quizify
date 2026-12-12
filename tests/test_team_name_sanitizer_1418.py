"""Team names go through the player-name sanitizer and stay unique (#1418).

``handle_create_team`` stored ``str(name)[:24].strip()``: no NFKC and no
control or format-character stripping, unlike ``sanitize_player_name``. The
output is escaped everywhere, so this was never XSS, but zero-width or bidi
characters could blank or spoof a team name on the TV, and two teams could
carry the same name.

Now the raw name reaches ``TeamRegistry.create``, which sanitizes it before the
length cut and gives a name another team already carries a " 2", " 3", ...
suffix (case-insensitive).
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game.state import QuizifyGameState  # noqa: E402
from custom_components.quizify.game.team import SUGGESTED_TEAM_NAMES  # noqa: E402
from custom_components.quizify.server.connection import ConnectionManager  # noqa: E402
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)

#: The longest team name the lobby keeps (``game.team.TEAM_NAME_MAX``).
TEAM_NAME_MAX = 24


class _FakeRuntime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path

    async def run_in_executor(self, func, *args):  # noqa: ANN001, ANN002
        return func(*args)

    def create_background_task(self, coro, name):
        return self.create_task(coro)

    def create_task(self, coro):  # noqa: ANN001
        import asyncio

        return asyncio.ensure_future(coro)


@pytest.fixture
def game(tmp_path: Path) -> QuizifyGameState:
    gs = QuizifyGameState(runtime=_FakeRuntime(tmp_path), entry_id="test")
    for name in ("Anna", "Jan", "Mira", "Cem"):
        gs.add_player(name)
    return gs


def _name(game: QuizifyGameState, raw: str, founder: str = "Anna") -> str:
    team = game.create_team(raw, founder)
    assert team is not None
    return team["name"]


# ----------------------------------------------------------------------
# The sanitizer
# ----------------------------------------------------------------------


def test_zero_width_and_bidi_characters_are_stripped(game: QuizifyGameState) -> None:
    assert _name(game, "‮So​fa⁦") == "Sofa"


def test_a_name_of_only_invisible_characters_gets_a_suggestion(
    game: QuizifyGameState,
) -> None:
    assert _name(game, "​‌‍⁠‮") in SUGGESTED_TEAM_NAMES


def test_compatibility_characters_are_normalized(game: QuizifyGameState) -> None:
    assert _name(game, "Ｓｏｆａ") == "Sofa"  # fullwidth "Sofa"


def test_control_characters_and_runs_of_whitespace_go(game: QuizifyGameState) -> None:
    assert _name(game, "  Die\x00\n  Couch\t ") == "Die Couch"


def test_stripped_characters_do_not_eat_the_length_limit(
    game: QuizifyGameState,
) -> None:
    """The cut comes after the sanitizer, so 30 zero-width characters in front
    of a real name do not cut the name away."""
    assert _name(game, "​" * 30 + "Kitchen Crew") == "Kitchen Crew"


def test_the_length_limit_still_holds(game: QuizifyGameState) -> None:
    assert len(_name(game, "x" * 100)) == TEAM_NAME_MAX


# ----------------------------------------------------------------------
# Duplicates get a suffix
# ----------------------------------------------------------------------


def test_a_duplicate_name_gets_a_suffix(game: QuizifyGameState) -> None:
    assert _name(game, "Sofa", "Anna") == "Sofa"
    assert _name(game, "Sofa", "Jan") == "Sofa 2"
    assert _name(game, "Sofa", "Mira") == "Sofa 3"


def test_the_duplicate_check_ignores_case_and_invisible_characters(
    game: QuizifyGameState,
) -> None:
    assert _name(game, "Sofa", "Anna") == "Sofa"
    assert _name(game, "SOFA", "Jan") == "SOFA 2"
    assert _name(game, "so​fa", "Mira") == "sofa 3"


def test_a_suffixed_long_name_still_fits(game: QuizifyGameState) -> None:
    long = "y" * TEAM_NAME_MAX
    assert _name(game, long, "Anna") == long
    second = _name(game, long, "Jan")
    assert len(second) == TEAM_NAME_MAX
    assert second.endswith(" 2")


def test_a_freed_name_can_be_taken_again(game: QuizifyGameState) -> None:
    """Uniqueness is among the teams that exist, not every name ever used."""
    assert _name(game, "Sofa", "Anna") == "Sofa"
    game.leave_team("Anna")  # the only member: the team dissolves
    assert _name(game, "Sofa", "Jan") == "Sofa"


# ----------------------------------------------------------------------
# Through the socket handler
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_handler_passes_the_raw_name_to_the_sanitizer(
    game: QuizifyGameState, tmp_path: Path
) -> None:
    """``handle_create_team`` used to cut at 24 characters before anything
    else, so a name padded with zero-width characters arrived empty."""
    runtime = _FakeRuntime(tmp_path)
    handler = QuizifyWebSocketHandler(runtime=runtime, game_state_provider=lambda: game)
    handler._conn = ConnectionManager(runtime, lambda: game)
    handler._get_game_state = lambda: game  # type: ignore[assignment]
    sent: list[dict] = []

    async def _send(ws, message: dict) -> None:  # noqa: ANN001
        sent.append(message)

    async def _broadcast(message: dict) -> None:
        return None

    handler._conn.send = _send  # type: ignore[assignment]
    handler._conn.broadcast = _broadcast  # type: ignore[assignment]

    ws = MagicMock()
    ws.closed = False
    ws.send_json = AsyncMock()
    handler._conn.add_connection(ws, is_admin=False, is_dashboard=False)
    game.add_player("Zoe", handler._conn.connection_id(ws))

    await handler.handle_create_team(
        ws, {"name": "​" * 30 + "‮Kitchen Crew"}, game
    )

    joined = [m for m in sent if m.get("type") == "team_joined"]
    assert joined and joined[0]["team"]["name"] == "Kitchen Crew"
