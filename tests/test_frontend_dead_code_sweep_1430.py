"""Pins the #1430 dead-code sweep so the removed pieces do not creep back."""

from __future__ import annotations

import json
from pathlib import Path

_WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"


def _read(rel: str) -> str:
    return (_WWW / rel).read_text(encoding="utf-8")


def _flat(node: dict, prefix: str = "") -> set[str]:
    out: set[str] = set()
    for k, v in node.items():
        name = f"{prefix}.{k}" if prefix else k
        out |= _flat(v, name) if isinstance(v, dict) else {name}
    return out


def test_admin_join_modal_has_only_the_join_mode() -> None:
    setup = _read("js/admin/setup.js")
    for gone in ("doStartGame()", "_adminModalMode", "joinModalTitleStart", "isStart"):
        assert gone not in setup.replace("doStartGameNoJoin", ""), gone
    assert "function doStartGame(" not in setup
    assert "openAdminJoinModal('join')" not in setup


def test_unused_i18n_keys_are_gone_in_all_languages() -> None:
    dead = {
        "admin.joinModalTitleStart",
        "admin.joinModalSubtitleStart",
        "admin.joinModalBtnStart",
        "admin.categoriesCount",
        "admin.settingsSummary",
        "podium.title",
        "categories.mixed",
        "errors.CONNECTION_LOST",
        "errors.checkNetwork",
        "errors.thanksForPlaying",
    }
    for lang in ("de", "en", "es", "fr"):
        keys = _flat(json.loads(_read(f"i18n/{lang}.json")))
        assert not (dead & keys), (lang, dead & keys)
        assert not [k for k in keys if k.startswith(("podium.", "categories."))]


def test_hidden_summary_nodes_and_dead_markup_are_gone() -> None:
    admin = _read("admin.html")
    for ident in (
        "category-summary",
        "game-settings-summary",
        "lobby-player-count",
        "admin-answer-area",
    ):
        assert f'id="{ident}"' not in admin, ident
    assert 'id="question-loading"' not in _read("player.html")
    assert not (_WWW / "img" / "quizify-logo.png").exists()


def test_dead_js_leftovers_are_gone() -> None:
    assert "BOARD_POWERUPS" not in _read("js/dashboard.js")
    assert "BOARD_POWERUPS" not in _read("js/admin/live-control.js")
    assert "renderLeaderboard" not in _read("js/player-utils.js")
    assert "getErrorMessage" not in _read("js/i18n.js")
    assert "house-children" not in _read("js/admin/house.js")
    admin = _read("js/admin.js")
    for name in ("_readTtsConfig", "_loadHouseEntities", "_loadCustomPresets"):
        assert name not in admin, name


def test_dead_css_is_gone() -> None:
    css = _read("css/styles.css")
    for gone in (
        "@keyframes logo-pulse",
        "@keyframes pop-in",
        "@keyframes playerCardJoin",
        "@keyframes blink",
        "connection-indicator--disconnected",
        "chip--active",
        ".is-score-zero",
        "section-header--inline",
        "pl-result-verdict-circle--correct",
        ".admin-answer-area",
    ):
        assert gone not in css, gone
