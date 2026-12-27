"""A kick still in its undo window survives a start from elsewhere (#1588).

The admin page holds ``kick_player`` for 5 s. If the TV card, the HA service
or a phone starts the game meanwhile, the page sends the kick once the phase
leaves the lobby, marked ``from_lobby``. The server applies it just after the
start; every other kick stays lobby-only.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_host_phone_kick_1561 import _room, _ws  # noqa: E402

from custom_components.quizify.game.state import GamePhase  # noqa: E402

_PANEL = (
    Path(__file__).resolve().parent.parent
    / "custom_components/quizify/www/js/admin/kick-undo.js"
)


def _started_room(tmp_path: Path):
    game, h, errors, host_ws, guest_ws, ghost_ws = _room(tmp_path)
    h.START_REDIRECT_GRACE = 0.0
    h.runtime.create_background_task = lambda coro, _name: coro.close() or MagicMock()
    admin_ws = _ws()
    h._conn.add_connection(admin_ws, is_admin=True, is_dashboard=False)
    return game, h, errors, host_ws, ghost_ws, admin_ws


async def _kick(h, ws, *, is_admin: bool = True, **extra) -> None:
    await h._handle_message(
        ws,
        {"type": "kick_player", "player_name": "Lena2", **extra},
        is_admin=is_admin,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", ["ha_service", "host_phone"])
async def test_pending_kick_is_applied_after_a_start_elsewhere(
    tmp_path: Path, surface: str
) -> None:
    game, h, errors, host_ws, ghost_ws, admin_ws = _started_room(tmp_path)
    assert game.create_team("Owls", "Lena2")

    if surface == "ha_service":
        await h.admin_action_start_game(game)
    else:
        await h._handle_message(host_ws, {"type": "start_game"}, is_admin=False)
    assert game.phase != GamePhase.LOBBY

    await _kick(h, admin_ws, from_lobby=True)
    h.cancel_round_tasks()

    assert errors.get(id(admin_ws)) is None
    assert game.get_player("Lena2") is None
    assert all("Lena2" not in t["members"] for t in game.team_registry.to_list())
    ghost_ws.send_json.assert_any_await(
        {"type": "kicked", "reason": "removed_by_admin"}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("late", ["no_flag", "window_over", "later_round"])
async def test_other_kicks_stay_lobby_only(tmp_path: Path, late: str) -> None:
    game, h, errors, _host_ws, _ghost_ws, admin_ws = _started_room(tmp_path)
    await h.admin_action_start_game(game)
    extra = {"from_lobby": True}
    if late == "no_flag":
        extra = {}
    elif late == "window_over":
        game._game_start_time -= 60
    else:
        game.round = 2

    await _kick(h, admin_ws, **extra)
    h.cancel_round_tasks()

    assert errors.get(id(admin_ws)) == ["HOST_KICK_LOBBY_ONLY"]
    assert game.get_player("Lena2") is not None


def test_the_admin_page_marks_its_kick_as_decided_in_the_lobby() -> None:
    assert (
        "send('kick_player', { player_name: name, from_lobby: true });"
        in _PANEL.read_text("utf-8")
    )
