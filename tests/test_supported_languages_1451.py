"""One supported-language list (#1451): every per-language table covers it."""

from __future__ import annotations

import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO))

from custom_components.quizify import const, tts  # noqa: E402
from custom_components.quizify.game import tts_phrases  # noqa: E402
from custom_components.quizify.server import views  # noqa: E402

_CC = _REPO / "custom_components" / "quizify"
_WANT = set(const.SUPPORTED_LANGUAGES)


def test_const_is_the_source() -> None:
    assert const.SUPPORTED_LANGUAGES is tts_phrases.SUPPORTED_LANGUAGES
    assert list(const.SUPPORTED_LANGUAGES) == views._LANGUAGE_ORDER


def test_server_tables_cover_exactly_the_supported_set() -> None:
    assert set(views._LANGUAGE_META) == _WANT
    assert set(views._COUNT_UNITS) == _WANT
    assert set(views._FEATURED_DEFAULTS) == _WANT
    assert set(views._FEATURED_SUB_TEXT) == _WANT
    assert set(tts._PREFERRED_REGIONAL_TAG) == _WANT
    assert {tts_phrases.normalize_language(c) for c in _WANT} == _WANT


def test_default_language_resolves_every_supported_code() -> None:
    for code in const.SUPPORTED_LANGUAGES:
        assert views._resolve_default_lang(f"{code}-XX") == code
    assert views._resolve_default_lang("sv") == "en"
    assert views._resolve_default_lang(None) == "en"


def test_shipped_bundles_and_client_lists_match() -> None:
    bundles = {p.stem for p in (_CC / "www" / "i18n").glob("??.json")}
    assert bundles == _WANT
    i18n_js = (_CC / "www" / "js" / "i18n.js").read_text("utf-8")
    m = re.search(r"var SUPPORTED_LANGUAGES = \[([^\]]+)\]", i18n_js)
    assert m and set(re.findall(r"'(\w+)'", m.group(1))) == _WANT
    card = (_CC / "www" / "cards" / "quizify-host-card.js").read_text("utf-8")
    m = re.search(r"var SUPPORTED_LANGS = \{([^}]+)\}", card)
    assert m and set(re.findall(r"(\w+):", m.group(1))) == _WANT
    check = (_REPO / "scripts" / "check_i18n.py").read_text("utf-8")
    m = re.search(r"^LANGS = \(([^)]+)\)", check, re.M)
    assert m and set(re.findall(r'"(\w+)"', m.group(1))) == _WANT
