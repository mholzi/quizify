"""The host's seat has one owner on the client, with one lifetime (#1346).

The admin page kept its own copy of the host's seat token
(``quizify_admin_seat_token``, #1209), next to the host seat
``QuizifyClientCore`` keeps for the redirect to ``/quizify/player`` (#1212).
Same seat, same tab, two lifetimes: the admin copy was dropped when the game
started, the host seat had to outlive the redirect. A token the server rotated
on one page could be stale in the other copy.

Now ``client-core.js`` owns the seat alone. It lives in this tab from
``joined`` until the seat ends (a reset, a ``reconnect_failed``, the player
page's forgetIdentity, or the age limit); a started game does not end it.
Which page may *use* it stays the callers' rule: the admin page only in the
lobby, the player page only under ``?admin=true``.

Run for real under node with the real ``client-core.js``: the admin page
pieces from the #1209 harness (one tab across reloads) and the player page
``connect()`` from the #1212 harness (tabs of one browser).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.test_admin_lobby_reload_1209 import _run as _run_admin
from tests.test_host_seat_storage_1212 import _HOST_JOINS, _reconnect
from tests.test_host_seat_storage_1212 import _run as _run_browser

_REPO = Path(__file__).resolve().parent.parent
_ADMIN_JS = _REPO / "custom_components" / "quizify" / "www" / "js" / "admin.js"

_NEEDS_NODE = pytest.mark.skipif(
    shutil.which("node") is None, reason="node not installed"
)

_NO_SEAT = {"token": None, "name": None, "game": None}


def test_the_admin_page_keeps_no_seat_of_its_own() -> None:
    source = _ADMIN_JS.read_text("utf-8")
    assert "ADMIN_SEAT_TOKEN_KEY" not in source
    assert "quizify_admin_seat_token" not in source
    assert "quizify_host_seat" not in source, "the key names belong to client-core"


@_NEEDS_NODE
def test_game_start_keeps_the_seat_for_the_redirect() -> None:
    """Start, the redirect, and a reload mid-game on the player page all
    reconnect with the one live token."""
    out = _run_browser(
        _HOST_JOINS
        + """
adminFrame({ type: 'game_state', phase: 'QUESTION_ACTIVE' });   // Start
out.afterStart = C.getHostSeat();
page('host', '?name=Host&admin=true&reconnect=1');              // the redirect
state.playerName = 'Host';
out.redirect = openSocket();
pu.saveSession('host-seat-3', 'Host');                          // reconnected
page('host', '?name=Host&admin=true&reconnect=1');              // reload mid-game
state.playerName = 'Host';
out.reload = openSocket();
"""
    )
    assert out["afterStart"]["token"] == "host-seat-2"
    assert out["redirect"] == _reconnect("host-seat-2")
    assert out["reload"] == _reconnect("host-seat-3")


@_NEEDS_NODE
@pytest.mark.parametrize(
    "end",
    [
        "adminFrame({ type: 'game_reset' });",
        "adminFrame({ type: 'reconnect_failed', reason: 'unknown' });",
    ],
    ids=["reset", "reconnect-failed"],
)
def test_the_seat_ends_with_a_reset_or_a_dead_token(end: str) -> None:
    """Nothing to take back: the redirect then joins afresh instead of
    reconnecting with a token the server no longer honours."""
    out = _run_browser(
        _HOST_JOINS
        + end
        + """
out.seat = C.getHostSeat();
page('host', '?name=Host&admin=true&reconnect=1');
out.session = C.getSession();
"""
    )
    assert out["seat"] == _NO_SEAT
    assert out["session"] == _NO_SEAT


@_NEEDS_NODE
def test_a_second_tab_holds_no_host_seat() -> None:
    """#1212 still holds: the seat is this tab's, whichever page asks."""
    out = _run_browser(
        _HOST_JOINS
        + """
page('second', '');
out.admin = C.getHostSeat();
page('second', '?name=Host&admin=true&reconnect=1');
out.player = C.getSession();
page('host', '');
out.own = C.getHostSeat();
"""
    )
    assert out["admin"] == _NO_SEAT
    assert out["player"] == _NO_SEAT
    assert out["own"]["token"] == "host-seat-2"


@_NEEDS_NODE
def test_host_reload_in_the_lobby_uses_the_shared_seat() -> None:
    r = _run_admin(
        """
        hostJoinsAndOpensLobby();
        page();                                   // the reload
        confirm();
        R.sent = sent[0];
        R.seat = window.QuizifyClientCore.getHostSeat();
        """
    )
    assert r["sent"] == {"type": "reconnect", "session_token": "seat-1", "name": "Host"}
    assert r["seat"]["name"] == "Host"


@_NEEDS_NODE
def test_back_in_the_lobby_after_a_game_the_admin_page_takes_the_live_token() -> None:
    """The player page rotated the token during the game. The admin copy used
    to be gone by then, so the host page in the next lobby left the seat to
    the lobby grace; the one store now hands it the live token."""
    r = _run_admin(
        """
        hostJoinsAndOpensLobby();
        routeMessage({ type: 'game_state', phase: 'QUESTION_ACTIVE' });  // Start
        // The player page in this tab: its reconnect rotated the token.
        window.QuizifyClientCore.saveHostSeat('seat-3', 'Host');
        page();                                   // back on /quizify/admin
        confirm();
        R.sent = sent[0];
        """
    )
    assert r["sent"] == {"type": "reconnect", "session_token": "seat-3", "name": "Host"}


@_NEEDS_NODE
def test_the_admin_page_does_not_use_a_seat_under_another_name() -> None:
    r = _run_admin(
        """
        hostJoinsAndOpensLobby();
        window.QuizifyClientCore.saveHostSeat('seat-x', 'Someone');
        page();
        confirm([{ name: 'Host', connected: false },
                 { name: 'Someone', connected: true }]);
        R.sent = types();
        R.seat = window.QuizifyClientCore.getHostSeat();
        """
    )
    assert "reconnect" not in r["sent"]
    assert r["seat"]["token"] is None
