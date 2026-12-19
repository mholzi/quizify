"""Both single-socket sends share one timeout and error path (#1535)."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.quizify.server.connection import ConnectionManager

SENDS = [("send", "send_json", {"type": "ping"}), ("_safe_send_str", "send_str", "{}")]


@pytest.fixture
def conn(monkeypatch: pytest.MonkeyPatch) -> ConnectionManager:
    monkeypatch.setattr(ConnectionManager, "_SEND_TIMEOUT", 0.05)
    monkeypatch.setattr(ConnectionManager, "_role_of", lambda _self, _ws: "tv")
    return ConnectionManager.__new__(ConnectionManager)


async def _hang(_payload) -> None:
    await asyncio.sleep(60)


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "transport", "payload"), SENDS)
async def test_success_passes_the_payload_through(
    conn: ConnectionManager, method: str, transport: str, payload
) -> None:
    ws = MagicMock()
    send = AsyncMock()
    setattr(ws, transport, send)
    assert await getattr(conn, method)(ws, payload) is True
    send.assert_awaited_once_with(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "transport", "payload"), SENDS)
@pytest.mark.parametrize(
    ("failure", "log"),
    [
        (
            _hang,
            "Timed out sending to WebSocket (slow/dead client, role=tv)",
        ),
        (
            AsyncMock(side_effect=ConnectionResetError("gone")),
            "Failed to send to WebSocket (role=tv): gone",
        ),
        # Raised before there is anything to await: must be swallowed too.
        (
            MagicMock(side_effect=RuntimeError("closed")),
            "Failed to send to WebSocket (role=tv): closed",
        ),
    ],
    ids=["timeout", "async-error", "sync-error"],
)
async def test_failure_is_swallowed_and_names_the_role(
    conn: ConnectionManager,
    caplog: pytest.LogCaptureFixture,
    method: str,
    transport: str,
    payload,
    failure,
    log: str,
) -> None:
    ws = MagicMock()
    setattr(ws, transport, failure)
    with caplog.at_level(logging.WARNING):
        assert await getattr(conn, method)(ws, payload) is False
    assert [r.getMessage() for r in caplog.records] == [log]


@pytest.mark.asyncio
async def test_both_sends_use_the_shared_helper(
    conn: ConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    guarded = AsyncMock(return_value=True)
    monkeypatch.setattr(conn, "_guarded_send", guarded)
    await conn.send(MagicMock(), {})
    await conn._safe_send_str(MagicMock(), "{}")
    assert guarded.await_count == 2
