"""#1333: host refusals carry their own error codes, not INVALID_ACTION.

``errors.INVALID_ACTION`` reads "Wait a moment for the next question" - written
for a guest. The host page prefers ``errors.<code>`` over the server message, so
kick / scoring / advance refusals showed that line to the host.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify import const
from custom_components.quizify.game.state import GamePhase, QuizifyGameState
from custom_components.quizify.server import game_commands

_I18N = (
    Path(__file__).resolve().parent.parent
    / "custom_components/quizify/www/i18n"
)
_HOST_CODES = (
    const.ERR_HOST_KICK_LOBBY_ONLY,
    const.ERR_HOST_KICK_ADMIN,
    const.ERR_HOST_PLAYER_NOT_FOUND,
    const.ERR_HOST_SCORING_LOCKED,
    const.ERR_HOST_CANNOT_ADVANCE,
)


def _handler() -> MagicMock:
    handler = MagicMock()
    handler._conn.send_error = AsyncMock()
    return handler


def _sent_code(handler: MagicMock) -> str:
    handler._conn.send_error.assert_awaited_once()
    return handler._conn.send_error.await_args.args[1]


def _game(*names: str) -> QuizifyGameState:
    game = QuizifyGameState()
    for n in names:
        game.add_player(n)
    return game


def test_kick_outside_lobby() -> None:
    game = _game("Anna")
    game.phase = GamePhase.QUESTION_ACTIVE
    h = _handler()
    asyncio.run(
        game_commands.handle_kick_player(h, MagicMock(), {"player_name": "Anna"}, game)
    )
    assert _sent_code(h) == const.ERR_HOST_KICK_LOBBY_ONLY


def test_kick_unknown_player() -> None:
    game = _game("Anna")
    h = _handler()
    asyncio.run(
        game_commands.handle_kick_player(h, MagicMock(), {"player_name": "Zed"}, game)
    )
    assert _sent_code(h) == const.ERR_HOST_PLAYER_NOT_FOUND


def test_kick_the_admin() -> None:
    game = _game("Anna")
    game.get_player("Anna").is_admin = True
    h = _handler()
    asyncio.run(
        game_commands.handle_kick_player(h, MagicMock(), {"player_name": "Anna"}, game)
    )
    assert _sent_code(h) == const.ERR_HOST_KICK_ADMIN


def test_scoring_locked() -> None:
    game = _game("Anna")
    h = _handler()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(game_commands, "send_scoring_status", AsyncMock())
        asyncio.run(
            game_commands.handle_set_scoring(
                h, MagicMock(), {"entrant_id": "Anna", "out": True}, game
            )
        )
    assert _sent_code(h) == const.ERR_HOST_SCORING_LOCKED


def test_cannot_advance_maps_to_host_code() -> None:
    h = _handler()
    h._advance_round = AsyncMock(return_value=const.ERR_INVALID_ACTION)
    asyncio.run(game_commands.handle_next_question(h, MagicMock(), MagicMock()))
    assert _sent_code(h) == const.ERR_HOST_CANNOT_ADVANCE


def test_missing_field_stays_invalid_action() -> None:
    h = _handler()
    asyncio.run(
        game_commands.handle_set_scoring(h, MagicMock(), {}, _game("Anna"))
    )
    assert _sent_code(h) == const.ERR_INVALID_ACTION


@pytest.mark.parametrize("lang", ("en", "de", "es", "fr"))
def test_host_codes_have_host_worded_keys(lang: str) -> None:
    errors = json.loads((_I18N / f"{lang}.json").read_text(encoding="utf-8"))["errors"]
    for code in _HOST_CODES:
        assert errors[code].strip()
        assert errors[code] != errors["INVALID_ACTION"]
