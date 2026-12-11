"""The one rule for "is this connection the host" (#1346).

Before #1346 the answer was spelled out three times in ``_handle_message``:

- WS-level admin only, for ``admin_connect``, the ``_WS_ADMIN_ONLY`` set and
  the stripping of the ``tts`` / ``house`` blocks off ``start_game`` (#724);
- the admin-as-player relaxation ``is_authorized_admin`` for the
  ``admin_required`` half of the dispatch table (#208, #586);
- the orphaned-crown escape hatch ``is_reset_authorized`` for ``reset_game``
  (#207, #726, #842).

They are one ladder, not three rules. A connection holds exactly one
:class:`HostRole`; a message type demands one :class:`HostCapability`;
:func:`may` is the only place that compares the two. Every gate in
``websocket.py`` asks :func:`may`, and ``admin_auth.is_authorized_admin`` /
``admin_auth.is_reset_authorized`` are kept as thin wrappers over it for the
callers and tests that still use those names.

What this module does NOT decide: who gets the crown on a join
(``admin_claim.py``, #358/#1339), whether a ``role=admin`` socket gets the
WS admin role (``admin_auth.grant_admin``, #168/#359), and which session
tokens a reclaimed seat keeps (``join_handlers.py``, #1338). Those produce the
inputs read here (the socket's ``is_admin`` flag and ``PlayerSession.is_admin``)
and are unchanged.
"""

from __future__ import annotations

import enum
import time
from typing import TYPE_CHECKING

#: Seconds the room must have had no host before a guest may send
#: ``reset_game`` (#1417). Well past every reconnect window: the admin session
#: grace (120 s), the player grace (60 s) and a phone waking from its lock
#: screen. Since #1339/#1404 the admin token always wins the crown back, so a
#: host who is merely away recovers on their own; the hatch is only for a host
#: who is not coming back. The phones arm their reset buttons and the TV line
#: on the same clock (``RESET_AFFORDANCE_DELAY_MS`` in player-core.js,
#: ``PAUSED_ESCAPE_DELAY_MS`` in dashboard.js).
GUEST_RESET_AFTER_HOST_GONE = 300.0

if TYPE_CHECKING:  # pragma: no cover - typing only
    from aiohttp import web

    from custom_components.quizify.game.state import QuizifyGameState
    from custom_components.quizify.server.ports import HostRolePort


class HostRole(enum.IntEnum):
    """What one connection is, in ascending order of trust."""

    #: A phone, the television, or an admin page that was refused the role.
    NONE = 0
    #: The socket of the player session that wears the crown (#208).
    CROWNED_PLAYER = 1
    #: A ``?role=admin`` socket granted the WS admin role by a valid admin
    #: token or the first-run bootstrap (#168, #359).
    ADMIN_TAB = 2


class HostCapability(enum.Enum):
    """What a message type demands of the connection that sends it."""

    #: Any connection (player messages: join, answers, teams, ...).
    ANYONE = "anyone"
    #: The host: an admin tab or the crowned player (#208, #586).
    HOST = "host"
    #: An admin tab only. These reach Home Assistant service calls with
    #: host-supplied entity ids, which the ``is_admin: true`` join claim was
    #: never meant to unlock (#724). ``admin_connect`` too: it hands out the
    #: admin session token.
    ADMIN_TAB = "admin_tab"
    #: The host, or anyone once nobody has hosted for
    #: ``GUEST_RESET_AFTER_HOST_GONE`` seconds (``reset_game``, #207, #1417).
    #: A guest's reset only returns the room to the lobby with every seat
    #: kept, so opening it in the long host-less case cannot escalate control.
    HOST_OR_ORPHANED = "host_or_orphaned"

    @property
    def needs_host(self) -> bool:
        """True for every capability a plain guest cannot normally use.

        Test seam (#1431): the dispatch tables are asserted through it.
        """
        return self is not HostCapability.ANYONE


class HostAbsenceClock:
    """How long the room has had no host (#1417).

    ``observe`` is fed every reading of ``_host_connected``. The clock starts
    on the first reading that finds no host and stops on the first that finds
    one. Every departure is read at once: the presence announcement (#848)
    runs on each disconnect, and every snapshot reads the flag too.
    """

    def __init__(self) -> None:
        self._gone_since: float | None = None

    def observe(self, connected: bool) -> bool:
        """Record one reading of the host flag and return it unchanged."""
        if connected:
            self._gone_since = None
        elif self._gone_since is None:
            self._gone_since = time.monotonic()
        return connected

    def gone_for(self, connected: bool) -> float:
        """Seconds without a host, 0.0 while one is connected."""
        if connected or self._gone_since is None:
            return 0.0
        return time.monotonic() - self._gone_since


def host_role(
    handler: HostRolePort,
    ws: web.WebSocketResponse,
    is_admin: bool,
    game_state: QuizifyGameState,
) -> HostRole:
    """Return the role of *ws*.

    *is_admin* is the WS admin flag ``handle`` keeps for this socket (set by
    ``grant_admin``, never revoked while the socket lives). The crown is read
    off the player session sitting on this very socket, never off a name the
    client sends.
    """
    if is_admin:
        return HostRole.ADMIN_TAB
    player = handler.player_for_ws(game_state, ws)
    if player is not None and player.is_admin:
        return HostRole.CROWNED_PLAYER
    return HostRole.NONE


def may(
    handler: HostRolePort,
    ws: web.WebSocketResponse,
    is_admin: bool,
    game_state: QuizifyGameState,
    capability: HostCapability,
) -> bool:
    """The single rule: may *ws* send a message that demands *capability*?"""
    if capability is HostCapability.ANYONE:
        return True
    role = host_role(handler, ws, is_admin, game_state)
    if capability is HostCapability.ADMIN_TAB:
        return role >= HostRole.ADMIN_TAB
    if role >= HostRole.CROWNED_PLAYER:
        return True
    if capability is HostCapability.HOST_OR_ORPHANED:
        # ``host_gone_for`` is measured from the moment ``_host_connected`` --
        # the flag the ``host_presence`` frame broadcasts (#842) -- turned
        # false, so the phones' clock and this rule start together. #1417: a
        # wifi blip or a locked phone no longer opens it; only a host gone
        # for good does.
        return handler.host_gone_for(game_state) >= GUEST_RESET_AFTER_HOST_GONE
    return False
