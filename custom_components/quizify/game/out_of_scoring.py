"""OutOfScoringController — out-of-scoring call and entrant keys (#1150).

Extracted from ``QuizifyGameState`` (issue #1344, god-object split). Holds the
rules for taking a row out of the ranking and back in, the notices the
television shows for it, and the entrant-key helpers (#804) that name a row by
team id or player name. The sets themselves (``_out_requested``,
``_out_of_ranking``, ``_scoring_notices``) stay on the game state.

``QuizifyGameState`` keeps thin delegates under the old names, so callers and
tests are unchanged. Method bodies are moved verbatim, with ``self`` of the
game spelled ``g``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .participant import Participant
from .phase_controller import GamePhase
from .player import PlayerSession

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import QuizifyGameState

#: How many rows the television's in-game leaderboard shows (``max`` in
#: ``dashboard.js::renderLeaderboard``, #429). A guest below the fold left
#: nothing on screen that would need explaining (#1150).
TV_LEADERBOARD_ROWS = 5


class OutOfScoringController:
    """Owns the out-of-scoring rules and the entrant-key helpers."""

    def __init__(self, game: QuizifyGameState) -> None:
        """Bind to the owning game."""
        self._game = game

    def clear_out_of_scoring(self) -> None:
        g = self._game
        g._out_requested.clear()
        g._out_of_ranking.clear()
        g._scoring_notices.clear()

    def late_joiner_seed_score(self) -> int:
        """The room's average for a newcomer, without whoever the host took out."""
        g = self._game
        excluded: set[str] = set()
        for entrant in g._out_requested:
            row = g._participant_by_entrant(entrant)
            if row is not None:
                excluded.update(row.members)
        if not g.team_mode:
            return g._player_registry.get_average_score(exclude=excluded)
        # Team mode books points on Team.score and leaves members at 0 (#923),
        # so averaging PlayerSession.score would seed a newcomer with ~0 against
        # teams on hundreds of points (#1337). Average over the rows the
        # leaderboard actually shows (teams plus solo players), same rule as
        # solo play: only rows that have completed a round count.
        scored = [
            row
            for row in g._all_participants()
            if row.rounds_played > 0
            and not (row.members and excluded.issuperset(row.members))
        ]
        if not scored:
            return 0
        return round(sum(row.score for row in scored) / len(scored))

    def player_returned(self, name: str) -> None:
        """A phone came back: the guest is in again, the count starts over."""
        g = self._game
        player = g._player_registry.get_player(name)
        if player is not None:
            player.rounds_missed = 0
        row = g.get_ranked_participant_for(name)
        if row is not None:
            g._out_requested.discard(g._entrant_key(row))

    def is_out_of_scoring(self, player_name: str) -> bool:
        """Whether this player's row is out, as decided or as the room sees it."""
        g = self._game
        row = g.get_ranked_participant_for(player_name)
        if row is None:
            return False
        key = g._entrant_key(row)
        return key in g._out_requested or key in g._out_of_ranking

    def people_of(self, row: Participant) -> list[PlayerSession]:
        g = self._game
        roster = g._player_registry.players
        return [roster[name] for name in row.members if name in roster]

    def can_take_out_of_scoring(self, row: Participant) -> bool:
        """The rule behind the button: nobody there, and a round went by.

        A team counts as gone only when every member is, and has missed a round
        only when all of them have. The host's own departure runs through the
        pause (``admin_disconnected``) and is not this feature's business.
        """
        g = self._game
        if g.phase in (GamePhase.LOBBY, GamePhase.FINALE):
            return False
        if g._entrant_key(row) in g._out_requested:
            return False
        people = g._people_of(row)
        return bool(people) and all(
            not p.connected and not p.is_admin and p.rounds_missed >= 1
            for p in people
        )

    def take_out_of_scoring(self, entrant: str) -> bool:
        """Take a row out at the next normal reveal. False when not allowed."""
        g = self._game
        row = g._participant_by_entrant(entrant)
        if row is None or not g.can_take_out_of_scoring(row):
            return False
        g._out_requested.add(entrant)
        return True

    def bring_back_to_scoring(self, entrant: str) -> bool:
        """Undo the host's call, until the podium. False when there is none."""
        g = self._game
        if g.phase in (GamePhase.LOBBY, GamePhase.FINALE):
            return False
        if entrant not in g._out_requested:
            return False
        g._out_requested.discard(entrant)
        return True

    def get_scoring_view(self) -> tuple[list[Participant], list[Participant]]:
        """The host's view: (still ranked, out), by decision rather than by reveal."""
        g = self._game
        ranked: list[Participant] = []
        out: list[Participant] = []
        for row in g._all_participants():
            target = out if g._entrant_key(row) in g._out_requested else ranked
            target.append(row)
        return ranked, out

    def get_out_of_ranking_entrants(self) -> set[str]:
        """The rows the room currently does not see (a copy)."""
        g = self._game
        return set(g._out_of_ranking)

    def drain_scoring_notices(self) -> list[dict[str, str]]:
        """Hand over the sentences for the television, once."""
        g = self._game
        notices = g._scoring_notices
        g._scoring_notices = []
        return notices

    def tally_missed_round(self) -> None:
        """Count this round for everybody it went by without (#1150)."""
        g = self._game
        for player in g._player_registry.players.values():
            if player.connected:
                player.rounds_missed = 0
            elif not player.submitted:
                player.rounds_missed += 1

    def apply_out_of_scoring(self, *, announce: bool) -> None:
        """Bring what the room sees in line with what the host decided.

        ``announce`` queues the television's sentence, only for a row the room
        was actually reading: the board shows five, and a stranger's name in a
        banner would explain nothing. The "before" board is the one still on
        screen, so it ranks by the score from before this round.
        """
        g = self._game
        # Safety net: nobody who is here stays out, however they got here.
        for entrant in list(g._out_requested):
            row = g._participant_by_entrant(entrant)
            if row is None or any(p.connected for p in g._people_of(row)):
                g._out_requested.discard(entrant)

        if g._out_requested == g._out_of_ranking:
            return

        board_before = sorted(
            g.get_ranked_participants(),
            key=lambda p: p.score - p.round_score,
            reverse=True,
        )[:TV_LEADERBOARD_ROWS]
        leaving = g._out_requested - g._out_of_ranking
        returning = g._out_of_ranking - g._out_requested
        g._out_of_ranking = set(g._out_requested)
        if not announce:
            return

        board_after = g.get_standings()[:TV_LEADERBOARD_ROWS]
        g._scoring_notices.extend(
            {"kind": "left", "name": p.name}
            for p in board_before
            if g._entrant_key(p) in leaving
        )
        g._scoring_notices.extend(
            {"kind": "back", "name": p.name}
            for p in board_after
            if g._entrant_key(p) in returning
        )

    def entrant_key(self, participant: Participant) -> str:
        """The key a participant bids, bets and settles under (#804).

        A team's id, a solo player's name. Ids rather than names because
        nothing stops two teams from carrying the same one (#728/#759) — keyed
        by name they would collapse into a single entrant, one team's bid
        overwriting the other's and one settlement paying both.
        """
        return participant.team_id or participant.name

    def participant_by_entrant(self, entrant: str) -> Participant | None:
        """The team or player an entrant key names, or None (#804).

        The inverse of ``_entrant_key``, and the reason a Hot Seat settlement
        can land on the leaderboard in team mode: the deltas come back keyed by
        entrant and are resolved here rather than being written blindly to
        ``player.score``, which is what put #669's payouts nowhere visible.
        """
        g = self._game
        team = g._team_registry.get(entrant)
        if team is not None:
            return team
        player = g._player_registry.get_player(entrant)
        if player is None:
            return None
        # A player who is IN a team is not an entrant of their own; their key
        # never appears in a settlement, and honouring it here would pay a
        # shadow score.
        if g._team_registry.get_by_member(entrant) is not None:
            return None
        return player

    def entrant_key_for_player(self, player_name: str) -> str:
        """The entrant a given player acts as — their team's id, or their name.

        The public form of ``_entrant_key``, used by the WebSocket layer to
        look a player's bid, bet or bank out of a ``HotSeatRound`` (#804).
        """
        g = self._game
        participant = g.get_ranked_participant_for(player_name)
        if participant is None:
            return player_name
        return g._entrant_key(participant)
