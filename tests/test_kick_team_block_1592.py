# ruff: noqa: E501
"""A guest with a pending kick is gone from the team block too (#1592).

Real kick-undo.js, player-lobby.js, player-team.js and render-shared.js under
node. The host page's team groups had the same gap: ``teamGroupedRosterHtml``
brought a filtered-out member back by name.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_JS = Path(__file__).resolve().parent.parent / "custom_components/quizify/www/js"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

_SCRIPT = """
require(%(stub)s);
QZ.els(['player-list', 'kick-undo-toast', 'kick-undo-text', 'kick-undo-count', 'kick-undo-btn',
        'team-section', 'team-ask', 'team-pick', 'team-mine', 'team-solo', 'team-solo-text',
        'team-list', 'team-empty', 'team-mine-members', 'team-together-btn']);
QZ.document.createTextNode = function (t) { return { text: t }; };
global.setTimeout = function (fn) { return 1; };
global.clearTimeout = function () {};
global.setInterval = function () { return 1; };
global.clearInterval = function () {};
window.addEventListener = function () {};
window.QuizifyI18n = { t: function (k, p) { return k + (p && p.count !== undefined ? ':' + p.count : ''); } };
window.matchMedia = function () { return { matches: true }; };
var state = { playerName: 'Host', ws: { readyState: 1 } };
var puBase = { state: state, escapeHtml: function (s) { return String(s); } };
window.QuizifyPlayerUtils = new Proxy(puBase, { get: function (t, k) {
    return k in t ? t[k] : function () {};
} });
QZ.load(%(shared)s);
QZ.load(%(undo)s);
QZ.load(%(lobby)s);
QZ.load(%(team)s);
var lobby = window.QuizifyPlayerLobby, team = window.QuizifyPlayerTeam, undo = window.QuizifyAdminKickUndo;
var sent = [];
lobby.init(function (type, payload) { sent.push([type, payload]); return true; });
team.setupLobby(function () {});

var HOST = { name: 'Host', is_admin: true, connected: true };
var LENA = { name: 'Lena', connected: true };
var BEN = { name: 'Ben', connected: true };
var SOFA = { team_id: 't1', name: 'Sofa', color: 'sage', members: ['Lena', 'Ben'] };
var out = {};
function html(id) { return QZ.el(id).innerHTML; }

%(body)s

console.log(JSON.stringify(out));
"""


def _run(body: str) -> dict:
    script = _SCRIPT % {
        "stub": json.dumps(str(_STUB)),
        "shared": json.dumps(str(_JS / "render-shared.js")),
        "undo": json.dumps(str(_JS / "admin" / "kick-undo.js")),
        "lobby": json.dumps(str(_JS / "player-lobby.js")),
        "team": json.dumps(str(_JS / "player-team.js")),
        "body": body,
    }
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_the_team_list_hides_the_guest_and_undo_brings_them_back() -> None:
    out = _run(
        """
        lobby.renderLobby({ players: [HOST, LENA, BEN] });
        team.handleTeamsUpdate({ teams: [SOFA] });
        QZ.el('team-together-btn').click();
        undo.kickWithUndo('Lena', null);
        out.hidden = html('team-list');
        team.handleTeamsUpdate({ teams: [SOFA] });
        out.stillHidden = html('team-list');
        QZ.el('kick-undo-btn').click();
        out.back = html('team-list');
        """
    )
    for key in ("hidden", "stillHidden"):
        assert "Lena" not in out[key] and "Ben" in out[key]
    assert "Lena" in out["back"]


def test_the_hosts_own_team_hides_the_guest() -> None:
    out = _run(
        """
        lobby.renderLobby({ players: [HOST, LENA] });
        team.handleTeamsUpdate({ teams: [{ team_id: 't1', name: 'Sofa', members: ['Host', 'Lena'] }] });
        undo.kickWithUndo('Lena', null);
        out.hidden = QZ.el('team-mine-members').textContent;
        QZ.el('kick-undo-btn').click();
        out.back = QZ.el('team-mine-members').textContent;
        """
    )
    assert out == {"hidden": "teams.waitingForTeammate", "back": "Lena"}


def test_a_guest_who_leaves_ends_the_kick_without_a_send() -> None:
    out = _run(
        """
        lobby.renderLobby({ players: [HOST, LENA, BEN] });
        team.handleTeamsUpdate({ teams: [SOFA] });
        QZ.el('team-together-btn').click();
        undo.kickWithUndo('Lena', null);
        lobby.handlePlayerLeft({ players: [HOST, BEN] });
        out.pending = undo.pendingKickName();
        out.sent = sent;
        """
    )
    assert out == {"pending": None, "sent": []}


def test_a_team_of_only_the_pending_guest_goes_with_them() -> None:
    out = _run(
        """
        var rs = window.QuizifyRenderShared;
        var teams = [{ team_id: 't1', members: ['Lena'] }, SOFA];
        out.without = rs.teamsWithout(teams, 'Lena');
        out.input = SOFA.members;
        """
    )
    assert out["without"] == [{"team_id": "t1", "name": "Sofa", "color": "sage", "members": ["Ben"]}]
    assert out["input"] == ["Lena", "Ben"]


def test_the_host_page_groups_are_filtered_too() -> None:
    setup = (_JS / "admin" / "setup.js").read_text("utf-8")
    assert "teamsWithout(teams, pendingKick)" in setup
    assert "teamGroupedRosterHtml(list, teams, {" in setup
