"""A late joiner in team mode is seeded with the room's average, not 0 (#1337).

Team members keep ``PlayerSession.score == 0`` (points live on ``Team.score``,
#923), so the registry average was 0 and a newcomer who stayed solo started far
behind. In team mode the seed now averages over the leaderboard rows.
"""

from __future__ import annotations

from pathlib import Path

from custom_components.quizify.game.state import QuizifyGameState


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


def _teamed_game(tmp_path: Path) -> QuizifyGameState:
    st = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Jan", "Mira"):
        st.add_player(name)
    st.create_team("Sofa", "Anna")
    st.join_team(st.get_team_of("Anna")["team_id"], "Jan")
    st.start_game(
        category="picture-round-en", difficulty="easy", num_rounds=3, language="en"
    )
    st.start_next_question()  # out of the lobby: later joins are seeded
    return st


def test_team_mode_late_joiner_gets_average_of_rows(tmp_path: Path) -> None:
    st = _teamed_game(tmp_path)
    team = st._team_registry.get_by_member("Anna")
    mira = st.get_player("Mira")
    assert team is not None and mira is not None
    team.score, team.rounds_played = 600, 2
    mira.score, mira.rounds_played = 200, 2  # solo player: a team of one
    for member in ("Anna", "Jan"):
        assert st.get_player(member).score == 0  # members never hold the points

    assert st.add_player("Late") == (True, None)
    assert st.get_player("Late").score == 400


def test_team_mode_seed_ignores_unplayed_rows(tmp_path: Path) -> None:
    st = _teamed_game(tmp_path)
    team = st._team_registry.get_by_member("Anna")
    assert team is not None
    team.score, team.rounds_played = 500, 1  # Mira has not played: not counted

    st.add_player("Late")
    assert st.get_player("Late").score == 500


def test_team_mode_seed_excludes_rows_taken_out_of_scoring(tmp_path: Path) -> None:
    st = _teamed_game(tmp_path)
    team = st._team_registry.get_by_member("Anna")
    mira = st.get_player("Mira")
    assert team is not None and mira is not None
    team.score, team.rounds_played = 900, 2
    mira.score, mira.rounds_played = 100, 2
    st._out_requested.add(st._entrant_key(team))

    st.add_player("Late")
    assert st.get_player("Late").score == 100


def test_solo_mode_seed_unchanged(tmp_path: Path) -> None:
    st = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Jan"):
        st.add_player(name)
    st.start_game(
        category="picture-round-en", difficulty="easy", num_rounds=3, language="en"
    )
    st.start_next_question()  # out of the lobby: later joins are seeded
    for name, score in (("Anna", 300), ("Jan", 100)):
        p = st.get_player(name)
        p.score, p.rounds_played = score, 1

    st.add_player("Late")
    assert st.get_player("Late").score == 200
