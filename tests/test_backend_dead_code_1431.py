"""Pin the #1431 dead-code sweep: the removed names stay removed."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from custom_components.quizify.game.player import PlayerSession
from custom_components.quizify.game.state import QuizifyGameState
from custom_components.quizify.game.team import Team
from custom_components.quizify.server import pack_submission, websocket
from custom_components.quizify.server.handler_ports import PortForwardingMixin


def test_dead_slot_and_delegates_are_gone() -> None:
    assert not hasattr(PortForwardingMixin, "_roster_last_type")
    assert not hasattr(QuizifyGameState, "_pick_team_carrier")
    assert not hasattr(QuizifyGameState, "_apply_estimate_results_to_teams")


def test_unused_reexports_are_gone() -> None:
    import custom_components.quizify.game.state as state

    assert not hasattr(state, "TV_LEADERBOARD_ROWS")
    assert not hasattr(pack_submission, "APP_CTX_KEY")
    assert not hasattr(websocket, "_coerce_toggle")


def test_write_only_fields_are_gone() -> None:
    player = {f.name for f in dataclasses.fields(PlayerSession)}
    team = {f.name for f in dataclasses.fields(Team)}
    assert not player & {"joined_at", "submission_time", "streak_milestone_bonus_total"}
    assert "change_count" not in team


def test_estimate_results_go_through_the_controller() -> None:
    src = (Path(websocket.__file__).parent.parent / "game" / "state.py").read_text()
    assert "_apply_estimate_results_to_teams" not in src
