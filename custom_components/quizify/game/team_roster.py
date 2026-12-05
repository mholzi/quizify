"""TeamRosterController — forming and leaving teams in the lobby (#365, #1344).

Extracted from ``QuizifyGameState`` (issue #1344, god-object split). The
lobby-only create / join / leave / lookup of teams used to live in the game
state; ``QuizifyGameState`` keeps thin delegates under the same names.
Bodies are moved verbatim, with ``self`` of the game spelled ``g``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .phase_controller import GamePhase

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import QuizifyGameState


class TeamRosterController:
    """Owns the lobby team roster operations."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game."""
        self._game = game

    def create_team(self, name: str, founder: str) -> dict | None:
        """Open a team in the lobby. Returns the team's wire shape.

        Lobby only — teams are fixed from the start of the game
        (Markus, 2026-08-12), so a request arriving mid-round is refused here
        rather than handled halfway.
        """
        g = self._game
        if g.phase != GamePhase.LOBBY:
            return None
        if g._player_registry.get_player(founder) is None:
            return None
        team = g._team_registry.create(name, founder)
        return team.to_dict()


    def join_team(self, team_id: str, player_name: str) -> dict | None:
        """Move a player into an existing team (lobby only)."""
        g = self._game
        if g.phase != GamePhase.LOBBY:
            return None
        if g._player_registry.get_player(player_name) is None:
            return None
        team = g._team_registry.join(team_id, player_name)
        return team.to_dict() if team else None


    def leave_team(self, player_name: str) -> bool:
        """Leave the current team (lobby only). Empty teams dissolve."""
        g = self._game
        if g.phase != GamePhase.LOBBY:
            return False
        if g._team_registry.get_by_member(player_name) is None:
            return False
        g._team_registry.leave(player_name)
        return True


    def get_team_of(self, player_name: str) -> dict | None:
        """The team dict this player is in, or None. Test seam for team-flow tests."""
        g = self._game
        team = g._team_registry.get_by_member(player_name)
        return team.to_dict() if team else None
