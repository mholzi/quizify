"""#1560: the host strikes a wrong question from the reveal.

Markus' decisions (design gate, 2026-12-23): striking puts points, streaks and
power-ups (the Steal in both directions) back where they stood before the
question; a final-round wager and the Hot Seat stake are refunded; Lightning
questions cannot be struck; the question counter keeps counting the struck
question. The confirm sheet's "also report" writes to the same flag log the
🚩 button does.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify import const
from custom_components.quizify.game.phase_controller import GamePhase
from custom_components.quizify.game.powerups import PowerUpType
from custom_components.quizify.game.state import QuizifyGameState
from custom_components.quizify.server import protocol, void_handlers
from custom_components.quizify.server.flag_store import FlagStore
from custom_components.quizify.server.round_message_builder import (
    RoundMessageBuilder,
)
from custom_components.quizify.server.serializers import serialize_state_snapshot

_I18N = Path(__file__).resolve().parent.parent / "custom_components/quizify/www/i18n"


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path

    async def run_in_executor(self, fn, *args):  # noqa: ANN001, ANN202
        return fn(*args)


def _game(tmp_path: Path, *names: str, **start) -> QuizifyGameState:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in names:
        gs.add_player(name)
    start.setdefault("num_rounds", 5)
    start.setdefault("lightning_enabled", False)
    start.setdefault("hot_seat_enabled", False)
    start.setdefault("powerups_enabled", False)
    gs.start_game(language="de", **start)
    return gs


def _right(gs: QuizifyGameState) -> int:
    q = gs.get_current_question()
    return next(i for i, a in enumerate(q.answers) if a.correct)


def _wrong(gs: QuizifyGameState) -> int:
    q = gs.get_current_question()
    return next(i for i, a in enumerate(q.answers) if not a.correct)


def _play_round(gs: QuizifyGameState, right: list[str], wrong: list[str]) -> None:
    assert gs.start_next_question() is not None
    for name in right:
        gs.submit_answer(name, _right(gs))
    for name in wrong:
        gs.submit_answer(name, _wrong(gs))
    if gs.phase != GamePhase.ANSWER_REVEAL:
        gs.evaluate_round()
    assert gs.phase == GamePhase.ANSWER_REVEAL


def _numbers(gs: QuizifyGameState) -> dict[str, tuple]:
    return {
        p.name: (
            p.score,
            p.streak,
            p.max_streak,
            list(p.round_history),
            list(p.round_scores),
            p.rounds_played,
            p.powerups_used,
        )
        for p in gs.get_players()
    }


# ----------------------------------------------------------------------
# Points and streaks
# ----------------------------------------------------------------------


def test_points_and_streaks_go_back_to_before_the_question(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Lena"], wrong=["Tom"])
    before = _numbers(gs)

    _play_round(gs, right=["Tom"], wrong=["Lena"])
    assert gs.get_player("Tom").score > before["Tom"][0]
    assert gs.get_player("Lena").streak == 0

    assert gs.question_void.can_void() is True
    assert gs.question_void.void() is None

    assert _numbers(gs) == before
    # Lena's streak did not break on a question that does not count.
    assert gs.get_player("Lena").streak == 1


def test_the_reveal_is_kept_and_marked_struck(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    gs.question_void.void()

    summary = gs.get_round_summary()
    assert summary is not None and summary.voided is True
    assert gs.phase == GamePhase.ANSWER_REVEAL
    assert all(r.points_earned == 0 for r in summary.results)
    assert [p.score for p in summary.leaderboard] == [0, 0]
    # The answers stay: the reveal still shows who tapped what.
    assert gs.get_player("Tom").submitted is True


def test_the_counter_keeps_counting_the_struck_question(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    gs.question_void.void()
    assert gs.round == 1
    gs.start_next_question()
    assert gs.round == 2


def test_a_question_can_be_struck_once(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    assert gs.question_void.void() is None
    assert gs.question_void.can_void() is False
    assert gs.question_void.void() is not None


def test_nothing_to_strike_while_the_question_runs(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    gs.start_next_question()
    assert gs.phase == GamePhase.QUESTION_ACTIVE
    assert gs.question_void.can_void() is False
    assert gs.question_void.void() is not None


def test_the_next_question_closes_the_window(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    gs.start_next_question()
    gs.phase = GamePhase.ANSWER_REVEAL  # even a reveal of nothing
    assert gs.question_void.can_void() is False


# ----------------------------------------------------------------------
# Power-ups
# ----------------------------------------------------------------------


def test_a_used_double_comes_back(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    gs._powerup_manager._inventory["Tom"] = PowerUpType.DOUBLE_POINTS
    gs.start_next_question()
    assert not isinstance(gs.use_powerup("Tom"), str)
    gs.submit_answer("Tom", _right(gs))
    gs.submit_answer("Lena", _wrong(gs))
    assert gs.get_player("Tom").powerups_used == 1

    gs.question_void.void()

    assert gs._powerup_manager.get_powerup("Tom") is PowerUpType.DOUBLE_POINTS
    assert gs._powerup_manager.is_double_points_active("Tom") is False
    assert gs.get_player("Tom").powerups_used == 0
    assert gs.get_player("Tom").score == 0


def test_a_steal_is_undone_in_both_directions(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena", "Max")
    _play_round(gs, right=["Tom", "Lena", "Max"], wrong=[])
    before = _numbers(gs)

    gs._powerup_manager._inventory["Lena"] = PowerUpType.STEAL
    gs.start_next_question()
    # Re-take the snapshot the deal would have taken with Lena's Steal in
    # hand: power-ups are off here so nothing random is dealt.
    gs.question_void.capture()
    gs.submit_answer("Tom", _right(gs))
    effect = gs.use_powerup("Lena", target_id="Tom")
    assert not isinstance(effect, str) and effect.stolen_points > 0
    gs.submit_answer("Lena", _wrong(gs))
    gs.submit_answer("Max", _wrong(gs))
    assert gs.phase == GamePhase.ANSWER_REVEAL

    gs.question_void.void()

    assert _numbers(gs) == before
    assert gs._powerup_manager.get_powerup("Lena") is PowerUpType.STEAL


def test_the_power_up_dealt_with_the_question_stays_in_hand(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena", powerups_enabled=True)
    gs.start_next_question()
    dealt = dict(gs._powerup_manager._inventory)
    assert dealt  # one of the two was dealt a power-up
    for name in ("Tom", "Lena"):
        gs.submit_answer(name, _right(gs))
    gs.question_void.void()
    assert gs._powerup_manager._inventory == dealt


# ----------------------------------------------------------------------
# Wager and Hot Seat stakes are refunded
# ----------------------------------------------------------------------


def test_a_final_round_wager_is_refunded(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena", num_rounds=2, wager_enabled=True)
    _play_round(gs, right=["Tom", "Lena"], wrong=[])
    before = _numbers(gs)
    assert before["Lena"][0] > 0

    gs.start_next_question()
    assert gs.phase == GamePhase.WAGER_ACTIVE
    assert gs.record_wager("Lena", 100) is True
    assert gs.record_wager("Tom", 100) is True
    gs.arm_round_timers()
    gs.phase = GamePhase.QUESTION_ACTIVE
    gs.submit_answer("Tom", _right(gs))
    gs.submit_answer("Lena", _wrong(gs))
    assert gs.phase == GamePhase.ANSWER_REVEAL
    assert gs.get_player("Lena").score == 0

    gs.question_void.void()

    assert _numbers(gs) == before


def _hot_seat_reveal(gs: QuizifyGameState) -> None:
    for player in gs.get_players():
        player.score = 40
    gs.round = 4
    gs.phase = GamePhase.ANSWER_REVEAL
    assert gs.start_hot_seat_auction() is True
    gs.hot_seat.record_bid("Anna", 50)
    gs.close_hot_seat_auction()
    hs = gs.hot_seat
    hs.record_bet("Ben", "will", 50)
    wrong = next(i for i in range(len(hs.question.answers)) if i != hs.correct_index)
    hs.record_answer("Anna", hs._shuffle.index(wrong))
    gs.finish_hot_seat()
    assert gs.phase == GamePhase.HOT_SEAT_REVEAL


def test_the_hot_seat_stake_and_bets_are_refunded(tmp_path: Path) -> None:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Ben", "Cem"):
        gs.add_player(name)
    gs.start_game(num_rounds=10, hot_seat_seed=7, lightning_enabled=False)
    _hot_seat_reveal(gs)
    assert gs.get_player("Anna").score == 20
    assert gs.get_player("Ben").score == 20

    assert gs.question_void.can_void() is True
    assert gs.question_void.void() is None

    assert {p.name: p.score for p in gs.get_players()} == {
        "Anna": 40, "Ben": 40, "Cem": 40,
    }
    summary = gs.hot_seat.summary()
    assert summary["voided"] is True
    assert summary["winner_delta"] == 0
    assert all(b["delta"] == 0 for b in summary["bets"])
    assert gs.question_void.can_void() is False


def test_a_detour_closes_the_window_on_the_reveal_before_it(tmp_path: Path) -> None:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Ben", "Cem"):
        gs.add_player(name)
    gs.start_game(num_rounds=10, hot_seat_seed=7, lightning_enabled=False)
    gs.start_next_question()
    for name in ("Anna", "Ben", "Cem"):
        gs.submit_answer(name, _right(gs))
    assert gs.question_void.can_void() is True
    _hot_seat_reveal(gs)
    gs.resume_after_hot_seat()
    assert gs.phase == GamePhase.ANSWER_REVEAL
    assert gs.question_void.can_void() is False


def test_lightning_cannot_be_struck(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    gs.start_lightning_round(auto=True)
    for phase in (GamePhase.LIGHTNING, GamePhase.LIGHTNING_RECAP):
        gs.phase = phase
        assert gs.question_void.can_void() is False


# ----------------------------------------------------------------------
# Teams
# ----------------------------------------------------------------------


def test_a_team_score_goes_back_too(tmp_path: Path) -> None:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Ben", "Cem"):
        gs.add_player(name)
    team = gs.create_team("Sofa", "Anna")
    gs.join_team(team["team_id"], "Ben")
    gs.start_game(
        num_rounds=5, lightning_enabled=False, hot_seat_enabled=False,
        powerups_enabled=False,
    )
    sofa = gs.team_registry.get(team["team_id"])
    gs.start_next_question()
    gs.submit_answer("Anna", _right(gs))
    gs.submit_answer("Cem", _wrong(gs))
    gs.evaluate_round()
    assert sofa.score > 0

    gs.question_void.void()

    assert sofa.score == 0
    assert sofa.streak == 0
    assert sofa.round_history == []


# ----------------------------------------------------------------------
# What the screens are sent
# ----------------------------------------------------------------------


def test_the_reveal_message_says_struck(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    builder = RoundMessageBuilder()
    scored = builder.build_round_summary(gs)
    assert "voided" not in scored

    gs.question_void.void()
    msg = builder.build_round_summary(gs)
    assert msg["voided"] is True
    assert all(row["points_earned"] == 0 for row in msg["all_answers"])
    assert [row["score"] for row in msg["leaderboard"]] == [0, 0]
    # The answers are still on it.
    assert {row["player_name"]: row["correct"] for row in msg["all_answers"]} == {
        "Tom": True, "Lena": False,
    }

    snap = serialize_state_snapshot(gs)
    assert snap["round_summary"]["voided"] is True


def test_the_wire_contract_knows_the_new_message() -> None:
    assert "void_question" in protocol.CLIENT_MESSAGE_TYPES
    assert "voided" in protocol.SERVER_FRAMES["round_summary"].optional
    assert "auto_advance" in protocol.SERVER_FRAMES


# ----------------------------------------------------------------------
# The socket handler
# ----------------------------------------------------------------------


def _handler(gs: QuizifyGameState, tmp_path: Path) -> MagicMock:
    h = MagicMock()
    h.conn.send_error = AsyncMock()
    h.conn.broadcast = AsyncMock()
    h.round_out.send_round_summary = AsyncMock()
    h.hot_seat_out.send_hot_seat_result = AsyncMock()
    h.send_scoring_status = AsyncMock()
    h.flag_store = FlagStore(_Runtime(tmp_path))
    h.player_for_ws.return_value = gs.get_player("Tom")
    return h


def _send(h: MagicMock, gs: QuizifyGameState, data: dict) -> None:
    asyncio.run(void_handlers.handle_void_question(h, MagicMock(), data, gs))


def _flags(tmp_path: Path) -> list[dict]:
    path = tmp_path / "flagged.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def test_confirm_strikes_reports_and_resends_the_reveal(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    qid = gs.get_current_question().id
    h = _handler(gs, tmp_path)

    _send(h, gs, {"type": "void_question", "stage": "confirm", "report": True})

    assert gs.get_round_summary().voided is True
    h.round_out.send_round_summary.assert_awaited_once_with(gs)
    h.schedule_auto_advance.assert_called_once_with(gs)
    flags = _flags(tmp_path)
    assert [(f["question_id"], f["reason"], f["player_name"]) for f in flags] == [
        (qid, void_handlers.VOID_FLAG_REASON, "Tom"),
    ]


def test_confirm_without_report_writes_no_flag(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    h = _handler(gs, tmp_path)
    _send(h, gs, {"stage": "confirm", "report": False})
    assert gs.get_round_summary().voided is True
    assert _flags(tmp_path) == []


def test_a_refused_strike_gets_the_host_code(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena")
    gs.start_next_question()
    h = _handler(gs, tmp_path)
    _send(h, gs, {"stage": "confirm", "report": True})
    h.conn.send_error.assert_awaited_once()
    assert h.conn.send_error.await_args.args[1] == const.ERR_HOST_CANNOT_VOID
    assert _flags(tmp_path) == []


def test_a_hot_seat_strike_resends_the_settlement(tmp_path: Path) -> None:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Ben", "Cem"):
        gs.add_player(name)
    gs.start_game(num_rounds=10, hot_seat_seed=7, lightning_enabled=False)
    _hot_seat_reveal(gs)
    h = _handler(gs, tmp_path)
    _send(h, gs, {"stage": "confirm"})
    h.hot_seat_out.send_hot_seat_result.assert_awaited_once_with(gs, gs.hot_seat)
    h.round_out.send_round_summary.assert_not_awaited()


def test_the_open_sheet_holds_the_countdown(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Tom", "Lena", auto_advance=30)
    _play_round(gs, right=["Tom"], wrong=["Lena"])
    gs.arm_auto_advance()
    assert gs.auto_advance_status() is not None
    h = _handler(gs, tmp_path)

    _send(h, gs, {"stage": "hold"})
    assert gs.auto_advance_status() is None
    h.cancel_auto_advance.assert_called_once()
    h.conn.broadcast.assert_awaited_once_with(
        {"type": "auto_advance", "auto_advance": None, "held": False}
    )

    # Closing the sheet starts it over.
    h.schedule_auto_advance.side_effect = lambda game: game.arm_auto_advance()
    _send(h, gs, {"stage": "release"})
    h.schedule_auto_advance.assert_called_once_with(gs)
    assert gs.auto_advance_status() is not None


@pytest.mark.parametrize("lang", ("en", "de", "es", "fr"))
def test_every_language_has_the_new_texts(lang: str) -> None:
    bundle = json.loads((_I18N / f"{lang}.json").read_text(encoding="utf-8"))
    for section, key in (
        ("reveal", "voidPrompt"),
        ("reveal", "voided"),
        ("reveal", "voidedHint"),
        ("reveal", "voidedAnswer"),
        ("admin", "voidQuestion"),
        ("admin", "voidConfirm"),
        ("admin", "voidWarning"),
        ("admin", "voidAlsoFlag"),
        ("admin", "voidBtn"),
        ("dashboard", "voided"),
        ("errors", const.ERR_HOST_CANNOT_VOID),
    ):
        assert bundle[section][key], f"{lang}: {section}.{key}"
