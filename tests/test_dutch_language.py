"""Dutch (nl) is a full UI and narration language."""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.quizify.server import views

_CC = Path(__file__).resolve().parent.parent / "custom_components" / "quizify"
_I18N = _CC / "www" / "i18n"


def _flat(node: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in node.items():
        path = f"{prefix}{key}"
        keys |= _flat(value, f"{path}.") if isinstance(value, dict) else {path}
    return keys


def _bundle(code: str) -> set[str]:
    return _flat(json.loads((_I18N / f"{code}.json").read_text("utf-8")))


def test_bundle_has_the_same_keys_as_english() -> None:
    assert _bundle("nl") == _bundle("en")


def test_dutch_home_assistant_resolves_to_dutch() -> None:
    assert views._resolve_default_lang("nl") == "nl"
    assert views._resolve_default_lang("nl-BE") == "nl"


def test_player_language_picker_offers_dutch() -> None:
    views._available_ui_languages.cache_clear()
    try:
        html = views._render_ui_language_chips("nl")
    finally:
        views._available_ui_languages.cache_clear()
    assert 'data-value="nl"' in html and "🇳🇱" in html
    assert 'aria-label="Nederlands"' in html


def test_featured_pack_falls_back_to_a_loaded_pack() -> None:
    """There is no built-in Dutch pack yet, so any loaded one must do."""
    assert views._featured_default_slug("nl", {"community-x": {}}) == "community-x"


def test_setup_summary_has_dutch_flag_1638():
    """#1638: the setup summary line shows the Dutch flag, not the globe fallback."""
    import re
    from pathlib import Path

    js = (
        Path(__file__).resolve().parents[1]
        / "custom_components/quizify/www/js/admin/setup.js"
    ).read_text(encoding="utf-8")
    m = re.search(r"var LANG_FLAGS = \{([^}]*)\}", js)
    assert m, "LANG_FLAGS map not found"
    assert re.search(r"\bnl:\s*'🇳🇱'", m.group(1))
