"""The host's phone finale offers "Next game, same guests" (#1442).

The host plays along on the phone by default, so the finale there must carry
the same ``back_to_lobby`` action the host page has (#1326): primary "Next
game" (everyone stays in), "Play again" as secondary, "New game" demoted to a
text link.
"""

from __future__ import annotations

import json
import re

import pytest

from tests.test_rearm_continue_and_play_again_877 import (
    _I18N,
    _JS,
    _NEEDS_NODE,
    _STUB,
    _WWW,
    _node,
)

HTML = (_WWW / "player.html").read_text(encoding="utf-8")
LOCALES = ("en", "de", "fr", "es")


def _tag(ident: str) -> str:
    return re.search(r"<button[^>]*" + re.escape(ident) + r"[^>]*>", HTML).group(0)


def _classes(ident: str) -> list[str]:
    return re.search(r'class="([^"]*)"', _tag(ident)).group(1).split()


def test_finale_stack_order_and_hierarchy() -> None:
    stack = HTML[HTML.index('id="end-admin-controls"') :]
    stack = stack[: stack.index("end-player-message")]
    order = [
        stack.index('id="next-game-btn"'),
        stack.index('id="play-again-same-btn"'),
        stack.index('id="new-game-btn"'),
    ]
    assert order == sorted(order)
    assert "btn-primary" in _classes('id="next-game-btn"')
    assert "btn-secondary" in _classes('id="play-again-same-btn"')
    assert "btn-primary" not in _classes('id="play-again-same-btn"')
    assert "resbtn--link" in _classes('id="new-game-btn"')


def test_next_game_reuses_the_host_page_keys() -> None:
    block = HTML[HTML.index('id="next-game-btn"') :]
    block = block[: block.index("</button>")]
    assert 'data-i18n="admin.nextGame"' in block
    assert 'data-i18n="admin.nextGameSub"' in block


@pytest.mark.parametrize("locale", LOCALES)
def test_reused_keys_exist(locale: str) -> None:
    data = json.loads((_I18N / f"{locale}.json").read_text(encoding="utf-8"))
    assert data["admin"]["nextGame"] and data["admin"]["nextGameSub"]


_SCRIPT = """
require({stub});
QZ.serveI18n({i18n});
QZ.load({i18njs});
QZ.els(['end-admin-controls', 'end-player-message', 'end-meta-line',
    'end-hero-name', 'end-hero-score', 'end-chiprow',
    'end-highlights-section', 'end-scoreboard', 'end-share-section',
    'end-share-strip', 'end-share-title', 'end-share-facts', 'end-share-btn',
    'end-share-status', 'next-game-btn', 'play-again-same-btn',
    'new-game-btn']);
var next = document.getElementById('next-game-btn');
var sent = [];
globalThis.WebSocket = {{ OPEN: 1 }};
window.WebSocket = globalThis.WebSocket;
window.QuizifyPlayerUtils = {{
    state: {{ isAdmin: true, playerName: 'Markus', ws: {{ readyState: 1,
        send: function (raw) {{ sent.push(JSON.parse(raw).type); }} }} }},
    showView: function () {{}},
    escapeHtml: function (s) {{ return String(s); }}
}};
window.QuizifyUtils = {{}};
QZ.load({end});
var E = window.QuizifyPlayerEnd;
var finale = {{ leaderboard: [
    {{ name: 'Markus', entrant_id: 'Markus', rank: 1, score: 42, is_admin: true }},
    {{ name: 'Anna', entrant_id: 'Anna', rank: 2, score: 30 }}],
    superlatives: [], total_rounds: 5 }};
(async function () {{
    await window.QuizifyI18n.init('de');
    E.updateEndView(finale);
    E.setupNewGameButton();
    next.click();
    var afterFirst = sent.slice();
    var disabledAfterTap = next.disabled;
    // rematch / next finale on the same page: the button is armed again
    E.updateEndView(finale);
    E.setupNewGameButton();
    var armedSecond = !next.disabled;
    next.click();
    console.log(JSON.stringify({{ afterFirst: afterFirst, sent: sent,
        disabledAfterTap: disabledAfterTap, armedSecond: armedSecond }}));
}})();
"""


@_NEEDS_NODE
def test_next_game_sends_back_to_lobby_every_finale() -> None:
    result = _node(
        _SCRIPT.format(
            stub=json.dumps(str(_STUB)),
            i18n=json.dumps(str(_I18N)),
            i18njs=json.dumps(str(_JS / "i18n.js")),
            end=json.dumps(str(_JS / "player-end.js")),
        )
    )
    assert result["afterFirst"] == ["back_to_lobby"]
    assert result["disabledAfterTap"] is True
    assert result["armedSecond"] is True
    assert result["sent"] == ["back_to_lobby", "back_to_lobby"]
