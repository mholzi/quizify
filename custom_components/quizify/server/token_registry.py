"""Player session tokens: the one owner of who may resume which seat (#1345).

A session token lets a phone take its seat back after a socket drop. Three
maps describe the state of every token this process has handed out:

* ``_session_tokens`` — token → (player_name, issued_at): the live tokens.
* ``_rotated_tokens`` — old token → (current_token, player_name, rotated_at):
  rotation aliases (#1222), the short grace a rotated-out token keeps.
* ``_retired_tokens`` — token → (reason, retired_at): why a token died
  (#1182), so ``reconnect_failed`` can name the reason.

These used to live in ``ConnectionManager`` and every revoke path had to
remember to drop aliases by hand. They now change only through the methods
below, which keep these invariants:

1. A token resolves to a player only if it is live and inside
   ``_PLAYER_TOKEN_TTL``, or if it is a rotation alias that is still inside
   ``ROTATED_TOKEN_GRACE`` *and* its current token is live for the same
   player. An alias never seats anyone its current token could not.
2. Every token that leaves the live or alias map is recorded as retired
   with a reason, so a revoked, retired or lapsed token never resolves again.
3. Revoking a token, a player's tokens, or every token also drops every
   alias that stands in for them.
4. After ``rotate``, a player holds one live token plus, for at most
   ``ROTATED_TOKEN_GRACE`` seconds, the old token as an alias of it. This
   grace token is intentional (#1222): the new token reaches the phone in a
   frame a dropping socket can lose. It ends as soon as the new token is
   used, or when the window runs out.
5. Nothing here grows without bound: expired tokens and lapsed aliases are
   swept on every ``issue``, and the retired map is capped.

The token strings are opaque uuid4 values and are never persisted: a token
this process has never seen can only predate the last restart.
"""
from __future__ import annotations

import time
import uuid

_PLAYER_TOKEN_TTL = 24 * 60 * 60  # 24 hours

#: Why a ``reconnect_failed`` was sent (#1182). The phone picks its sentence
#: from this: ``reset`` -> "the host started a new game", ``restart`` ->
#: "Home Assistant was restarted", the other two keep the general hint.
RECONNECT_RESET = "reset"
RECONNECT_RESTART = "restart"
RECONNECT_EXPIRED = "expired"
RECONNECT_REMOVED = "removed"
RECONNECT_REASONS = frozenset(
    {RECONNECT_RESET, RECONNECT_RESTART, RECONNECT_EXPIRED, RECONNECT_REMOVED}
)
_RETIRED_TOKEN_CAP = 500

#: How long a rotated-out session token keeps resuming its seat (#1222).
#: ``handle_reconnect`` rotates the token and only then sends the new one in
#: the ``reconnected`` frame. A phone whose socket drops before it reads that
#: frame still holds the old token; without a grace window its next reconnect
#: found neither a live nor a retired token and was told "Home Assistant was
#: restarted". The old token stays an alias for the same player until this
#: window ends or the new token is used, whichever comes first.
ROTATED_TOKEN_GRACE = 60.0


class TokenRegistry:
    """Issue, rotate, revoke and resolve player session tokens."""

    def __init__(self) -> None:
        """Start with no tokens."""
        # Token → (player_name, issued_at_monotonic). Tokens older than
        # _PLAYER_TOKEN_TTL are treated as expired.
        self._session_tokens: dict[str, tuple[str, float]] = {}
        # Token → (reason, retired_at_monotonic) for tokens this process
        # took back (#1182). A phone that slept through a reset used to get a
        # bare ``reconnect_failed`` and read "we could not bring you back",
        # as if its own phone were at fault. Remembering WHY a token died
        # lets the server say "reset", "removed" or "expired" — and a token
        # this process never issued at all can only come from before a
        # restart, since session tokens live in memory.
        self._retired_tokens: dict[str, tuple[str, float]] = {}
        # Old token → (current_token, player_name, rotated_at_monotonic) for
        # tokens rotated out by a reconnect (#1222). An alias resolves only
        # to its own player, only while ``current_token`` is still live for
        # that same player, and only for ROTATED_TOKEN_GRACE seconds after
        # the first rotation: it never seats anyone the old token could not.
        self._rotated_tokens: dict[str, tuple[str, str, float]] = {}

    # ------------------------------------------------------------------
    # Public operations
    # ------------------------------------------------------------------

    def issue(self, player_name: str) -> str:
        """Create and store a new session token for *player_name*."""
        self.expire()
        token = str(uuid.uuid4())
        self._session_tokens[token] = (player_name, time.monotonic())
        return token

    def rotate(self, old_token: str, player_name: str) -> str:
        """Retire *old_token* and issue a fresh one for *player_name*.

        #1222: the new token reaches the phone only in the ``reconnected``
        frame that follows, which a dropping socket can lose. *old_token*
        therefore stays an alias of the new token for ROTATED_TOKEN_GRACE
        seconds (see ``_resolve_alias``), bound to the same player.
        """
        alias = self._rotated_tokens.pop(old_token, None)
        if alias is not None and alias[1] == player_name:
            # The phone came back on the alias: it never got the token the
            # last rotation issued. That token is withdrawn so only one
            # credential stays live, and the alias now points at the fresh
            # one — but keeps its ORIGINAL rotation time, so the window is
            # never stretched by reconnecting on the old token.
            undelivered, _owner, rotated_at = alias
            if self._session_tokens.pop(undelivered, None) is not None:
                self._retire(undelivered, RECONNECT_EXPIRED)
            new_token = self.issue(player_name)
            self._rotated_tokens[old_token] = (new_token, player_name, rotated_at)
            return new_token
        if alias is not None:
            self._retire(old_token, RECONNECT_EXPIRED)
        # *old_token* was the live one, so the phone demonstrably got it:
        # any alias still pointing at it has served its purpose.
        self._drop_aliases_where(RECONNECT_EXPIRED, current=old_token)
        entry = self._session_tokens.pop(old_token, None)
        new_token = self.issue(player_name)
        if entry is not None and entry[0] == player_name:
            self._rotated_tokens[old_token] = (
                new_token,
                player_name,
                time.monotonic(),
            )
        elif entry is not None:
            self._retire(old_token, RECONNECT_EXPIRED)
        return new_token

    def revoke(self, token: str, reason: str = RECONNECT_REMOVED) -> None:
        """Revoke a single session *token* (no-op if unknown).

        Also kills a rotation alias by that name and every alias that stands
        in for it (#1222).
        """
        if self._session_tokens.pop(token, None) is not None:
            self._retire(token, reason)
        self._drop_alias(token, reason)
        self._drop_aliases_where(reason, current=token)

    def revoke_player(
        self, player_name: str, reason: str = RECONNECT_REMOVED
    ) -> None:
        """Revoke every token of *player_name*'s seat, aliases included."""
        stale = [t for t, (n, _ts) in self._session_tokens.items() if n == player_name]
        for t in stale:
            self._session_tokens.pop(t, None)
            self._retire(t, reason)
        self._drop_aliases_where(reason, name=player_name)

    def revoke_all(self, reason: str = RECONNECT_RESET) -> None:
        """Revoke every player token. Called on game reset to prevent
        cross-game token reuse."""
        for t in list(self._session_tokens):
            self._retire(t, reason)
        self._session_tokens.clear()
        for t in list(self._rotated_tokens):
            self._drop_alias(t, reason)

    def resolve(self, token: str) -> str | None:
        """Return the player name *token* may resume, or None."""
        entry = self._session_tokens.get(token)
        if not entry:
            return self._resolve_alias(token)
        name, issued_at = entry
        if time.monotonic() - issued_at > _PLAYER_TOKEN_TTL:
            self._session_tokens.pop(token, None)
            self._retire(token, RECONNECT_EXPIRED)
            return None
        return name

    def failure_reason(self, token: str) -> str:
        """Why *token* can no longer resume a seat: one of RECONNECT_REASONS.

        A token this process retired carries the reason it was retired with.
        A token it never saw was issued before the last restart — session
        tokens are not persisted — so the honest answer is ``restart``.
        """
        entry = self._retired_tokens.get(token)
        if entry is not None:
            return entry[0]
        return RECONNECT_RESTART

    def expire(self) -> None:
        """Drop session tokens past their TTL and aliases past their grace.

        ``resolve`` only evicts a token when it is looked up, so a token that
        is issued and never validated again would linger forever and the dict
        would grow unbounded over a long-lived host (#168). Sweeping
        opportunistically on every new-token creation bounds the dict to
        active plus recently-issued tokens, with no background task.
        """
        now = time.monotonic()
        expired = [
            t
            for t, (_n, issued_at) in self._session_tokens.items()
            if now - issued_at > _PLAYER_TOKEN_TTL
        ]
        for t in expired:
            self._session_tokens.pop(t, None)
            self._retire(t, RECONNECT_EXPIRED)
        # The retired map is bookkeeping for a friendlier sentence, so it is
        # bounded the same way: twice the token TTL, at most a few hundred.
        stale = [
            t
            for t, (_r, at) in self._retired_tokens.items()
            if now - at > 2 * _PLAYER_TOKEN_TTL
        ]
        for t in stale:
            self._retired_tokens.pop(t, None)
        lapsed = [
            t
            for t, (_c, _n, rotated_at) in self._rotated_tokens.items()
            if now - rotated_at > ROTATED_TOKEN_GRACE
        ]
        for t in lapsed:
            self._drop_alias(t, RECONNECT_EXPIRED)

    def live_tokens_for(self, player_name: str) -> list[str]:
        """The live (non-alias) tokens issued to *player_name*.

        Test seam (#1431): read-only view for tests; it does not check the TTL.
        """
        return [t for t, (n, _ts) in self._session_tokens.items() if n == player_name]

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _drop_alias(self, token: str, reason: str) -> None:
        """Forget the rotation alias *token* and remember why (#1222)."""
        if self._rotated_tokens.pop(token, None) is not None:
            self._retire(token, reason)

    def _drop_aliases_where(self, reason: str, *, current: str | None = None,
                            name: str | None = None) -> None:
        """Drop every alias pointing at *current* or owned by *name*."""
        doomed = [
            t
            for t, (cur, owner, _at) in self._rotated_tokens.items()
            if (current is not None and cur == current)
            or (name is not None and owner == name)
        ]
        for t in doomed:
            self._drop_alias(t, reason)

    def _resolve_alias(self, token: str) -> str | None:
        """Player name for a rotated-out *token* still inside its grace."""
        alias = self._rotated_tokens.get(token)
        if alias is None:
            return None
        current, name, rotated_at = alias
        live = self._session_tokens.get(current)
        if (
            time.monotonic() - rotated_at > ROTATED_TOKEN_GRACE
            or live is None
            or live[0] != name
        ):
            # Lapsed, or the token it stands in for was revoked. Either way
            # the phone gets the general "expired" wording, never "restart".
            self._drop_alias(token, RECONNECT_EXPIRED)
            return None
        return name

    def _retire(self, token: str, reason: str) -> None:
        """Remember that *token* died for *reason* (#1182)."""
        self._retired_tokens[token] = (reason, time.monotonic())
        while len(self._retired_tokens) > _RETIRED_TOKEN_CAP:
            self._retired_tokens.pop(next(iter(self._retired_tokens)))
