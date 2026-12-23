"""Reported questions are readable and can be taken out of play (#1559).

Before: the stats page listed reports by question id only (plus an always
empty "Reason" column), and ``build_pool`` did not know about them, so a
question flagged as wrong came back in the next game.

Now:

* ``GET /api/quizify/flags`` groups the reports per question and carries the
  question itself (text, answers, which one is right), and the removed ones.
* ``POST /api/quizify/flags/review`` takes the host's verdict: ``ok`` clears
  the reports so far, ``remove`` takes the question out of every pool,
  ``undo_ok`` / ``restore`` take either back.
* The question bank leaves removed ids out of every pool, also after a
  restart (``load_removed_into``).
* The page renders one card per question with the two verdicts, an undo
  toast and the folded "Removed (n)" list.
"""

# The page half embeds the analytics script and long HTML fragments verbatim.
# ruff: noqa: E501

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO))

from custom_components.quizify.game.questions import (  # noqa: E402
    Answer,
    Question,
    QuestionBank,
)
from custom_components.quizify.server import views  # noqa: E402
from custom_components.quizify.server.context import APP_CTX_KEY  # noqa: E402
from custom_components.quizify.server.flag_store import (  # noqa: E402
    FlagStore,
    load_removed_into,
)

_TOKEN = "valid-admin-token"
_WWW = _REPO / "custom_components" / "quizify" / "www"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"


class _Runtime:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir

    async def run_in_executor(self, func, *args):  # noqa: ANN001, ANN002
        return func(*args)


class _Conn:
    def validate_admin_token(self, token: str) -> bool:
        return token == _TOKEN


class _Req:
    def __init__(self, ctx, *, token: str | None = _TOKEN, body=None) -> None:  # noqa: ANN001
        self.app = {APP_CTX_KEY: ctx}
        self.query: dict[str, str] = {}
        self.headers: dict[str, str] = {}
        if token is not None:
            self.headers["X-Quizify-Token"] = token
        self._body = body

    async def json(self):  # noqa: ANN201
        return self._body


def _q(qid: str, text: str = "", difficulty: str = "medium") -> Question:
    return Question(
        id=qid,
        question=text or f"Question {qid}?",
        answers=[
            Answer("Right", True),
            Answer("Wrong one", False),
            Answer("Wrong two", False),
        ],
        difficulty=difficulty,
        category="Weihnachten",
        language="de",
    )


def _bank(*ids: str) -> QuestionBank:
    bank = QuestionBank()
    bank._categories = {"xmas": [_q(i) for i in ids]}
    bank._loaded = True
    return bank


def _ctx(tmp_path: Path, bank: QuestionBank | None = None):
    return SimpleNamespace(
        runtime=_Runtime(tmp_path),
        ws_handler=SimpleNamespace(conn=_Conn()),
        game=SimpleNamespace(question_bank=bank or _bank("q1", "q2", "q3")),
        stores={},
    )


def _write_flags(tmp_path: Path, rows: list[dict]) -> None:
    with (tmp_path / "flagged.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


# ---------------------------------------------------------------------------
# The bank: a removed question is never drawn
# ---------------------------------------------------------------------------


def test_build_pool_leaves_removed_questions_out() -> None:
    bank = _bank("q1", "q2", "q3")
    bank.set_removed_ids({"q2"})

    ids = {q.id for q in bank.build_pool()}

    assert ids == {"q1", "q3"}
    # Every entry point goes through build_pool: the main queue too.
    bank.reset()
    assert "q2" not in {q.id for q in bank._queue}


def test_build_pool_leaves_removed_out_with_freshness_on() -> None:
    bank = _bank("q1", "q2", "q3")
    bank.set_avoid_recent_repeats(True)
    bank.set_removed_ids({"q1"})

    assert {q.id for q in bank.build_pool(category="xmas")} == {"q2", "q3"}


def test_removing_mid_game_drops_the_question_from_the_queue() -> None:
    bank = _bank("q1", "q2", "q3")
    bank.reset()

    bank.set_removed_ids({"q3"})

    assert "q3" not in {q.id for q in bank._queue}


def test_restoring_puts_the_question_back_in_the_pool() -> None:
    bank = _bank("q1", "q2")
    bank.set_removed_ids({"q2"})
    bank.set_removed_ids(set())

    assert {q.id for q in bank.build_pool()} == {"q1", "q2"}


# ---------------------------------------------------------------------------
# The store: verdicts and the grouped overview
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_overview_groups_reports_per_question(tmp_path: Path) -> None:
    _write_flags(
        tmp_path,
        [
            {"ts": 100, "question_id": "q1", "player_name": "Lena"},
            {"ts": 200, "question_id": "q2", "player_name": "Jonas"},
            {"ts": 300, "question_id": "q1", "player_name": "Jonas"},
            {"ts": 400, "question_id": "q1", "player_name": "Lena"},
        ],
    )

    overview = await FlagStore(_Runtime(tmp_path)).overview()

    assert overview["open"] == [
        {"question_id": "q1", "count": 3, "players": ["Lena", "Jonas"], "last_ts": 400},
        {"question_id": "q2", "count": 1, "players": ["Jonas"], "last_ts": 200},
    ]
    assert overview["removed"] == []


@pytest.mark.asyncio
async def test_ok_clears_the_reports_so_far_and_undo_brings_them_back(
    tmp_path: Path,
) -> None:
    _write_flags(tmp_path, [{"ts": 100, "question_id": "q1", "player_name": "A"}])
    store = FlagStore(_Runtime(tmp_path))

    await store.review("q1", "ok")
    assert (await store.overview())["open"] == []

    await store.review("q1", "undo_ok")
    assert [g["question_id"] for g in (await store.overview())["open"]] == ["q1"]


@pytest.mark.asyncio
async def test_a_report_after_ok_shows_again(tmp_path: Path) -> None:
    _write_flags(tmp_path, [{"ts": 100, "question_id": "q1", "player_name": "A"}])
    store = FlagStore(_Runtime(tmp_path))
    await store.review("q1", "ok")

    later = int(time.time()) + 100
    with (tmp_path / "flagged.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": later, "question_id": "q1", "player_name": "B"}) + "\n")

    assert (await store.overview())["open"] == [
        {"question_id": "q1", "count": 1, "players": ["B"], "last_ts": later}
    ]


@pytest.mark.asyncio
async def test_remove_and_restore(tmp_path: Path) -> None:
    _write_flags(tmp_path, [{"ts": 100, "question_id": "q1", "player_name": "A"}])
    store = FlagStore(_Runtime(tmp_path))

    assert await store.review("q1", "remove") == {"q1"}
    overview = await store.overview()
    assert overview["open"] == []
    assert [r["question_id"] for r in overview["removed"]] == ["q1"]

    assert await store.review("q1", "restore") == set()
    overview = await store.overview()
    assert [g["question_id"] for g in overview["open"]] == ["q1"]
    assert overview["removed"] == []


@pytest.mark.asyncio
async def test_unknown_action_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        await FlagStore(_Runtime(tmp_path)).review("q1", "delete_everything")


@pytest.mark.parametrize("content", ["[]", '"x"', "null", "{", ""])
@pytest.mark.asyncio
async def test_a_broken_review_file_is_an_empty_review(
    tmp_path: Path, content: str
) -> None:
    (tmp_path / "flag_review.json").write_text(content, encoding="utf-8")

    assert await FlagStore(_Runtime(tmp_path)).removed_ids() == set()


@pytest.mark.asyncio
async def test_removed_questions_stay_out_after_a_restart(tmp_path: Path) -> None:
    await FlagStore(_Runtime(tmp_path)).review("q2", "remove")

    fresh = _bank("q1", "q2", "q3")
    await load_removed_into(_Runtime(tmp_path), fresh)

    assert {q.id for q in fresh.build_pool()} == {"q1", "q3"}


# ---------------------------------------------------------------------------
# The views
# ---------------------------------------------------------------------------


def test_flag_list_carries_the_question_itself(tmp_path: Path) -> None:
    _write_flags(
        tmp_path,
        [
            {"ts": 100, "question_id": "q1", "player_name": "Lena"},
            {"ts": 200, "question_id": "gone_1", "player_name": "Jonas"},
        ],
    )
    resp = asyncio.run(views.flag_list_view(_Req(_ctx(tmp_path))))
    body = json.loads(resp.body)

    by_id = {q["question_id"]: q for q in body["questions"]}
    assert by_id["q1"]["question"] == {
        "text": "Question q1?",
        "pack": "Weihnachten",
        "difficulty": "medium",
        "answers": [
            {"text": "Right", "correct": True},
            {"text": "Wrong one", "correct": False},
            {"text": "Wrong two", "correct": False},
        ],
    }
    # Not in any pack any more: the page says so and offers "delete report".
    assert by_id["gone_1"]["question"] is None
    # The raw log stays for API callers.
    assert len(body["flags"]) == 2
    assert body["removed"] == []


def test_review_remove_takes_the_question_out_of_play_at_once(tmp_path: Path) -> None:
    bank = _bank("q1", "q2", "q3")
    ctx = _ctx(tmp_path, bank)

    resp = asyncio.run(
        views.flag_review_view(_Req(ctx, body={"question_id": "q2", "action": "remove"}))
    )

    assert resp.status == 200
    assert {q.id for q in bank.build_pool()} == {"q1", "q3"}

    asyncio.run(
        views.flag_review_view(_Req(ctx, body={"question_id": "q2", "action": "restore"}))
    )
    assert {q.id for q in bank.build_pool()} == {"q1", "q2", "q3"}


def test_review_is_host_only(tmp_path: Path) -> None:
    for token in (None, "nope"):
        resp = asyncio.run(
            views.flag_review_view(
                _Req(_ctx(tmp_path), token=token, body={"question_id": "q1", "action": "remove"})
            )
        )
        assert resp.status == 401
    assert not (tmp_path / "flag_review.json").exists()


@pytest.mark.parametrize(
    "body",
    [
        {"question_id": "q1", "action": "nuke"},
        {"question_id": "", "action": "remove"},
        {"action": "remove"},
        ["q1"],
    ],
)
def test_review_rejects_a_bad_body(tmp_path: Path, body) -> None:  # noqa: ANN001
    resp = asyncio.run(views.flag_review_view(_Req(_ctx(tmp_path), body=body)))
    assert resp.status == 400


def test_review_route_is_registered() -> None:
    assert ("POST", "/api/quizify/flags/review", views.flag_review_view) in views.ROUTES


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _analytics_script() -> str:
    html = (_WWW / "analytics.html").read_text("utf-8")
    m = re.search(r"<script>\s*(\(function\(\) \{.*?\}\)\(\);)\s*</script>", html, re.S)
    assert m, "analytics.html inline script not found"
    return m.group(1)


_PAGE = r"""
require(STUB);
QZ.els(['loading', 'content', 'empty', 'load-error', 'load-error-detail', 'load-retry',
        'stale-note', 'flags-section', 'flags-sub', 'flags-error', 'flags-retry',
        'flags-card', 'flagged-questions', 'flags-more', 'flags-removed',
        'flags-removed-title', 'flags-removed-list', 'flags-toast', 'flags-toast-text',
        'flags-toast-undo', 'total-games', 'avg-players', 'total-rounds', 'chart',
        'top-players', 'category-stats', 'recent-games']);
['load-error', 'stale-note', 'flags-error', 'flags-toast'].forEach(function (id) {
    document.getElementById(id).hidden = true;
});
// The stub's innerHTML does not serialise textContent; the page escapes
// through a span, so give it one that does.
var _createElement = document.createElement;
document.createElement = function (tag) {
    if (String(tag).toLowerCase() !== 'span') return _createElement(tag);
    var text = '';
    return {
        set textContent(v) { text = String(v); },
        get innerHTML() {
            return text.replace(/&/g, '&amp;').replace(/</g, '&lt;')
                .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
        }
    };
};
var clicks = {};
['flagged-questions', 'flags-removed-list'].forEach(function (id) {
    QZ.el(id).addEventListener = function (type, fn) { clicks[id] = fn; };
});
global.setTimeout = window.setTimeout = function () { return 1; };
global.QuizifyUtils = window.QuizifyUtils = { readAdminToken: function () { return 'tok'; } };
window.QuizifyI18n = { t: function (k, p) { return p ? k + JSON.stringify(p) : k; } };
var posts = [];
var listing = LISTING;
global.fetch = window.fetch = function (url, init) {
    if (init && init.method === 'POST') {
        posts.push({ url: url, body: JSON.parse(init.body), token: init.headers['X-Quizify-Token'] });
        return Promise.resolve({ ok: true, status: 200, json: function () { return Promise.resolve({ ok: true }); } });
    }
    var body = url.indexOf('/flags') !== -1 ? listing : { total_games: 0 };
    return Promise.resolve({ ok: true, status: 200, json: function () { return Promise.resolve(body); } });
};
PAGE
function tick(n, fn) { if (!n) return fn(); setImmediate(function () { tick(n - 1, fn); }); }
function button(action, qid) {
    var b = document.createElement('button');
    b.setAttribute('data-action', action);
    b.setAttribute('data-qid', qid);
    return b;
}
var g = function (id) { return document.getElementById(id); };
var out = {};
tick(4, function () {
    out.cards = g('flagged-questions').innerHTML;
    out.sub = g('flags-sub').textContent;
    out.section = g('flags-section').style.display;
    out.removedHidden = g('flags-removed').hidden;
    out.removedTitle = g('flags-removed-title').textContent;
    out.removedList = g('flags-removed-list').innerHTML;
    out.moreHidden = g('flags-more').hidden;
    out.more = g('flags-more').textContent;
    clicks['flagged-questions']({ target: button('remove', 'q1') });
    tick(4, function () {
        out.toastShown = !g('flags-toast').hidden;
        out.toast = g('flags-toast-text').textContent;
        g('flags-toast-undo').click();
        tick(4, function () {
            clicks['flags-removed-list']({ target: button('restore', 'q9') });
            tick(4, function () {
                out.posts = posts;
                console.log(JSON.stringify(out));
            });
        });
    });
});
"""


def _run_page(listing: dict) -> dict:
    script = (
        _PAGE.replace("STUB", json.dumps(str(_STUB)))
        .replace("LISTING", json.dumps(listing))
        .replace("PAGE", _analytics_script())
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def _open(qid: str, ts: int, players: list[str], count: int = 1) -> dict:
    return {
        "question_id": qid,
        "count": count,
        "players": players,
        "last_ts": ts,
        "question": {
            "text": f"Text of {qid}",
            "pack": "Weihnachten",
            "difficulty": "medium",
            "answers": [
                {"text": "Thanksgiving", "correct": True},
                {"text": "Easter", "correct": False},
            ],
        },
    }


_LISTING = {
    "flags": [],
    "questions": [_open("q2", 100, ["Jonas"]), _open("q1", 200, ["Lena", "Jonas"], 3)],
    "removed": [
        {"question_id": "q9", "removed_at": 50, "question": {"text": "Removed one", "answers": []}}
    ],
}


@_NEEDS_NODE
def test_page_renders_one_card_per_question_newest_first() -> None:
    r = _run_page(_LISTING)

    assert r["section"] == "block"
    cards = r["cards"]
    assert cards.index("Text of q1") < cards.index("Text of q2")
    # The right answer is marked; the wrong one is not.
    assert '<div class="flag-ans flag-ans--ok"><span class="flag-ans-key">A</span><span>Thanksgiving' in cards
    assert '<div class="flag-ans"><span class="flag-ans-key">B</span><span>Easter' in cards
    assert 'analytics.flagCount{&quot;count&quot;:3}' in cards or 'analytics.flagCount{"count":3}' in cards
    assert "Lena, Jonas" in cards
    assert 'data-action="ok" data-qid="q1"' in cards
    assert 'data-action="remove" data-qid="q1"' in cards
    # No question id as the headline any more, no "Reason" column.
    assert "thFlagReason" not in cards and "<table" not in cards
    assert r["sub"] == 'analytics.flagSub{"count":2}'
    assert r["removedHidden"] is False
    assert r["removedTitle"] == 'analytics.flagRemovedList{"count":1}'
    assert "Removed one" in r["removedList"]
    assert 'data-action="restore" data-qid="q9"' in r["removedList"]
    assert r["moreHidden"] is True


@_NEEDS_NODE
def test_remove_posts_the_verdict_and_offers_undo() -> None:
    r = _run_page(_LISTING)

    assert r["toastShown"] is True
    assert r["toast"] == "analytics.flagRemovedToast"
    assert [(p["url"], p["body"]) for p in r["posts"]] == [
        ("/api/quizify/flags/review", {"question_id": "q1", "action": "remove"}),
        ("/api/quizify/flags/review", {"question_id": "q1", "action": "restore"}),
        ("/api/quizify/flags/review", {"question_id": "q9", "action": "restore"}),
    ]
    assert all(p["token"] == "tok" for p in r["posts"])


@_NEEDS_NODE
def test_more_than_six_cards_fold_behind_show_more() -> None:
    listing = dict(_LISTING, questions=[_open(f"q{i}", 100 + i, ["A"]) for i in range(8)])
    r = _run_page(listing)

    assert r["cards"].count('class="flag-q"') == 6
    assert r["moreHidden"] is False
    assert r["more"] == 'analytics.flagMore{"count":2}'


@_NEEDS_NODE
def test_a_question_no_longer_in_a_pack_offers_delete_report() -> None:
    gone = dict(_open("old_1", 100, ["A"]), question=None)
    r = _run_page(dict(_LISTING, questions=[gone], removed=[]))

    assert "analytics.flagGone" in r["cards"]
    assert "analytics.flagDelete" in r["cards"]
    assert 'data-action="remove"' not in r["cards"]
    assert r["removedHidden"] is True
