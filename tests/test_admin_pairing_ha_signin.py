"""Admin pairing through the Home Assistant sign-in.

The admin session token is issued only through ``POST /api/quizify/admin/pair``
with the signed-in user's HA access token (an active, non-system HA
administrator). These tests pin:

* a token-less ``role=admin`` socket and a token-less ``is_admin: true`` join
  get the player role on a fresh install, and no token is minted;
* a valid HA admin token is answered with the admin token, which then grants
  the admin role on the socket; a second pairing returns the same token;
* an invalid, inactive, system-generated or non-admin HA user is refused;
* after ``quizify.reset_admin_session`` the old token is dead, open admin
  sockets are closed, a token-less socket is still a player, and the next
  pairing issues a different token;
* ``?token=`` no longer grants anything, on the socket or over HTTP.

The integration half runs on Home Assistant's real aiohttp app with real users
and real access tokens; the unit half pins the user rules in ``ha_auth``.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from aiohttp import WSMsgType

pytest.importorskip("homeassistant")
pytest.importorskip("tests.ha_harness").require()

from homeassistant.core import Context, HomeAssistant  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from tests.ctx_view import domain_view  # noqa: E402
from tests.ha_harness import MockConfigEntry  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.const import DOMAIN  # noqa: E402
from custom_components.quizify.server import WS_PATH  # noqa: E402
from custom_components.quizify.server.ha_auth import (  # noqa: E402
    bearer_token,
    ha_refusal_reason,
    ha_user_for_token,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

PAIR_PATH = "/api/quizify/admin/pair"
RECEIVE_TIMEOUT = 5


@pytest.fixture(autouse=True)
def _stub_frontend_panel():
    """Patch the frontend panel helpers (same harness as #313 / #606)."""
    with (
        patch("homeassistant.components.frontend.async_register_built_in_panel"),
        patch("homeassistant.components.frontend.async_remove_panel"),
    ):
        yield


@pytest.fixture
async def room(hass: HomeAssistant, aiohttp_client):
    """A set-up entry on a fresh install and a client on HA's own app."""
    assert await async_setup_component(hass, "http", {"http": {}})
    await hass.async_block_till_done()
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id) is True
    await hass.async_block_till_done()
    client = await aiohttp_client(hass.http.app)
    yield client
    await client.close()


def _conn(hass: HomeAssistant):  # noqa: ANN202
    return domain_view(hass)["ws_handler"].conn


async def _pair(client, ha_token: str | None):  # noqa: ANN001, ANN202
    headers = {"Authorization": f"Bearer {ha_token}"} if ha_token else {}
    return await client.post(PAIR_PATH, headers=headers)


async def _next_of_type(ws, *types: str) -> dict:  # noqa: ANN001
    while True:
        msg = await asyncio.wait_for(ws.receive(), RECEIVE_TIMEOUT)
        assert msg.type == WSMsgType.TEXT, f"socket ended waiting for {types}: {msg}"
        data = msg.json()
        if data.get("type") in types:
            return data


async def _admin_page(client, token: str | None = None, query: str = ""):  # noqa: ANN001, ANN202
    """Open a socket the way admin.js does and return its answer frame."""
    ws = await client.ws_connect(f"{WS_PATH}?role=admin{query}")
    if token:
        await ws.send_json({"type": "admin_auth", "token": token})
    await ws.send_json({"type": "admin_connect"})
    frame = await _next_of_type(ws, "game_state", "error")
    return ws, frame


async def _access_token_for(hass: HomeAssistant, user) -> str:  # noqa: ANN001
    refresh = await hass.auth.async_create_refresh_token(
        user, client_id="https://quizify.test/"
    )
    return hass.auth.async_create_access_token(refresh)


# ---------------------------------------------------------------------------
# (a) Fresh install: nothing token-less becomes admin
# ---------------------------------------------------------------------------


async def test_fresh_install_token_less_admin_socket_is_a_player(
    hass: HomeAssistant, room
) -> None:
    ws, frame = await _admin_page(room)
    assert frame["type"] == "error"
    assert frame["message"] == "Admin only"
    assert "admin_session_token" not in frame
    conn = _conn(hass)
    assert not conn.has_admin_connections()
    assert conn._admin_session_token is None
    await ws.close()


async def test_fresh_install_is_admin_join_is_a_player(
    hass: HomeAssistant, room
) -> None:
    phone = await room.ws_connect(WS_PATH)
    await phone.send_json({"type": "join", "name": "Mallory", "is_admin": True})
    await _next_of_type(phone, "joined")
    game = domain_view(hass)["game"]
    assert game.get_player("Mallory").is_admin is False
    assert game.get_admin() is None
    assert _conn(hass)._admin_session_token is None
    await phone.close()


# ---------------------------------------------------------------------------
# (b) A valid HA sign-in pairs the host
# ---------------------------------------------------------------------------


async def test_valid_ha_admin_token_pairs_and_grants_admin(
    hass: HomeAssistant, room, hass_access_token: str
) -> None:
    resp = await _pair(room, hass_access_token)
    assert resp.status == 200
    assert resp.headers.get("Cache-Control") == "no-store"
    token = (await resp.json())["admin_session_token"]
    assert _conn(hass).validate_admin_token(token)

    # The paired page is the host: admin_connect hands it the same token.
    ws, frame = await _admin_page(room, token)
    assert frame["type"] == "game_state"
    assert frame["admin_session_token"] == token
    assert _conn(hass).has_admin_connections()
    await ws.close()

    # A second device pairing does not sign the first one out.
    again = await _pair(room, hass_access_token)
    assert (await again.json())["admin_session_token"] == token


async def test_paired_token_crowns_the_hosts_player_join(
    hass: HomeAssistant, room, hass_access_token: str
) -> None:
    token = (await (await _pair(room, hass_access_token)).json())["admin_session_token"]
    phone = await room.ws_connect(WS_PATH)
    await phone.send_json(
        {"type": "join", "name": "Host", "is_admin": True, "admin_token": token}
    )
    await _next_of_type(phone, "joined")
    assert domain_view(hass)["game"].get_player("Host").is_admin is True
    await phone.close()


# ---------------------------------------------------------------------------
# (c) Invalid / inactive / non-admin sign-ins are refused
# ---------------------------------------------------------------------------


async def test_missing_or_invalid_ha_token_is_refused(
    hass: HomeAssistant, room
) -> None:
    for ha_token in (None, "not-a-jwt", "eyJhbGciOiJIUzI1NiJ9.e30.x"):
        resp = await _pair(room, ha_token)
        assert resp.status == 401
        assert "admin_session_token" not in await resp.json()
    # A non-Bearer scheme is not read either.
    resp = await room.post(PAIR_PATH, headers={"Authorization": "Basic Zm9vOmJhcg=="})
    assert resp.status == 401
    assert _conn(hass)._admin_session_token is None


async def test_inactive_user_is_refused(
    hass: HomeAssistant, room, hass_owner_user
) -> None:
    # The owner exists already, so this admin can be deactivated.
    user = await hass.auth.async_create_user("Former", group_ids=["system-admin"])
    assert not user.is_owner
    ha_token = await _access_token_for(hass, user)
    await hass.auth.async_deactivate_user(user)
    resp = await _pair(room, ha_token)
    assert resp.status == 401
    assert _conn(hass)._admin_session_token is None


async def test_non_admin_user_is_refused(
    hass: HomeAssistant, room, hass_read_only_access_token: str
) -> None:
    resp = await _pair(room, hass_read_only_access_token)
    assert resp.status == 401
    assert _conn(hass)._admin_session_token is None


async def test_a_refusal_says_why_so_the_page_can_tell_the_host(
    hass: HomeAssistant, room, hass_read_only_access_token: str
) -> None:
    """#1443: not an administrator, expired/unknown and missing differ."""
    resp = await _pair(room, hass_read_only_access_token)
    assert resp.status == 401
    assert (await resp.json())["reason"] == "not_admin"
    for ha_token, reason in ((None, "no_token"), ("not-a-jwt", "invalid_token")):
        resp = await _pair(room, ha_token)
        assert resp.status == 401
        assert (await resp.json())["reason"] == reason


def test_ha_refusal_reason_names_each_refusal() -> None:
    def hass_for(**user: object) -> SimpleNamespace:
        refresh = SimpleNamespace(user=SimpleNamespace(**user))
        return SimpleNamespace(
            auth=SimpleNamespace(async_validate_access_token=lambda _t: refresh)
        )

    ok = {"is_active": True, "system_generated": False, "is_admin": True}
    assert ha_refusal_reason(hass_for(**ok), "t") is None
    assert ha_refusal_reason(hass_for(**{**ok, "is_admin": False}), "t") == "not_admin"
    assert ha_refusal_reason(hass_for(**{**ok, "is_active": False}), "t") == "inactive"
    assert ha_refusal_reason(hass_for(**ok), None) == "no_token"
    assert ha_refusal_reason(None, "t") == "no_token"
    gone = SimpleNamespace(auth=SimpleNamespace(async_validate_access_token=lambda _t: None))
    assert ha_refusal_reason(gone, "t") == "invalid_token"


async def test_cross_origin_pairing_is_refused(
    hass: HomeAssistant, room, hass_access_token: str
) -> None:
    resp = await room.post(
        PAIR_PATH,
        headers={
            "Authorization": f"Bearer {hass_access_token}",
            "Origin": "https://evil.example",
        },
    )
    assert resp.status == 403
    assert _conn(hass)._admin_session_token is None


async def test_unreadable_token_store_answers_503(
    hass: HomeAssistant, room, hass_access_token: str
) -> None:
    conn = _conn(hass)
    conn._admin_token_loaded = False

    async def _broken_load():  # noqa: ANN202
        raise OSError("permission denied")

    conn._store.load = _broken_load
    resp = await _pair(room, hass_access_token)
    assert resp.status == 503
    assert conn._admin_session_token is None


# ---------------------------------------------------------------------------
# (d) reset_admin_session rotates and keeps the rules
# ---------------------------------------------------------------------------


async def test_reset_rotates_the_token_and_closes_admin_sockets(
    hass: HomeAssistant, room, hass_access_token: str, hass_admin_user
) -> None:
    old = (await (await _pair(room, hass_access_token)).json())["admin_session_token"]
    host, frame = await _admin_page(room, old)
    assert frame["type"] == "game_state"

    await hass.services.async_call(
        DOMAIN,
        "reset_admin_session",
        {},
        blocking=True,
        context=Context(user_id=hass_admin_user.id),
    )

    # The open admin socket is closed, so it cannot keep the old grant.
    msg = await asyncio.wait_for(host.receive(), RECEIVE_TIMEOUT)
    while msg.type == WSMsgType.TEXT:
        msg = await asyncio.wait_for(host.receive(), RECEIVE_TIMEOUT)
    assert msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED)

    conn = _conn(hass)
    assert conn.validate_admin_token(old) is False

    # Token-less and old-token sockets are players, and nothing was minted.
    for token in (None, old):
        ws, frame = await _admin_page(room, token)
        assert frame["type"] == "error"
        await ws.close()
    assert conn._admin_session_token is None

    phone = await room.ws_connect(WS_PATH)
    await phone.send_json({"type": "join", "name": "Mallory", "is_admin": True})
    await _next_of_type(phone, "joined")
    assert domain_view(hass)["game"].get_player("Mallory").is_admin is False
    await phone.close()

    # The next HA pairing issues a new token, which works.
    new = (await (await _pair(room, hass_access_token)).json())["admin_session_token"]
    assert new != old
    ws, frame = await _admin_page(room, new)
    assert frame["type"] == "game_state"
    await ws.close()


async def test_reset_demotes_a_player_crowned_with_the_old_token(
    hass: HomeAssistant, room, hass_access_token: str, hass_admin_user
) -> None:
    """#1416: the reset takes the crown off a player slot as well.

    A phone that joined as admin-as-player with the old token held
    ``is_admin`` on its slot, and the host role is read off that slot, so it
    kept start/next/kick/... after the token was revoked.
    """
    old = (await (await _pair(room, hass_access_token)).json())["admin_session_token"]
    phone = await room.ws_connect(WS_PATH)
    await phone.send_json(
        {"type": "join", "name": "Hostphone", "is_admin": True, "admin_token": old}
    )
    await _next_of_type(phone, "joined")
    game = domain_view(hass)["game"]
    assert game.get_player("Hostphone").is_admin is True

    await hass.services.async_call(
        DOMAIN,
        "reset_admin_session",
        {},
        blocking=True,
        context=Context(user_id=hass_admin_user.id),
    )

    assert game.get_player("Hostphone").is_admin is False
    assert game.get_admin() is None
    # The phone hears about it, so its host controls go away at once.
    frame = await _next_of_type(phone, "game_state")
    assert frame["type"] == "game_state"
    await phone.close()


async def test_reset_crowned_player_no_longer_passes_host_checks(
    hass: HomeAssistant, room, hass_access_token: str, hass_admin_user
) -> None:
    """#1630: after the reset the old crown opens no host command.

    The phone crowned with the old token kicks a guest before the reset; after
    it the same command on the same socket is refused, the guest stays, and the
    room is told that nobody hosts it any more.
    """
    old = (await (await _pair(room, hass_access_token)).json())["admin_session_token"]
    phone = await room.ws_connect(WS_PATH)
    await phone.send_json(
        {"type": "join", "name": "Hostphone", "is_admin": True, "admin_token": old}
    )
    await _next_of_type(phone, "joined")
    game = domain_view(hass)["game"]
    handler = domain_view(hass)["ws_handler"]

    async def _guest(name: str):  # noqa: ANN202
        ws = await room.ws_connect(WS_PATH)
        await ws.send_json({"type": "join", "name": name})
        await _next_of_type(ws, "joined")
        return ws

    # Before: the crown passes the host check and the kick lands.
    first = await _guest("Gina")
    await phone.send_json({"type": "kick_player", "player_name": "Gina"})
    for _ in range(50):
        if game.get_player("Gina") is None:
            break
        await asyncio.sleep(0.02)
    assert game.get_player("Gina") is None
    await first.close()

    guest = await _guest("Gus")
    assert handler.host_connected(game) is True

    await hass.services.async_call(
        DOMAIN,
        "reset_admin_session",
        {},
        blocking=True,
        context=Context(user_id=hass_admin_user.id),
    )

    # The guest hears the room has no host now.
    presence = await _next_of_type(guest, "host_presence")
    assert presence["host_connected"] is False

    # After: the same socket, the same command, refused.
    await phone.send_json({"type": "kick_player", "player_name": "Gus"})
    err = await _next_of_type(phone, "error")
    assert err["type"] == "error"
    assert game.get_player("Gus") is not None
    assert game.get_player("Hostphone").is_admin is False

    # Re-joining with the old token does not crown the slot again.
    await phone.send_json(
        {"type": "join", "name": "Hostphone", "is_admin": True, "admin_token": old}
    )
    await asyncio.sleep(0.1)
    assert game.get_admin() is None
    await guest.close()
    await phone.close()


# ---------------------------------------------------------------------------
# (e) ?token= is no longer read
# ---------------------------------------------------------------------------


async def test_query_token_is_ignored_on_socket_and_http(
    hass: HomeAssistant, room, hass_access_token: str
) -> None:
    token = (await (await _pair(room, hass_access_token)).json())["admin_session_token"]

    ws, frame = await _admin_page(room, None, query=f"&token={token}")
    assert frame["type"] == "error"
    await ws.close()

    resp = await room.get(f"/api/quizify/tts-entities?token={token}")
    assert resp.status == 401
    resp = await room.get(
        "/api/quizify/tts-entities", headers={"X-Quizify-Token": token}
    )
    assert resp.status == 200


# ---------------------------------------------------------------------------
# ha_auth unit rules
# ---------------------------------------------------------------------------


def _fake_hass(user) -> SimpleNamespace:  # noqa: ANN001
    def _validate(token: str):  # noqa: ANN202
        if token == "boom":
            raise ValueError("bad token")
        return SimpleNamespace(user=user) if token == "good" else None

    return SimpleNamespace(auth=SimpleNamespace(async_validate_access_token=_validate))


def _user(**kw) -> SimpleNamespace:  # noqa: ANN003
    base = {"is_active": True, "system_generated": False, "is_admin": True, "name": "u"}
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.parametrize(
    ("user", "token", "ok"),
    [
        (_user(), "good", True),
        (_user(), "bad", False),
        (_user(), "boom", False),
        (_user(), "", False),
        (_user(), None, False),
        (_user(), 123, False),
        (_user(is_active=False), "good", False),
        (_user(system_generated=True), "good", False),
        (_user(is_admin=False), "good", False),
        (None, "good", False),
    ],
)
def test_ha_user_for_token_rules(user, token, ok) -> None:  # noqa: ANN001
    assert (ha_user_for_token(_fake_hass(user), token) is not None) is ok


def test_no_hass_never_validates() -> None:
    assert ha_user_for_token(None, "good") is None


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Bearer abc", "abc"),
        ("bearer abc ", "abc"),
        ("Bearer ", None),
        ("Basic abc", None),
        ("", None),
    ],
)
def test_bearer_token(header: str, expected: str | None) -> None:
    request = SimpleNamespace(headers={"Authorization": header} if header else {})
    assert bearer_token(request) == expected  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# utils.js: the browser half of the pairing
# ---------------------------------------------------------------------------

_UTILS_JS = _REPO_ROOT / "custom_components" / "quizify" / "www" / "js" / "utils.js"

_PAIR_SCRIPT = r"""
var store = {};
var localStorage = {
    getItem: function (k) { return k in store ? store[k] : null; },
    setItem: function (k, v) { store[k] = String(v); },
};
var sessionStorage = { getItem: function () { return null; } };
var CALLS = [];
var parentAuth = %(parent_auth)s;
var parentWin = parentAuth
    ? { hassConnection: Promise.resolve({ auth: parentAuth }) }
    : null;
var window = { addEventListener: function () {} };
window.parent = parentWin || window;
global.window = window;
global.localStorage = localStorage;
global.sessionStorage = sessionStorage;
global.fetch = function (url, init) {
    CALLS.push({ url: url, init: init });
    return Promise.resolve({ ok: true, json: function () {
        return Promise.resolve({ admin_session_token: 'quizify-admin-token' });
    } });
};
%(stored)s
require(%(utils)s);
window.QuizifyUtils.pairAdmin().then(function (tok) {
    console.log(JSON.stringify({ tok: tok, calls: CALLS,
        stored: localStorage.getItem('quizify_admin_session_token') }));
});
"""


def _run_pair(parent_auth: str = "null", stored: str = "") -> dict:
    import json  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    if shutil.which("node") is None:
        pytest.skip("node not installed")
    script = _PAIR_SCRIPT % {
        "parent_auth": parent_auth,
        "stored": stored,
        "utils": json.dumps(str(_UTILS_JS)),
    }
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_launcher_pairing_sends_the_ha_token_as_a_bearer_header() -> None:
    result = _run_pair(parent_auth="{ accessToken: 'ha-access', expired: false }")
    assert result["tok"] == "quizify-admin-token"
    assert result["stored"] == "quizify-admin-token"
    (call,) = result["calls"]
    assert call["url"] == "/api/quizify/admin/pair"
    assert call["init"]["method"] == "POST"
    assert call["init"]["headers"] == {"Authorization": "Bearer ha-access"}
    assert "ha-access" not in call["url"]


def test_a_page_in_its_own_tab_uses_a_valid_stored_ha_sign_in() -> None:
    stored = (
        "localStorage.setItem('hassTokens', JSON.stringify({access_token: "
        "'stored-access', expires: Date.now() + 600000}));"
    )
    result = _run_pair(stored=stored)
    (call,) = result["calls"]
    assert call["init"]["headers"] == {"Authorization": "Bearer stored-access"}


def test_no_ha_sign_in_means_no_pairing_request() -> None:
    expired = (
        "localStorage.setItem('hassTokens', JSON.stringify({access_token: "
        "'old', expires: Date.now() - 1000}));"
    )
    for stored in ("", expired):
        result = _run_pair(stored=stored)
        assert result["tok"] is None
        assert result["calls"] == []
        assert result["stored"] is None
