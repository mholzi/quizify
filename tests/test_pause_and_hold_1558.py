"""Pause wherever a clock runs, Hold on the reveal (#1558).

Before #1558 ``PhaseController.pause`` only paused QUESTION_ACTIVE, and the
reveal's auto-advance kept running. A doorbell during the final round's
betting window, the Hot Seat or a Lightning question let the game run on
without whoever went to the door, and so did one after a question with
auto-advance on.

Approved design (variant C):

* Wherever players answer or bid against a clock — the betting window, the Hot
  Seat's auction and question, a Lightning question — the existing Pause with
  the existing pause screen. Every clock stops and resumes where it stood.
* The pause screen gets one line: where the game stands and where the clock
  stopped ("Lightning round · clock stopped at 0:09").
* On a reveal that counts down, "Hold" stops the auto-advance for that reveal
  only. Answer and leaderboard stay; the screens say "On hold".
* "Hold" and the #1560 void sheet (which holds the countdown while it is open)
  coexist: closing the sheet or voiding does not undo a Hold.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify.game import phase_controller
from custom_components.quizify.game.drivers import (
    HotSeatDriver,
    LightningDriver,
    WagerWindowDriver,
)
from custom_components.quizify.game.phase_controller import GamePhase
from custom_components.quizify.game.state import QuizifyGameState
from custom_components.quizify.server import (
    game_commands,
    round_flow,
    void_handlers,
    wager_handlers,
)
from custom_components.quizify.server.serializers import serialize_state_snapshot

_ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "quizify"
_WWW = _ROOT / "www"
_I18N = _WWW / "i18n"


class _Runtime:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path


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


def _wager_game(tmp_path: Path) -> QuizifyGameState:
    """A one-question game parked in its betting window."""
    gs = _game(tmp_path, "Anna", "Tom", num_rounds=1)
    gs.start_next_question()
    assert gs.phase == GamePhase.WAGER_ACTIVE
    return gs


def _hot_seat_game(tmp_path: Path) -> QuizifyGameState:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    for name in ("Anna", "Ben", "Cem"):
        gs.add_player(name)
    gs.start_game(num_rounds=10, hot_seat_seed=7, lightning_seed=7)
    for player in gs.get_players():
        player.score = 40
    gs.round = 4
    gs.phase = GamePhase.ANSWER_REVEAL
    assert gs.start_hot_seat_auction() is True
    return gs


def _lightning_game(tmp_path: Path) -> QuizifyGameState:
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    gs.add_player("Anna")
    gs.add_player("Tom")
    assert gs.start_lightning_round() is True
    assert gs.begin_lightning_questions() is True
    return gs


def _pretend_paused_for(gs: QuizifyGameState, seconds: float) -> None:
    """Move the pause's start back, as if it had lasted ``seconds``."""
    gs._phase_controller.paused_at -= seconds


def _play_round(gs: QuizifyGameState) -> None:
    assert gs.start_next_question() is not None
    q = gs.get_current_question()
    right = next(i for i, a in enumerate(q.answers) if a.correct)
    for player in gs.get_players():
        gs.submit_answer(player.name, right)
    if gs.phase != GamePhase.ANSWER_REVEAL:
        gs.evaluate_round()
    assert gs.phase == GamePhase.ANSWER_REVEAL


# ---------------------------------------------------------------------------
# Which phases pause
# ---------------------------------------------------------------------------


def test_every_clock_phase_is_pausable() -> None:
    assert {
        GamePhase.QUESTION_ACTIVE,
        GamePhase.WAGER_ACTIVE,
        GamePhase.HOT_SEAT_AUCTION,
        GamePhase.HOT_SEAT,
        GamePhase.LIGHTNING,
    } == getattr(phase_controller, "PAUSABLE_PHASES", None)


def test_the_reveals_do_not_pause(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Anna", "Tom")
    _play_round(gs)
    assert gs.pause() is False
    assert gs.phase == GamePhase.ANSWER_REVEAL


def test_the_lightning_intro_does_not_pause(tmp_path: Path) -> None:
    """No player clock on the splash yet; it starts by itself."""
    gs = QuizifyGameState(runtime=_Runtime(tmp_path), entry_id="test")
    gs.add_player("Anna")
    assert gs.start_lightning_round() is True
    assert gs.lightning_splash_pending is True
    assert gs.pause() is False
    assert gs.phase == GamePhase.LIGHTNING


# ---------------------------------------------------------------------------
# The clocks stop and resume where they stood
# ---------------------------------------------------------------------------


def test_the_betting_window_keeps_its_seconds(tmp_path: Path) -> None:
    gs = _wager_game(tmp_path)
    before = gs.wager_window_remaining()
    assert gs.pause() is True
    assert gs.phase == GamePhase.PAUSED
    assert gs.paused_from == GamePhase.WAGER_ACTIVE
    # No bet lands while the room is paused.
    h = MagicMock()
    h.player_for_ws.return_value = gs.get_player("Anna")
    h.conn.send_error = AsyncMock()
    h.wager_out = MagicMock()
    asyncio.run(
        wager_handlers.handle_submit_wager(h, MagicMock(), {"wager": 50}, gs)
    )
    assert gs.get_player("Anna").wager is None

    _pretend_paused_for(gs, 8.0)
    gs._phase_controller.wager_window_start -= 8.0  # the wall clock ran on
    assert gs.resume() is True
    assert gs.phase == GamePhase.WAGER_ACTIVE
    assert gs.wager_window_remaining() == pytest.approx(before, abs=0.3)


def test_the_hot_seat_auction_keeps_its_seconds(tmp_path: Path) -> None:
    gs = _hot_seat_game(tmp_path)
    hs = gs.hot_seat
    before = hs.time_remaining()
    assert gs.pause() is True
    assert gs.paused_from == GamePhase.HOT_SEAT_AUCTION

    _pretend_paused_for(gs, 9.0)
    # The round object's clock is shifted on resume, not frozen in place.
    hs._clock_start -= 9.0
    assert gs.resume() is True
    assert gs.phase == GamePhase.HOT_SEAT_AUCTION
    assert hs.time_remaining() == pytest.approx(before, abs=0.3)


def test_the_hot_seat_question_keeps_its_seconds(tmp_path: Path) -> None:
    gs = _hot_seat_game(tmp_path)
    gs.hot_seat.record_bid("Anna", 50)
    assert gs.close_hot_seat_auction() == "Anna"
    hs = gs.hot_seat
    hs.start_answer_clock()
    before = hs.time_remaining()
    assert gs.pause() is True
    assert gs.paused_from == GamePhase.HOT_SEAT

    _pretend_paused_for(gs, 6.0)
    hs._clock_start -= 6.0
    assert gs.resume() is True
    assert gs.phase == GamePhase.HOT_SEAT
    assert hs.time_remaining() == pytest.approx(before, abs=0.3)


def test_a_lightning_question_keeps_its_seconds(tmp_path: Path) -> None:
    gs = _lightning_game(tmp_path)
    lr = gs.lightning
    lr.restart_clock()
    lr._question_start -= 6.0  # 9 s left of 15
    before = lr.time_remaining()
    assert gs.pause() is True
    assert gs.paused_from == GamePhase.LIGHTNING

    _pretend_paused_for(gs, 20.0)
    lr._question_start -= 20.0
    assert gs.resume() is True
    assert gs.phase == GamePhase.LIGHTNING
    assert lr.time_remaining() == pytest.approx(before, abs=0.3)
    assert not lr.is_expired()


def test_a_guest_joining_a_paused_betting_window_is_not_late(tmp_path: Path) -> None:
    """Only a question in flight makes a joiner late (#727)."""
    gs = _wager_game(tmp_path)
    assert gs.pause() is True
    gs.add_player("Mia")
    assert gs.get_player("Mia").joined_late is False


def test_a_guest_joining_a_paused_question_is_still_late(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Anna", "Tom")
    gs.start_next_question()
    assert gs.pause() is True
    gs.add_player("Mia")
    assert gs.get_player("Mia").joined_late is True


# ---------------------------------------------------------------------------
# The pause screen's new line
# ---------------------------------------------------------------------------


def test_the_snapshot_says_where_the_game_stopped(tmp_path: Path) -> None:
    gs = _lightning_game(tmp_path)
    lr = gs.lightning
    lr.restart_clock()
    lr._question_start -= 5.6  # 9.4 s left → the clock reads 0:10
    assert gs.pause() is True

    snap = serialize_state_snapshot(gs)
    assert snap["phase"] == "PAUSED"
    where = snap["pause_where"]
    assert where["phase"] == "LIGHTNING"
    assert where["clock"] == 10
    assert where["lightning_index"] == 0
    assert where["lightning_total"] == lr.num_questions


def test_a_paused_question_says_which_question(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Anna", "Tom", num_rounds=10)
    gs.start_next_question()
    assert gs.pause() is True
    where = serialize_state_snapshot(gs)["pause_where"]
    assert where["phase"] == "QUESTION_ACTIVE"
    assert (where["round"], where["total_rounds"]) == (1, 10)
    assert isinstance(where["clock"], int)


def test_no_pause_line_outside_a_pause(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Anna", "Tom")
    gs.start_next_question()
    assert "pause_where" not in serialize_state_snapshot(gs)
    assert gs.pause_rules.where() is None


# ---------------------------------------------------------------------------
# The socket layer stops and restarts the right loop
# ---------------------------------------------------------------------------


def _command_handler() -> MagicMock:
    h = MagicMock()
    h.conn.broadcast = AsyncMock()
    h.snapshot.side_effect = lambda gs: {"phase": gs.phase.value}
    h.broadcast_state_projected = AsyncMock()
    return h


@pytest.mark.parametrize(
    ("make", "stopped"),
    [
        (_lightning_game, "cancel_lightning_loop"),
        (_hot_seat_game, "cancel_hot_seat_loop"),
    ],
)
def test_pausing_a_detour_stops_its_loop(tmp_path: Path, make, stopped: str) -> None:
    gs = make(tmp_path)
    h = _command_handler()
    assert asyncio.run(game_commands.admin_action_pause(h, gs)) is True
    getattr(h, stopped).assert_called_once()
    h.cancel_timer_tick.assert_called_once()
    assert h.conn.broadcast.await_args.args[0]["phase"] == "PAUSED"


def test_pausing_a_question_leaves_the_detour_loops_alone(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Anna", "Tom")
    gs.start_next_question()
    h = _command_handler()
    assert asyncio.run(game_commands.admin_action_pause(h, gs)) is True
    h.cancel_lightning_loop.assert_not_called()
    h.cancel_hot_seat_loop.assert_not_called()


def test_resume_restarts_the_betting_window_with_what_was_left(tmp_path: Path) -> None:
    gs = _wager_game(tmp_path)
    h = _command_handler()
    assert asyncio.run(game_commands.admin_action_pause(h, gs)) is True
    assert asyncio.run(game_commands.admin_action_resume(h, gs)) is True
    h.start_wager_window.assert_called_once_with(gs, resumed=True)
    h.start_timer_tick.assert_not_called()
    h.broadcast_state_projected.assert_awaited_once_with(gs)


def test_resume_restarts_the_lightning_loop_mid_question(tmp_path: Path) -> None:
    gs = _lightning_game(tmp_path)
    h = _command_handler()
    asyncio.run(game_commands.admin_action_pause(h, gs))
    assert asyncio.run(game_commands.admin_action_resume(h, gs)) is True
    h.start_lightning_loop.assert_called_once_with(gs, resumed=True)
    h.start_timer_tick.assert_not_called()


def test_resume_restarts_the_hot_seat_loop(tmp_path: Path) -> None:
    gs = _hot_seat_game(tmp_path)
    h = _command_handler()
    asyncio.run(game_commands.admin_action_pause(h, gs))
    assert asyncio.run(game_commands.admin_action_resume(h, gs)) is True
    h.start_hot_seat_loop.assert_called_once_with(gs)
    h.start_timer_tick.assert_not_called()


def test_resume_of_a_question_is_unchanged(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Anna", "Tom")
    gs.start_next_question()
    h = _command_handler()
    asyncio.run(game_commands.admin_action_pause(h, gs))
    assert asyncio.run(game_commands.admin_action_resume(h, gs)) is True
    h.start_timer_tick.assert_called_once_with(gs)
    h.start_wager_window.assert_not_called()
    h.start_lightning_loop.assert_not_called()
    h.start_hot_seat_loop.assert_not_called()


# ---------------------------------------------------------------------------
# The drivers pick up where they stopped
# ---------------------------------------------------------------------------


def test_a_resumed_lightning_loop_does_not_resend_the_question(tmp_path: Path) -> None:
    gs = _lightning_game(tmp_path)
    gs.lightning.restart_clock()
    out = MagicMock()
    out.send_lightning_question = AsyncMock()
    out.send_lightning_tick = AsyncMock()
    out.send_lightning_recap = AsyncMock()
    driver = LightningDriver(out, splash_grace=0.0, splash_hold=0.0)

    async def _run_briefly() -> None:
        task = asyncio.ensure_future(driver.run(gs, resumed=True))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(_run_briefly())
    out.send_lightning_question.assert_not_awaited()
    out.send_lightning_tick.assert_awaited()


def _seated(tmp_path: Path) -> QuizifyGameState:
    gs = _hot_seat_game(tmp_path)
    # Settling writes the question history to disk; not what these test.
    gs._flush_history = lambda **_kw: None  # type: ignore[method-assign]
    gs.hot_seat.record_bid("Anna", 50)
    assert gs.close_hot_seat_auction() == "Anna"
    return gs


def _hot_seat_out() -> MagicMock:
    out = MagicMock()
    for name in (
        "send_hot_seat_tick",
        "send_hot_seat_no_bids",
        "send_hot_seat_awarded",
        "send_hot_seat_question",
        "send_hot_seat_result",
        "resume_normal_question",
    ):
        setattr(out, name, AsyncMock())
    return out


def test_a_resumed_hot_seat_question_is_not_sent_twice(tmp_path: Path) -> None:
    gs = _seated(tmp_path)
    hs = gs.hot_seat
    hs.question_sent = True
    hs.start_answer_clock()
    hs.answered = True  # the chair answered: the wait ends at once
    out = _hot_seat_out()
    asyncio.run(HotSeatDriver(out, reveal_hold=0.0).run(gs))
    out.send_hot_seat_question.assert_not_awaited()
    out.send_hot_seat_result.assert_awaited_once()


def test_a_pause_in_the_bid_reveal_sends_the_question_on_resume(tmp_path: Path) -> None:
    gs = _seated(tmp_path)
    hs = gs.hot_seat
    assert hs.question_sent is False
    out = _hot_seat_out()

    async def _answer_after_send(*_args) -> None:
        hs.answered = True

    out.send_hot_seat_question.side_effect = _answer_after_send
    asyncio.run(HotSeatDriver(out, reveal_hold=0.0).run(gs))
    out.send_hot_seat_question.assert_awaited_once()
    out.send_hot_seat_awarded.assert_not_awaited()
    assert hs.question_sent is True


def test_a_resumed_betting_window_does_not_reopen(tmp_path: Path) -> None:
    gs = _wager_game(tmp_path)
    out = MagicMock()
    out.close_wager_window = AsyncMock()
    sink = MagicMock()
    driver = WagerWindowDriver(out, duration=0.0, milestones=sink, resumed=True)
    asyncio.run(driver.run(gs))
    out.close_wager_window.assert_awaited_once_with(gs)
    sink.wager_open.assert_not_called()


def test_start_wager_window_resumed_uses_what_is_left(tmp_path: Path) -> None:
    gs = _wager_game(tmp_path)
    gs._phase_controller.wager_window_start -= 12.0
    seen: dict = {}

    class _Recording:
        def __init__(self, out, *, duration, milestones=None, resumed=False) -> None:  # noqa: ANN001
            seen.update(duration=duration, resumed=resumed)

        def run(self, game_state):  # noqa: ANN001, ANN202
            async def _noop() -> None:
                return

            return _noop()

    h = MagicMock()
    h.runtime.create_background_task.side_effect = lambda coro, name: coro.close()
    orig = round_flow.WagerWindowDriver
    round_flow.WagerWindowDriver = _Recording
    try:
        round_flow.start_wager_window(h, gs, resumed=True)
    finally:
        round_flow.WagerWindowDriver = orig
    assert seen["resumed"] is True
    assert seen["duration"] == pytest.approx(gs.wager_window_remaining(), abs=0.3)


# ---------------------------------------------------------------------------
# Hold on the reveal
# ---------------------------------------------------------------------------


def _void_handler() -> MagicMock:
    h = MagicMock()
    h.conn.send_error = AsyncMock()
    h.conn.broadcast = AsyncMock()
    h.round_out.send_round_summary = AsyncMock()
    h.hot_seat_out.send_hot_seat_result = AsyncMock()
    h.send_scoring_status = AsyncMock()
    h.schedule_auto_advance.side_effect = lambda game: game.arm_auto_advance()
    return h


def _counting_reveal(tmp_path: Path) -> QuizifyGameState:
    gs = _game(tmp_path, "Anna", "Tom", auto_advance=30)
    _play_round(gs)
    gs.arm_auto_advance()
    assert gs.auto_advance_status() is not None
    return gs


def _hold(h: MagicMock, gs: QuizifyGameState) -> None:
    asyncio.run(void_handlers.handle_hold_auto_advance(h, MagicMock(), {}, gs))


def test_hold_stops_the_countdown_and_says_so(tmp_path: Path) -> None:
    gs = _counting_reveal(tmp_path)
    h = _void_handler()
    _hold(h, gs)
    h.cancel_auto_advance.assert_called_once()
    assert gs.auto_advance_status() is None
    assert gs.auto_advance_held() is True
    h.conn.broadcast.assert_awaited_once_with(
        {"type": "auto_advance", "auto_advance": None, "held": True}
    )
    # Answer and leaderboard stay: the game is still on the reveal.
    assert gs.phase == GamePhase.ANSWER_REVEAL
    snap = serialize_state_snapshot(gs)
    assert snap["auto_advance"] is None
    assert snap["auto_advance_held"] is True


def test_hold_is_a_no_op_without_a_countdown(tmp_path: Path) -> None:
    gs = _game(tmp_path, "Anna", "Tom")  # auto-advance Off
    _play_round(gs)
    h = _void_handler()
    _hold(h, gs)
    h.cancel_auto_advance.assert_not_called()
    h.conn.broadcast.assert_not_awaited()
    assert gs.auto_advance_held() is False


def test_nothing_rearms_a_held_reveal(tmp_path: Path) -> None:
    gs = _counting_reveal(tmp_path)
    _hold(_void_handler(), gs)
    assert gs.arm_auto_advance() == 0
    assert gs.auto_advance_status() is None
    assert gs.auto_advance_held() is True


def test_the_void_sheet_does_not_undo_a_hold(tmp_path: Path) -> None:
    """#1560's sheet holds the countdown while open and restarts it on close."""
    gs = _counting_reveal(tmp_path)
    _hold(_void_handler(), gs)
    h = _void_handler()

    asyncio.run(
        void_handlers.handle_void_question(h, MagicMock(), {"stage": "hold"}, gs)
    )
    asyncio.run(
        void_handlers.handle_void_question(h, MagicMock(), {"stage": "release"}, gs)
    )
    assert gs.auto_advance_status() is None
    assert gs.auto_advance_held() is True

    asyncio.run(
        void_handlers.handle_void_question(h, MagicMock(), {"stage": "confirm"}, gs)
    )
    assert gs.get_round_summary().voided is True
    assert gs.auto_advance_status() is None
    assert gs.auto_advance_held() is True


def test_hold_counts_for_this_reveal_only(tmp_path: Path) -> None:
    gs = _counting_reveal(tmp_path)
    _hold(_void_handler(), gs)
    _play_round(gs)
    assert gs.auto_advance_held() is False
    assert gs.arm_auto_advance() == 30


def test_a_held_reveal_sent_again_stays_held(tmp_path: Path) -> None:
    from custom_components.quizify.server.broadcasters import (  # noqa: PLC0415
        RoundBroadcaster,
    )

    gs = _counting_reveal(tmp_path)
    _hold(_void_handler(), gs)
    conn = MagicMock()
    conn.broadcast = AsyncMock()
    messages = MagicMock()
    messages.build_round_summary.return_value = {"type": "round_summary"}
    out = RoundBroadcaster(lambda: conn, messages)
    asyncio.run(out.send_round_summary(gs))
    sent = conn.broadcast.await_args.args[0]
    assert sent["auto_advance_held"] is True
    assert "auto_advance" not in sent


def test_the_next_question_forgets_the_reveal_state(tmp_path: Path) -> None:
    """A detour hands back to this round: no stale countdown or hold."""
    gs = _counting_reveal(tmp_path)
    _hold(_void_handler(), gs)
    h = MagicMock()
    h.start_auto_lightning = AsyncMock()
    h.deliver_question = AsyncMock()
    gs.should_trigger_lightning = lambda: True  # type: ignore[method-assign]
    asyncio.run(round_flow.start_next_question(h, gs))
    h.start_auto_lightning.assert_awaited_once()
    assert gs.auto_advance_held() is False


# ---------------------------------------------------------------------------
# Screens and words
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ("en", "de", "es", "fr"))
def test_every_language_has_the_new_texts(lang: str) -> None:
    bundle = json.loads((_I18N / f"{lang}.json").read_text(encoding="utf-8"))
    for section, key in (
        ("admin", "hold"),
        ("reveal", "held"),
        ("reveal", "heldHint"),
        ("game", "pausedWhere"),
        ("game", "pausedAtWager"),
        ("game", "pausedAtAuction"),
        ("game", "pausedAtHotSeat"),
    ):
        assert bundle[section][key], f"{lang}: {section}.{key}"
    assert "{phase}" in bundle["game"]["pausedWhere"]
    assert "{time}" in bundle["game"]["pausedWhere"]


def test_the_lightning_start_text_no_longer_promises_no_pauses() -> None:
    de = json.loads((_I18N / "de.json").read_text(encoding="utf-8"))
    assert de["lightning"]["startHint"] == (
        "5 schnelle Fragen, je 15 Sekunden, direkt hintereinander"
    )
    for lang in ("en", "es", "fr"):
        text = json.loads((_I18N / f"{lang}.json").read_text(encoding="utf-8"))[
            "lightning"
        ]["startHint"].lower()
        for word in ("no break", "sin pausa", "sans pause"):
            assert word not in text, lang


def test_the_host_phone_has_a_hold_button() -> None:
    html = (_WWW / "player.html").read_text(encoding="utf-8")
    bar = html[html.index('id="reveal-admin-controls"') :]
    bar = bar[: bar.index("</div>")]
    assert 'id="hold-auto-advance-btn"' in bar
    assert 'data-i18n="admin.hold"' in bar
    core = (_WWW / "js" / "player-core.js").read_text(encoding="utf-8")
    assert "'hold_auto_advance'" in core


def test_the_screens_draw_the_hold_and_the_pause_line() -> None:
    reveal = (_WWW / "js" / "player-reveal.js").read_text(encoding="utf-8")
    assert "header-auto-advance-held" in reveal
    assert "hold-auto-advance-btn" in reveal
    html = (_WWW / "player.html").read_text(encoding="utf-8")
    assert 'data-i18n="reveal.held"' in html
    assert 'data-i18n="reveal.heldHint"' in html
    assert 'id="pause-where"' in html
    tv = (_WWW / "js" / "dashboard.js").read_text(encoding="utf-8")
    assert "reveal.held" in tv
    assert "pause_where" in tv
    core = (_WWW / "js" / "player-core.js").read_text(encoding="utf-8")
    assert "pause_where" in core
    assert "auto_advance_held" in core


def test_the_lovelace_card_is_unchanged() -> None:
    """Markus' decision: the host card stays as it is."""
    card = (_WWW / "cards" / "quizify-host-card.js").read_text(encoding="utf-8")
    assert "hold_auto_advance" not in card
