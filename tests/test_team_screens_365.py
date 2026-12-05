"""The team screens, executed rather than read (#365, part 2).

The lobby flow was designed from both sides — she opens the team while he
still sees nothing, and his joining has to land on her screen. What the server
sends is pinned in ``test_team_wire_365.py``; what the phone *does* with it is
pinned here, by running the shipped module under node against a DOM stub.

Three things are worth this much machinery:

* route C only works if answering "alone" actually ends the question. A block
  that keeps asking is worse than no question at all;
* the last member leaving dissolves the team, and that arrives as a roster
  broadcast rather than as an answer to anything the player did. The screen has
  to notice and say so;
* a tap in team mode must not lock the phone. That is the whole re-decision
  feature, and it lives in one early return in ``handleAnswerClick``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
JS_DIR = REPO / "custom_components" / "quizify" / "www" / "js"
TEAM_JS = JS_DIR / "player-team.js"
GAME_JS = JS_DIR / "player-game.js"
# #787: player-game.js builds its progressive-reveal helper out of the
# shared module the page loads first, so the harness has to load it too —
# the browser does.
RENDER_SHARED_JS = JS_DIR / "render-shared.js"
BUNDLE_JS = JS_DIR / "player.bundle.js"
LIGHTNING_JS = JS_DIR / "player-lightning.js"

_HARNESS = r"""
const fs = require('fs');

function makeEl(id) {
  const e = {
    id, textContent: '', innerHTML: '', value: '', disabled: false,
    dataset: {}, style: {}, children: [], _attrs: {},
    _classes: new Set(),
    _handlers: {},
    classList: {
      add(c) { e._classes.add(c); },
      remove(c) { e._classes.delete(c); },
      contains(c) { return e._classes.has(c); },
      toggle(c, on) { if (on === undefined) { e._classes.has(c) ? e._classes.delete(c) : e._classes.add(c); } else if (on) { e._classes.add(c); } else { e._classes.delete(c); } },
    },
    addEventListener(kind, fn) { (e._handlers[kind] = e._handlers[kind] || []).push(fn); },
    click() { (e._handlers.click || []).forEach((fn) => fn({ target: e, preventDefault() {} })); },
    appendChild(child) { e.children.push(child); },
    remove() {},
    setAttribute(k, v) { e._attrs[k] = v; },
    getAttribute(k) { return e._attrs[k] === undefined ? null : e._attrs[k]; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {},
    closest() { return null; },
  };
  return e;
}

// Elements the shipped markup ships with a `hidden` class. Seeding them is
// not cosmetic: `frozen-overlay` without it reads as a live freeze lockout,
// and every answer tap would be swallowed before it reached the server.
const HIDDEN_AT_REST = [
  'team-pick', 'team-mine', 'team-note', 'team-name-row', 'team-name-hint',
  'team-empty', 'team-chip', 'team-solo', 'team-keep-alone', 'frozen-overlay', 'submitted-confirmation',
  'estimate-submitted-confirmation',
];

const nodes = {};
function get(id) {
  if (!nodes[id]) {
    nodes[id] = makeEl(id);
    if (HIDDEN_AT_REST.indexOf(id) !== -1) nodes[id]._classes.add('hidden');
  }
  return nodes[id];
}

// The answer buttons are the only collection the modules query by selector.
const answerButtons = [0, 1, 2].map((i) => {
  const b = makeEl('answer-' + i);
  b.dataset.index = String(i);
  return b;
});

get('answer-buttons').querySelectorAll = (sel) =>
  (sel.indexOf('.answer-btn') !== -1 ? answerButtons : []);

global.document = {
  getElementById: get,
  createElement: (tag) => makeEl('created-' + tag),
  querySelector: () => null,
  querySelectorAll: (sel) => (sel.indexOf('.answer-btn') !== -1 ? answerButtons : []),
  addEventListener() {},
  body: get('body'),
};
global.window = {
  addEventListener() {},
  QuizifyPlayerUtils: {
    state: { playerName: 'Anna', isAdmin: false },
    escapeHtml: (s) => String(s == null ? '' : s),
    showToast() {},
    showView() {},
    setupCollapsibles() {},
    formatPoints: (n) => String(n),
    // The shared entrant helpers from player-utils.js (#1015), same shape.
    myEntrant() {
      const t = global.window.QuizifyPlayerTeam;
      const m = t && t.myTeam && t.myTeam();
      const S0 = global.window.QuizifyPlayerUtils.state;
      return (m && (m.team_id || m.name)) || S0.playerName;
    },
    entrantKey: (e) => (e && (e.entrant_id || e.name)) || '',
  },
  QuizifyI18n: { t: (k, p) => (p && p.name ? k + ':' + p.name : k) },
};
global.WebSocket = { OPEN: 1 };
global.requestAnimationFrame = (f) => f && 0;
global.setTimeout = (f, ms) => { global.__timers.push({ fn: f, ms: ms }); return global.__timers.length; };
global.clearTimeout = () => {};
global.__timers = [];

eval(fs.readFileSync(process.argv[5], 'utf8'));   // render-shared.js
eval(fs.readFileSync(process.argv[2], 'utf8'));   // player-team.js
eval(fs.readFileSync(process.argv[3], 'utf8'));   // player-game.js

const team = global.window.QuizifyPlayerTeam;
const game = global.window.QuizifyPlayerGame;
const scenario = process.argv[4];
const sent = [];
team.setupLobby((type, data) => sent.push({ type, data }));

const out = { sent, threw: null };
try {
  if (scenario === 'alone') {
    get('team-alone-btn').click();
    out.sectionHidden = get('team-section').classList.contains('hidden');
    out.pickHidden = get('team-pick').classList.contains('hidden');
  }

  if (scenario === 'alone-line') {
    const snap = (k) => {
      out[k] = {
        sectionHidden: get('team-section').classList.contains('hidden'),
        solo: get('team-solo').classList.contains('hidden') ? null : get('team-solo-text').textContent,
        askHidden: get('team-ask').classList.contains('hidden'),
        pickHidden: get('team-pick').classList.contains('hidden'),
        keepHidden: get('team-keep-alone').classList.contains('hidden'),
        isSolo: get('team-section').classList.contains('is-solo'),
      };
    };
    get('team-alone-btn').click();
    snap('afterAlone');
    // Ben opens a team: the line counts it live.
    team.handleTeamsUpdate({ teams: [{ team_id: 't1', name: 'Sofa', color: 'coral', members: ['Ben'] }] });
    snap('oneOpen');
    team.handleTeamsUpdate({ teams: [
      { team_id: 't1', name: 'Sofa', color: 'coral', members: ['Ben'] },
      { team_id: 't2', name: 'Balkon', color: 'sky', members: ['Lea'] },
    ] });
    snap('twoOpen');
    get('team-solo').click();
    snap('reopened');
    out.listHtml = get('team-list').innerHTML;
    get('team-keep-alone').click();
    snap('kept');
    // Reopen and actually join: the line and the link are gone for good.
    get('team-solo').click();
    team.handleTeamJoined({ team: { team_id: 't1', name: 'Sofa', color: 'coral', members: ['Ben', 'Anna'] } });
    snap('joined');
    // Leaving puts her in the picker, with no "keep alone" link: she never
    // chose alone this time round.
    team.handleTeamLeft();
    snap('left');
  }

  if (scenario === 'alone-zero') {
    get('team-alone-btn').click();
    get('team-solo').click();
    out.pickHidden = get('team-pick').classList.contains('hidden');
    out.soloHidden = get('team-solo').classList.contains('hidden');
    out.emptyHidden = get('team-empty').classList.contains('hidden');
    out.openBtnHidden = get('team-open-btn').classList.contains('hidden');
    get('team-open-btn').click();
    get('team-name-confirm').click();
  }

  if (scenario === 'never-alone') {
    team.handleTeamsUpdate({ teams: [{ team_id: 't1', name: 'Sofa', color: 'coral', members: ['Ben'] }] });
    out.askHidden = get('team-ask').classList.contains('hidden');
    out.soloHidden = get('team-solo').classList.contains('hidden');
    get('team-together-btn').click();
    out.keepHidden = get('team-keep-alone').classList.contains('hidden');
    out.pickHidden = get('team-pick').classList.contains('hidden');
  }

  if (scenario === 'together') {
    get('team-together-btn').click();
    out.askHidden = get('team-ask').classList.contains('hidden');
    out.pickHidden = get('team-pick').classList.contains('hidden');
    out.emptyHidden = get('team-empty').classList.contains('hidden');
    // He sees her team the moment the broadcast lands.
    team.handleTeamsUpdate({ teams: [{ team_id: 't1', name: 'Sofa', color: 'coral', members: ['Berta'] }] });
    out.listHtml = get('team-list').innerHTML;
    out.emptyHiddenAfter = get('team-empty').classList.contains('hidden');
  }

  if (scenario === 'open-team') {
    get('team-together-btn').click();
    get('team-open-btn').click();
    out.nameRowHidden = get('team-name-row').classList.contains('hidden');
    get('team-name-input').value = '   ';
    get('team-name-confirm').click();
  }

  if (scenario === 'joined') {
    team.handleTeamJoined({ team: { team_id: 't1', name: 'Sofa', color: 'sage', members: ['Anna'] } });
    out.mineHidden = get('team-mine').classList.contains('hidden');
    out.mineName = get('team-mine-name').textContent;
    out.mineMembers = get('team-mine-members').textContent;
    out.chipHidden = get('team-chip').classList.contains('hidden');
    out.isTeamMode = team.isTeamMode();
    // Then Jan joins — her screen has to show him.
    team.handleTeamsUpdate({ teams: [{ team_id: 't1', name: 'Sofa', color: 'sage', members: ['Anna', 'Jan'] }] });
    out.membersAfter = get('team-mine-members').textContent;
  }

  if (scenario === 'dissolved') {
    team.handleTeamJoined({ team: { team_id: 't1', name: 'Sofa', color: 'sage', members: ['Anna'] } });
    team.handleTeamsUpdate({ teams: [] });
    out.isTeamMode = team.isTeamMode();
    out.noteHidden = get('team-note').classList.contains('hidden');
    out.note = get('team-note').textContent;
    out.pickHidden = get('team-pick').classList.contains('hidden');
    out.chipHidden = get('team-chip').classList.contains('hidden');
  }

  if (scenario === 'answer-dots') {
    team.handleTeamJoined({ team: { team_id: 't1', name: 'Sofa', color: 'sage', members: ['Anna', 'Jan'] } });
    team.handleTeamAnswer({ team_id: 't1', answer_index: 1, set_by: 'Jan', lock_seconds: 2, members: ['Anna', 'Jan'] });
    out.marked = answerButtons.map((b) => b.classList.contains('has-team-answer'));
    out.dotHtml = answerButtons[1].children.map((c) => c.innerHTML).join('');
    out.locked = answerButtons.map((b) => b.disabled);
    out.chipSet = get('team-chip-set').textContent;
    // The lock expires and hands the buttons back.
    global.__timers.forEach((t) => t.fn());
    out.unlocked = answerButtons.map((b) => b.disabled);
    // A new round clears the dots.
    team.resetRound();
    out.markedAfterReset = answerButtons.map((b) => b.classList.contains('has-team-answer'));
  }

  if (scenario === 'tap-solo' || scenario === 'tap-team') {
    if (scenario === 'tap-team') {
      team.handleTeamJoined({ team: { team_id: 't1', name: 'Sofa', color: 'sage', members: ['Anna', 'Jan'] } });
    }
    game.resetSubmissionState();
    game.handleAnswerClick(2, (type, data) => sent.push({ type, data }));
    out.disabledAfterTap = answerButtons.map((b) => b.disabled);
    out.confirmationHidden = get('submitted-confirmation').classList.contains('hidden');
    // A second tap: in team mode it must still go through (re-decide), solo
    // it must not.
    game.handleAnswerClick(0, (type, data) => sent.push({ type, data }));
  }
} catch (e) {
  out.threw = String((e && e.stack) || e);
}
process.stdout.write(JSON.stringify(out));
"""


_RECAP_HARNESS = r"""
const fs = require('fs');

function makeEl(id) {
  const e = {
    id, textContent: '', innerHTML: '', value: '', disabled: false,
    dataset: {}, style: {}, children: [], _attrs: {}, _classes: new Set(),
    _handlers: {},
    classList: {
      add(c) { e._classes.add(c); }, remove(c) { e._classes.delete(c); },
      contains(c) { return e._classes.has(c); },
      toggle(c, on) { on ? e._classes.add(c) : e._classes.delete(c); },
    },
    addEventListener() {}, appendChild() {}, remove() {},
    setAttribute(k, v) { e._attrs[k] = v; },
    getAttribute(k) { return e._attrs[k] === undefined ? null : e._attrs[k]; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    focus() {}, closest() { return null; },
  };
  return e;
}
const nodes = {};
function get(id) { if (!nodes[id]) nodes[id] = makeEl(id); return nodes[id]; }

let medalRows = null;
global.document = {
  getElementById: get,
  createElement: (t) => makeEl('created-' + t),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {},
  body: get('body'),
};
global.window = {
  addEventListener() {},
  QuizifyPlayerUtils: {
    state: { playerName: 'Anna', isAdmin: false },
    escapeHtml: (s) => String(s == null ? '' : s),
    showView() {},
    renderMedalStandings(el, rows) { medalRows = rows; },
    setupCollapsibles() {},
    // The shared entrant helpers from player-utils.js (#1015), same shape.
    myEntrant() {
      const t = global.window.QuizifyPlayerTeam;
      const m = t && t.myTeam && t.myTeam();
      const S0 = global.window.QuizifyPlayerUtils.state;
      return (m && (m.team_id || m.name)) || S0.playerName;
    },
    entrantKey: (e) => (e && (e.entrant_id || e.name)) || '',
  },
  QuizifyI18n: { t: (k) => k },
};
global.setTimeout = (f) => f && 0;
global.clearTimeout = () => {};

eval(fs.readFileSync(process.argv[2], 'utf8'));   // player-lightning.js
eval(fs.readFileSync(process.argv[3], 'utf8'));   // player-team.js

const team = global.window.QuizifyPlayerTeam;
const lightning = global.window.QuizifyPlayerLightning;
team.handleTeamJoined({ team: { team_id: 't1', name: 'Sofa', color: 'sage', members: ['Anna', 'Jan'] } });

const out = { threw: null };
try {
  lightning.handleLightningRecap({ recap: {
    leaderboard: [
      { rank: 1, entrant_id: 't1', name: 'Sofa', score: 10 },
      { rank: 2, entrant_id: 'Mira', name: 'Mira', score: 0 },
    ],
    names: { t1: 'Sofa', Mira: 'Mira' },
    questions: [{
      question_id: 'q1', question_text: 'Why does a ball bounce?',
      correct_answer: 'Compressed air', results: { t1: 'correct', Mira: 'wrong' }, chosen: {},
    }],
  }});
  const html = get('lightning-recap-grid').innerHTML;
  out.badge = /lr-recap-badge">(.)</.exec(html)[1];
  out.isYouRow = (medalRows || []).filter((r) => r.isYou).map((r) => r.name)[0] || null;
} catch (e) {
  out.threw = String((e && e.stack) || e);
}
process.stdout.write(JSON.stringify(out));
"""


def _require_node() -> None:
    if shutil.which("node") is not None:
        return
    msg = "node not available — the team-screen checks cannot run"
    if os.environ.get("QUIZIFY_REQUIRE_NODE") == "1":
        pytest.fail(msg)
    pytest.skip(msg)


def _run(tmp_path: Path, scenario: str) -> dict:
    _require_node()
    harness = tmp_path / "team-harness.js"
    harness.write_text(_HARNESS, encoding="utf-8")
    result = subprocess.run(
        ["node", str(harness), str(TEAM_JS), str(GAME_JS), scenario, str(RENDER_SHARED_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"node harness failed:\n{result.stderr}"
    out = json.loads(result.stdout)
    assert out["threw"] is None, out["threw"]
    return out


# ----------------------------------------------------------------------
# The lobby, route C
# ----------------------------------------------------------------------


def test_answering_alone_ends_the_question(tmp_path: Path) -> None:
    """A block that keeps asking is worse than never asking."""
    out = _run(tmp_path, "alone")

    assert out["sectionHidden"] is False, "#1331: the block collapses, it does not vanish"
    assert out["pickHidden"] is True, "and it must not have opened the list"
    assert out["sent"] == [], "saying 'alone' is not a server action"


def test_alone_collapses_to_a_line_that_reopens_the_picker_1331(tmp_path: Path) -> None:
    out = _run(tmp_path, "alone-line")

    after = out["afterAlone"]
    assert after["solo"] == "teams.playingAlone", "no open team: just the quiet line"
    assert after["askHidden"] is True and after["pickHidden"] is True
    assert after["isSolo"] is True

    # The count follows teams_update live (en plural lives in the i18n bundle;
    # the harness shows the key and params are asserted below).
    assert out["oneOpen"]["solo"].startswith("teams.playingAlone \u00b7 "), out["oneOpen"]
    assert out["twoOpen"]["solo"].startswith("teams.playingAlone \u00b7 "), out["twoOpen"]

    reopened = out["reopened"]
    assert reopened["solo"] is None, "the line steps aside for the picker"
    assert reopened["pickHidden"] is False
    assert reopened["keepHidden"] is False, "the picker offers the way back"
    assert "Sofa" in out["listHtml"] and "Balkon" in out["listHtml"]

    kept = out["kept"]
    assert kept["pickHidden"] is True and kept["solo"] is not None, "keep alone -> line again"

    joined = out["joined"]
    assert joined["solo"] is None and joined["keepHidden"] is True
    assert joined["isSolo"] is False and joined["sectionHidden"] is False

    left = out["left"]
    assert left["pickHidden"] is False and left["keepHidden"] is True
    assert left["solo"] is None


def test_alone_line_reopens_picker_with_zero_teams_1331(tmp_path: Path) -> None:
    """No dead end: with no team open the line still opens the picker, and
    the guest can create a team from there."""
    out = _run(tmp_path, "alone-zero")

    assert out["pickHidden"] is False and out["soloHidden"] is True
    assert out["emptyHidden"] is False, "empty picker says so"
    assert out["openBtnHidden"] is False, "creation stays reachable"
    assert [m["type"] for m in out["sent"]] == ["create_team"]


def test_without_alone_the_flow_is_unchanged_1331(tmp_path: Path) -> None:
    out = _run(tmp_path, "never-alone")

    assert out["askHidden"] is False, "the question still shows until answered"
    assert out["soloHidden"] is True
    assert out["pickHidden"] is False
    assert out["keepHidden"] is True, "no way back to a choice never made"


def test_alone_line_markup_i18n_and_css_1331() -> None:
    html = (REPO / "custom_components/quizify/www/player.html").read_text(encoding="utf-8")
    section = html[html.index('id="team-section"') : html.index("</section>", html.index('id="team-section"'))]
    assert 'id="team-solo"' in section and 'id="team-keep-alone"' in section
    css = (REPO / "custom_components/quizify/www/css/src/04-lobby.css").read_text(encoding="utf-8")
    for sel in (".qz-team-solo", ".qz-team-keepAlone", ".qz-team.is-solo"):
        assert sel in css, sel
    for lang in ("en", "de", "es", "fr"):
        bundle = json.loads(
            (REPO / f"custom_components/quizify/www/i18n/{lang}.json").read_text(encoding="utf-8")
        )["teams"]
        for key in ("playingAlone", "joinATeam", "openCount", "keepAlone"):
            assert bundle.get(key), f"{lang}: teams.{key}"
        assert "plural" in bundle["openCount"] and "{count" in bundle["openCount"]
    # Teams close at game start: the line lives inside the lobby's team
    # section, so it leaves with the lobby, like the team block does.
    assert "team-solo" in BUNDLE_JS.read_text(encoding="utf-8")


def test_only_saying_with_someone_reveals_the_list(tmp_path: Path) -> None:
    out = _run(tmp_path, "together")

    assert out["askHidden"] is True
    assert out["pickHidden"] is False
    assert out["emptyHidden"] is False, "an empty list has to say it is empty"
    assert "Sofa" in out["listHtml"], "her team must appear on his screen"
    assert out["emptyHiddenAfter"] is True


def test_an_empty_name_is_sent_as_empty_not_refused(tmp_path: Path) -> None:
    """The name is a suggestion. Whitespace is the same as no answer, and the
    server picks one — a required field is the hurdle route C avoids."""
    out = _run(tmp_path, "open-team")

    assert out["nameRowHidden"] is False
    assert out["sent"] == [{"type": "create_team", "data": {"name": ""}}]


def test_the_team_screen_replaces_the_list_and_shows_who_is_in_it(
    tmp_path: Path,
) -> None:
    out = _run(tmp_path, "joined")

    assert out["mineHidden"] is False
    assert out["mineName"] == "Sofa"
    assert out["isTeamMode"] is True
    assert out["chipHidden"] is False, "the indicator says which entry is yours"
    assert out["mineMembers"] == "teams.waitingForTeammate"
    assert out["membersAfter"] == "Jan", "his joining lands on her screen"


def test_a_dissolved_team_is_noticed_and_explained(tmp_path: Path) -> None:
    """It arrives as a roster broadcast, not as an answer to anything she did."""
    out = _run(tmp_path, "dissolved")

    assert out["isTeamMode"] is False
    assert out["noteHidden"] is False
    assert out["note"] == "teams.dissolved"
    assert out["pickHidden"] is False, "she is put back in front of the list"
    assert out["chipHidden"] is True, "and the indicator goes with the team"


# ----------------------------------------------------------------------
# The question screen
# ----------------------------------------------------------------------


def test_dots_land_on_the_standing_answer_and_the_lock_runs_out(
    tmp_path: Path,
) -> None:
    out = _run(tmp_path, "answer-dots")

    assert out["marked"] == [False, True, False], "dots sit on one row only"
    assert "A" in out["dotHtml"] and "J" in out["dotHtml"], "every member shows"
    assert "is-setter" in out["dotHtml"], "the one who set it is the solid dot"
    assert out["chipSet"] == "teams.standingAnswer:Jan"
    assert out["locked"] == [True, True, True], "the brake is the team's"
    assert out["unlocked"] == [False, False, False], "and it lets go again"
    assert out["markedAfterReset"] == [False, False, False]


def test_a_solo_tap_still_locks_the_phone(tmp_path: Path) -> None:
    """The base game is untouched: a solo answer is final the moment it lands."""
    out = _run(tmp_path, "tap-solo")

    assert out["disabledAfterTap"] == [True, True, True]
    assert out["confirmationHidden"] is False
    assert [m["data"]["answer_index"] for m in out["sent"]] == [2], (
        "the second tap must not reach the server"
    )


def test_a_team_tap_leaves_the_phone_open_for_a_re_decision(
    tmp_path: Path,
) -> None:
    """This early return is the whole re-decision feature."""
    out = _run(tmp_path, "tap-team")

    assert out["disabledAfterTap"] == [False, False, False]
    assert out["confirmationHidden"] is True, "nothing was confirmed yet"
    assert [m["data"]["answer_index"] for m in out["sent"]] == [2, 0], (
        "a teammate changing their mind has to reach the server"
    )


def test_the_shipped_bundle_carries_the_team_module() -> None:
    """The page loads the bundle, not the modules — a forgotten rebuild ships
    a lobby whose buttons do nothing."""
    bundle = BUNDLE_JS.read_text("utf-8")

    assert "QuizifyPlayerTeam" in bundle
    assert "player-team.js" in bundle


def test_the_lightning_recap_reads_the_teams_row(tmp_path: Path) -> None:
    """The recap is keyed by whoever scored — the team, in team mode (#552).

    Found by playing it: the round scored "Sofa", the client looked itself up
    as "Anna", found nothing, and drew every question as a miss while the
    standings above it showed the team's 10 points.

    Since #728 the key is the team ID rather than its name — two teams may be
    called the same thing — so the payload here carries ids and the ``names``
    map beside them. What the row *shows* is unchanged, and that is what the
    assertions below still check.
    """
    _require_node()
    harness = tmp_path / "recap-harness.js"
    harness.write_text(_RECAP_HARNESS, encoding="utf-8")
    result = subprocess.run(
        ["node", str(harness), str(LIGHTNING_JS), str(TEAM_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"node harness failed:\n{result.stderr}"
    out = json.loads(result.stdout)

    assert out["threw"] is None, out["threw"]
    assert out["badge"] == "✓", "the team answered this one correctly"
    assert out["isYouRow"] == "Sofa", "the highlighted row is the team's"
