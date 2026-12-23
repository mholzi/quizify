"""Striking a wrong question from the reveal — the host's ``void_question`` (#1560).

One message, three stages, because the confirm sheet on the host's phone has
three moments:

* ``hold`` — the sheet opened. The reveal's auto-advance countdown (#1249)
  stops, so the next question cannot start under the host's thumb while they
  read the sheet.
* ``release`` — the sheet closed without striking. The countdown starts over,
  unless the host held the reveal (#1558): then it stays held.
* ``confirm`` — strike. Points, streaks and power-ups go back to where they
  stood before the question (``game/void_controller.py``), the room is sent
  the same reveal again marked as struck, and the countdown starts over so
  everyone gets to read the new verdict (a held reveal stays held, #1558).
  With ``report`` the question also lands in the flag log the 🚩 button
  writes to, so the pack gets fixed.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from custom_components.quizify.const import ERR_HOST_CANNOT_VOID
from custom_components.quizify.game.state import GamePhase

if TYPE_CHECKING:  # pragma: no cover - typing only
    from aiohttp import web

    from custom_components.quizify.game.state import QuizifyGameState
    from custom_components.quizify.server.ports import VoidPort

_LOGGER = logging.getLogger(__name__)

#: What the flag log says about a question the host struck.
VOID_FLAG_REASON = "voided by host"

STAGE_HOLD = "hold"
STAGE_RELEASE = "release"
STAGE_CONFIRM = "confirm"

async def _send_auto_advance(handler: VoidPort, game_state: QuizifyGameState) -> None:
    """Tell every screen what the reveal's countdown is doing now (#1249).

    ``held`` (#1558) says the host stopped it for this reveal: the screens
    show "On hold" where the countdown was, instead of nothing.
    """
    frame: dict[str, Any] = {
        "type": "auto_advance",
        "auto_advance": game_state.auto_advance_status(),
        "held": game_state.auto_advance_held(),
    }
    await handler.conn.broadcast(frame)


async def handle_hold_auto_advance(
    handler: VoidPort,
    ws: web.WebSocketResponse,
    data: dict,
    game_state: QuizifyGameState,
) -> None:
    """The host's "Hold" on a reveal that counts down (#1558).

    Stops the auto-advance for this reveal only: the answer and the
    leaderboard stay on screen, and the game waits for the host's Next. The
    next reveal counts down again. A no-op when nothing counts down (the
    setting is Off, the void sheet is open, or it is held already), like
    ``pause_game`` outside a question.
    """
    if (
        game_state.phase != GamePhase.ANSWER_REVEAL
        or game_state.auto_advance_status() is None
    ):
        return
    handler.cancel_auto_advance()
    game_state.hold_auto_advance()
    await _send_auto_advance(handler, game_state)


async def handle_void_question(
    handler: VoidPort,
    ws: web.WebSocketResponse,
    data: dict,
    game_state: QuizifyGameState,
) -> None:
    """The host's ``void_question`` message (#1560)."""
    stage = data.get("stage") or STAGE_CONFIRM

    if stage == STAGE_HOLD:
        if (
            game_state.phase == GamePhase.ANSWER_REVEAL
            and game_state.auto_advance_status() is not None
        ):
            handler.cancel_auto_advance()
            game_state.clear_auto_advance()
            await _send_auto_advance(handler, game_state)
        return

    if stage == STAGE_RELEASE:
        if (
            game_state.phase == GamePhase.ANSWER_REVEAL
            and game_state.auto_advance_status() is None
        ):
            handler.schedule_auto_advance(game_state)
            if game_state.auto_advance_status() is not None:
                await _send_auto_advance(handler, game_state)
        return

    if stage != STAGE_CONFIRM:
        await handler.conn.send_error(ws, ERR_HOST_CANNOT_VOID)
        return

    question_id = game_state.question_void.question_id()
    if game_state.question_void.void() is not None:
        await handler.conn.send_error(ws, ERR_HOST_CANNOT_VOID)
        return

    if data.get("report") and question_id:
        player = handler.player_for_ws(game_state, ws)
        try:
            await handler.flag_store.add(
                question_id,
                reason=VOID_FLAG_REASON,
                player_name=player.name if player is not None else "",
            )
        except Exception:  # noqa: BLE001 - a full disk must not undo the strike
            _LOGGER.exception("Could not record the voided question %s", question_id)

    game_state.notify_state_changed()
    if game_state.phase == GamePhase.HOT_SEAT_REVEAL:
        hs = game_state.hot_seat
        if hs is not None:
            await handler.hot_seat_out.send_hot_seat_result(game_state, hs)
        return

    # The countdown starts over, so the room gets to read the new verdict.
    handler.schedule_auto_advance(game_state)
    await handler.round_out.send_round_summary(game_state)
    await handler.send_scoring_status(game_state)
