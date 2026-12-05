"""TokenRegistry invariants (#1345).

The session / rotated / retired token maps used to be kept consistent by
hand inside ``ConnectionManager``. They now live in ``TokenRegistry``; these
tests pin the invariants the registry promises, independent of the
websocket handlers:

* a revoked, retired or lapsed token never resolves again;
* revoking a token, a player or everything also kills every alias that
  stands in for it;
* ``rotate`` leaves one live token per seat plus, for ROTATED_TOKEN_GRACE
  seconds, the old token as a grace alias (#1222) — never a third one;
* an alias never resolves to anyone but its own player.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.server import token_registry as tr  # noqa: E402
from custom_components.quizify.server.token_registry import (  # noqa: E402
    RECONNECT_EXPIRED,
    RECONNECT_REMOVED,
    RECONNECT_RESET,
    RECONNECT_RESTART,
    ROTATED_TOKEN_GRACE,
    TokenRegistry,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    c = _Clock()
    monkeypatch.setattr(tr, "time", c)
    return c


@pytest.fixture
def reg(clock: _Clock) -> TokenRegistry:
    return TokenRegistry()


def test_issue_resolves_and_unknown_token_means_restart(reg: TokenRegistry) -> None:
    t = reg.issue("Anna")
    assert reg.resolve(t) == "Anna"
    assert reg.resolve("never-issued") is None
    assert reg.failure_reason("never-issued") == RECONNECT_RESTART


def test_revoked_token_never_resolves(reg: TokenRegistry) -> None:
    t = reg.issue("Anna")
    reg.revoke(t)
    assert reg.resolve(t) is None
    assert reg.failure_reason(t) == RECONNECT_REMOVED
    # Revoking again, or an unknown token, is a no-op and keeps the reason.
    reg.revoke(t, RECONNECT_RESET)
    reg.revoke("unknown")
    assert reg.resolve(t) is None


def test_ttl_expiry_retires_with_expired(reg: TokenRegistry, clock: _Clock) -> None:
    t = reg.issue("Anna")
    clock.now += tr._PLAYER_TOKEN_TTL - 1
    assert reg.resolve(t) == "Anna"
    clock.now += 2
    assert reg.resolve(t) is None
    assert reg.failure_reason(t) == RECONNECT_EXPIRED


def test_expire_sweeps_without_lookup(reg: TokenRegistry, clock: _Clock) -> None:
    stale = reg.issue("Anna")
    clock.now += tr._PLAYER_TOKEN_TTL + 1
    reg.expire()
    assert reg.live_tokens_for("Anna") == []
    assert reg.failure_reason(stale) == RECONNECT_EXPIRED


def test_rotate_keeps_one_live_token_and_one_grace_alias(
    reg: TokenRegistry,
) -> None:
    t0 = reg.issue("Anna")
    t1 = reg.rotate(t0, "Anna")
    assert reg.live_tokens_for("Anna") == [t1]
    # The grace alias (#1222): t0 still seats Anna, and only Anna.
    assert reg.resolve(t0) == "Anna"
    assert reg.resolve(t1) == "Anna"
    # Using the new token proves delivery: the alias dies.
    t2 = reg.rotate(t1, "Anna")
    assert reg.live_tokens_for("Anna") == [t2]
    assert reg.resolve(t0) is None
    assert reg.failure_reason(t0) == RECONNECT_EXPIRED
    # t1 is now the one grace alias of t2.
    assert reg.resolve(t1) == "Anna"


def test_rotate_on_alias_withdraws_undelivered_and_keeps_window(
    reg: TokenRegistry, clock: _Clock
) -> None:
    t0 = reg.issue("Anna")
    t1 = reg.rotate(t0, "Anna")
    clock.now += ROTATED_TOKEN_GRACE - 10
    t2 = reg.rotate(t0, "Anna")  # phone never got t1
    assert reg.live_tokens_for("Anna") == [t2]
    assert reg.resolve(t1) is None
    assert reg.failure_reason(t1) == RECONNECT_EXPIRED
    assert reg.resolve(t0) == "Anna"
    # The window counts from the FIRST rotation, not the second.
    clock.now += 11
    assert reg.resolve(t0) is None
    assert reg.failure_reason(t0) == RECONNECT_EXPIRED
    assert reg.resolve(t2) == "Anna"


def test_alias_lapses_after_grace(reg: TokenRegistry, clock: _Clock) -> None:
    t0 = reg.issue("Anna")
    reg.rotate(t0, "Anna")
    clock.now += ROTATED_TOKEN_GRACE + 1
    assert reg.resolve(t0) is None
    assert reg.failure_reason(t0) == RECONNECT_EXPIRED


def test_revoke_kills_aliases_standing_in_for_it(reg: TokenRegistry) -> None:
    t0 = reg.issue("Anna")
    t1 = reg.rotate(t0, "Anna")
    reg.revoke(t1)
    assert reg.resolve(t1) is None
    assert reg.resolve(t0) is None
    assert reg.failure_reason(t0) == RECONNECT_REMOVED


def test_revoke_player_kills_live_tokens_and_aliases_only_for_that_player(
    reg: TokenRegistry,
) -> None:
    a0 = reg.issue("Anna")
    a1 = reg.rotate(a0, "Anna")
    a_extra = reg.issue("Anna")
    b = reg.issue("Ben")
    reg.revoke_player("Anna", RECONNECT_EXPIRED)
    for t in (a0, a1, a_extra):
        assert reg.resolve(t) is None
        assert reg.failure_reason(t) == RECONNECT_EXPIRED
    assert reg.resolve(b) == "Ben"


def test_revoke_all_kills_everything_with_reset(reg: TokenRegistry) -> None:
    a0 = reg.issue("Anna")
    a1 = reg.rotate(a0, "Anna")
    b = reg.issue("Ben")
    reg.revoke_all()
    for t in (a0, a1, b):
        assert reg.resolve(t) is None
        assert reg.failure_reason(t) == RECONNECT_RESET
    assert reg._rotated_tokens == {}
    assert reg._session_tokens == {}


def test_alias_never_seats_another_player(reg: TokenRegistry) -> None:
    t0 = reg.issue("Anna")
    t1 = reg.rotate(t0, "Anna")
    # A state no public call produces: the alias target now names Ben.
    reg._session_tokens[t1] = ("Ben", tr.time.monotonic())
    assert reg.resolve(t0) is None


def test_rotate_with_another_name_does_not_keep_an_alias(
    reg: TokenRegistry,
) -> None:
    """Today's behaviour, kept: a caller that rotates Anna's token for Ben
    gets a fresh Ben token, and Anna's old token is retired, not aliased.
    ``handle_reconnect`` never does this (it rotates for the name the token
    resolved to), but it must not widen what the old token can do."""
    t0 = reg.issue("Anna")
    tb = reg.rotate(t0, "Ben")
    assert reg.resolve(t0) is None
    assert reg.failure_reason(t0) == RECONNECT_EXPIRED
    assert reg.resolve(tb) == "Ben"


def test_retired_map_is_capped(reg: TokenRegistry) -> None:
    for i in range(tr._RETIRED_TOKEN_CAP + 20):
        reg.revoke(reg.issue(f"p{i}"))
    assert len(reg._retired_tokens) == tr._RETIRED_TOKEN_CAP


@pytest.mark.parametrize("seed", range(25))
def test_dead_tokens_stay_dead_under_random_operations(
    reg: TokenRegistry, clock: _Clock, seed: int
) -> None:
    """Fuzz: once a token fails to resolve, it never resolves again; an
    alias only ever resolves to its own player; rotate never leaves a seat
    with more live tokens than it had."""
    rng = random.Random(seed)
    players = ["Anna", "Ben", "Cleo"]
    owner: dict[str, str] = {}
    dead: set[str] = set()

    for _ in range(300):
        op = rng.choice(
            ["issue", "rotate", "rotate", "revoke", "revoke_player",
             "revoke_all", "tick", "resolve"]
        )
        known = list(owner)
        if op == "issue":
            p = rng.choice(players)
            owner[reg.issue(p)] = p
        elif op == "rotate" and known:
            t = rng.choice(known)
            p = reg.resolve(t)
            if p is None:
                dead.add(t)
                continue
            before = len(reg.live_tokens_for(p))
            owner[reg.rotate(t, p)] = p
            assert len(reg.live_tokens_for(p)) <= max(before, 1)
        elif op == "revoke" and known:
            t = rng.choice(known)
            reg.revoke(t)
            dead.add(t)
        elif op == "revoke_player":
            p = rng.choice(players)
            reg.revoke_player(p)
            dead.update(t for t, o in owner.items() if o == p)
        elif op == "revoke_all":
            reg.revoke_all()
            dead.update(owner)
        elif op == "tick":
            clock.now += rng.choice([1, 30, ROTATED_TOKEN_GRACE, 3600])
        for t, p in owner.items():
            got = reg.resolve(t)
            if got is None:
                dead.add(t)
            else:
                assert t not in dead, "a dead token resolved again"
                assert got == p, "a token resolved to another player"
