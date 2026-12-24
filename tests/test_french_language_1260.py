"""Tests for French (fr) language integration (#1260).

French ships as a full UI + narration language; French question packs are a
separate piece of work. These tests pin the wiring that makes the UI language
work, and the one behaviour that must hold until packs exist: a French Home
Assistant never leaves the host on a game language with no playable packs.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.admin_sources import ADMIN_SOURCES

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game import tts_phrases  # noqa: E402
from custom_components.quizify.game.questions import QuestionBank  # noqa: E402
from custom_components.quizify.server import views  # noqa: E402

_PKG = _REPO_ROOT / "custom_components" / "quizify"
_I18N = _PKG / "www" / "i18n"
_ADMIN_JS = ADMIN_SOURCES.read_text("utf-8")
_I18N_JS = (_PKG / "www" / "js" / "i18n.js").read_text("utf-8")
_HOST_CARD_JS = (_PKG / "www" / "cards" / "quizify-host-card.js").read_text("utf-8")
_ADMIN_HTML = (_PKG / "www" / "admin.html").read_text("utf-8")


def _flat(node: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in node.items():
        if isinstance(value, dict):
            out.update(_flat(value, f"{prefix}{key}."))
        else:
            out[f"{prefix}{key}"] = value
    return out


def _bundle(code: str) -> dict[str, str]:
    return _flat(json.loads((_I18N / f"{code}.json").read_text("utf-8")))


def _placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\s*[,}]", text))


# ---------------------------------------------------------------------------
# The bundle
# ---------------------------------------------------------------------------


def test_fr_bundle_has_exactly_the_english_keys() -> None:
    en, fr = _bundle("en"), _bundle("fr")
    assert set(fr) == set(en)
    assert len(fr) == 752


def test_fr_bundle_has_no_empty_or_untranslated_copies() -> None:
    en, fr = _bundle("en"), _bundle("fr")
    assert all(isinstance(v, str) and v.strip() for v in fr.values())
    # Strings that legitimately read the same in French (names, units, icons).
    same = [k for k in en if en[k] == fr[k]]
    assert len(same) < 45, same


def test_fr_placeholders_match_english() -> None:
    en, fr = _bundle("en"), _bundle("fr")
    bad = {
        k: (_placeholders(en[k]), _placeholders(fr[k]))
        for k in en
        if _placeholders(en[k]) != _placeholders(fr[k])
    }
    assert not bad, bad


def test_fr_plural_branches_cover_zero_and_one_correctly() -> None:
    """French counts 0 as singular (CLDR ``one``), and an English template's
    literal ``one{1 point}`` would print "1 point" for zero. The French
    branches therefore use ``#``, never a hard-coded 1."""
    fr = _bundle("fr")
    plural = {k: v for k, v in fr.items() if ", plural," in v}
    assert plural
    for key, text in plural.items():
        assert "one{" in text and "other{" in text, key
        assert not re.search(r"one\{1[  ]", text), key


def test_fr_uses_french_typography() -> None:
    fr = _bundle("fr")
    # A question mark / exclamation mark / colon is preceded by a no-break
    # space, never a plain one or none (outside URLs, JSON and placeholders).
    for key, text in fr.items():
        if key == "packSubmit.placeholder":
            continue
        assert not re.search(r"[A-Za-zÀ-ÿ)][?!]", text.replace("{", " ")), key
        assert " ?" not in text and " !" not in text and " :" not in text, key


def test_fr_voice_is_tu_everywhere() -> None:
    fr = _bundle("fr")
    assert fr["join.enterName"].startswith("Saisis")  # tu
    assert fr["lobby.scanToJoin"].startswith("Scanne")  # tu, TV too (#1447)
    assert fr["lightning.splashTitle"] == "Prépare-toi\u00a0!"
    # One register: no vous-form left in any French string.
    vous = {
        k: v
        for k, v in fr.items()
        if re.search(r"\b(vous|votre|vos)\b|-vous\b|\b[A-Za-zéèê]+ez\b", v)
    }
    assert not vous, vous


_VOUS = re.compile(r"\b(vous|votre|vos)\b|-vous\b|\b(?!assez\b)[A-Za-zéèê]+ez\b")


def _walk_strings(node: object, path: str = ""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk_strings(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk_strings(value, f"{path}[{index}]")
    elif isinstance(node, str):
        yield path, node


def test_fr_voice_is_tu_in_tts_phrases() -> None:
    # Spoken narration is part of the same one-register rule (#1496).
    vous = {k: v for k, v in tts_phrases._PHRASES["fr"].items() if _VOUS.search(v)}
    assert not vous, vous


def test_fr_voice_is_tu_in_config_flow_translations() -> None:
    # HA's config-flow strings (translations/fr.json) too (#1496).
    data = json.loads((_PKG / "translations" / "fr.json").read_text("utf-8"))
    vous = {k: v for k, v in _walk_strings(data) if _VOUS.search(v)}
    assert not vous, vous


def test_glossary_has_french_terms_and_rules() -> None:
    glossary = json.loads((_I18N / "glossary.json").read_text("utf-8"))
    assert "fr" in glossary["voice"]
    assert "fr" in glossary["forbidden"]
    assert all("fr" in term for term in glossary["terms"])


def test_check_i18n_covers_french_and_is_clean() -> None:
    sys.path.insert(0, str(_REPO_ROOT / "scripts"))
    import check_i18n

    assert "fr" in check_i18n.LANGS
    report = check_i18n.run(_REPO_ROOT)
    fr_findings = [f.line() for f in report.findings if f.lang == "fr"]
    assert not fr_findings, "\n".join(fr_findings)


def test_fr_bundle_has_a_gzip_sibling() -> None:
    # aiohttp serves the pre-compressed sibling by itself; the generic
    # generated-artifacts test owns the byte-for-byte sync.
    assert (_I18N / "fr.json.gz").is_file()


# ---------------------------------------------------------------------------
# HA config-flow translations
# ---------------------------------------------------------------------------


def test_ha_config_flow_translation_is_complete() -> None:
    en = _flat(json.loads((_PKG / "translations" / "en.json").read_text("utf-8")))
    fr = _flat(json.loads((_PKG / "translations" / "fr.json").read_text("utf-8")))
    assert set(fr) == set(en)
    assert all(v.strip() for v in fr.values())
    for key in en:
        assert _placeholders(en[key]) == _placeholders(fr[key]), key


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def test_client_registers_french() -> None:
    assert "var SUPPORTED_LANGUAGES = ['en', 'de', 'es', 'fr', 'nl'];" in _I18N_JS
    assert "langLower.startsWith('fr')" in _I18N_JS
    assert "hl.indexOf('fr') === 0" in _I18N_JS
    assert "fr: true" in _HOST_CARD_JS
    assert "fr: '🇫🇷'" in _ADMIN_JS


def test_pack_request_form_offers_french() -> None:
    assert '<option value="fr">Français</option>' in _ADMIN_HTML


def test_server_language_metadata() -> None:
    assert views._language_chip_meta("fr") == ("🇫🇷", "Français")
    assert views._LANGUAGE_ORDER == ["de", "en", "es", "fr", "nl"]
    assert views._COUNT_UNITS["fr"] == "questions"


def test_resolve_default_lang_knows_french() -> None:
    assert views._resolve_default_lang("fr") == "fr"
    assert views._resolve_default_lang("fr-FR") == "fr"
    assert views._resolve_default_lang("fr-CA") == "fr"
    # The other languages keep their old mapping.
    assert views._resolve_default_lang("de-DE") == "de"
    assert views._resolve_default_lang("es") == "es"
    assert views._resolve_default_lang("pt") == "en"


def test_player_language_picker_offers_french() -> None:
    views._available_ui_languages.cache_clear()
    try:
        langs = views._available_ui_languages()
        html = views._render_ui_language_chips("fr")
    finally:
        views._available_ui_languages.cache_clear()
    assert langs == ("de", "en", "es", "fr", "nl")
    assert 'data-value="fr"' in html and "🇫🇷" in html
    assert 'aria-label="Français"' in html


# ---------------------------------------------------------------------------
# Admin chips: French only appears when French packs are loaded
# ---------------------------------------------------------------------------

_DE = {
    "language": "de",
    "question_count": 149,
    "name": "Geographie",
    "theme": "geography",
}
_EN = {
    "language": "en",
    "question_count": 150,
    "name": "Geography",
    "theme": "geography",
}
_FR = {
    "language": "fr",
    "question_count": 120,
    "name": "Géographie",
    "theme": "geography",
}


def test_no_french_chip_without_french_packs() -> None:
    html = views._render_language_chips({"a": _DE, "b": _EN}, default_lang="fr")
    assert "🇫🇷" not in html
    # fr is not present → first present language is the single active chip.
    assert html.count("chip active") == 1
    assert 'class="chip active" data-value="de"' in html


def test_french_chip_and_pack_card_when_packs_exist() -> None:
    pv = {"a": _DE, "b": _EN, "c": _FR}
    html = views._render_language_chips(pv, default_lang="fr")
    assert 'class="chip active" data-value="fr"' in html
    assert 'aria-label="Français"' in html
    cards = views._render_category_chips(pv, default_lang="fr")
    assert 'data-lang="fr"' in cards
    assert "120 questions" in cards


# ---------------------------------------------------------------------------
# The host with a French Home Assistant and no French packs (descoped packs)
# ---------------------------------------------------------------------------


def _run_node(script: str) -> str:
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False, timeout=30
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _initial_language(ha_lang: str, chips: list[str], browser: str = "fr-FR") -> str:
    """Run admin.js's own ``selectedLanguage`` initialiser in node."""
    start = _ADMIN_JS.index("    let selectedLanguage = (function () {")
    # The next statement in the core (selectedTimer moved to admin/setup.js, #1344).
    end = _ADMIN_JS.index("    // Game state\n    let currentPhase", start)
    snippet = _ADMIN_JS[start:end]
    script = f"""
    var chipValues = {json.dumps(chips)};
    var document = {{
      querySelector: function (sel) {{
        return {{ getAttribute: function () {{ return {json.dumps(ha_lang)}; }} }};
      }},
      getElementById: function (id) {{
        if (id !== 'language-chips') return null;
        return {{ querySelector: function (s) {{
          var m = /data-value="([^"]+)"/.exec(s);
          return m && chipValues.indexOf(m[1]) !== -1 ? {{}} : null;
        }} }};
      }}
    }};
    var window = {{ QuizifyI18n: {{ detectBrowserLanguage: function () {{
      return {json.dumps(browser[:2])}; }} }} }};
    var QuizifyI18n = window.QuizifyI18n;
    {snippet}
    console.log(selectedLanguage);
    """
    return _run_node(script)


@pytest.mark.skipif(
    subprocess.run(["which", "node"], capture_output=True).returncode != 0,
    reason="node not installed",
)
class TestAdminLanguageWithoutFrenchPacks:
    def test_french_ha_without_french_packs_falls_back_to_english(self) -> None:
        # No fr chip rendered → fr would build an empty question pool.
        assert _initial_language("fr", ["de", "en", "es"]) == "en"
        assert _initial_language("fr-FR", ["de", "en", "es"]) == "en"

    def test_french_ha_with_french_packs_uses_french(self) -> None:
        assert _initial_language("fr", ["de", "en", "fr"]) == "fr"

    def test_empty_ha_language_with_french_browser_falls_back_too(self) -> None:
        assert _initial_language("", ["de", "en", "es"]) == "en"
        assert _initial_language("", ["de", "en", "fr"]) == "fr"

    def test_other_languages_are_untouched(self) -> None:
        assert _initial_language("de", ["de", "en"]) == "de"
        assert _initial_language("es-ES", ["de", "en"]) == "es"
        assert _initial_language("en", ["de", "en"]) == "en"
        assert _initial_language("pt", ["de", "en"]) == "en"


def test_question_pool_for_french_without_packs_is_empty(tmp_path: Path) -> None:
    """The reason the admin must not pick 'fr' yet: the bank has no fallback."""
    (tmp_path / "geography-en.json").write_text(
        json.dumps(
            {
                "name": "Geography",
                "language": "en",
                "version": "1.0",
                "theme": "geography",
                "questions": [
                    {
                        "id": "g1",
                        "question": "Q?",
                        "difficulty": "easy",
                        "answers": [
                            {"text": "A", "correct": True},
                            {"text": "B", "correct": False},
                            {"text": "C", "correct": False},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    bank = QuestionBank(questions_dir=tmp_path)
    bank.load_category("geography-en")
    assert bank.build_pool(category=None, difficulty=None, language="fr") == []
    assert bank.build_pool(category=None, difficulty=None, language="en")


# ---------------------------------------------------------------------------
# Spoken narration
# ---------------------------------------------------------------------------


def test_french_is_a_supported_narration_language() -> None:
    assert "fr" in tts_phrases.SUPPORTED_LANGUAGES
    assert tts_phrases.normalize_language("fr") == "fr"
    assert tts_phrases.normalize_language("pt") == "en"  # unknown still → en


def test_french_phrases_have_exactly_the_english_keys() -> None:
    assert set(tts_phrases._PHRASES["fr"]) == set(tts_phrases._PHRASES["en"])


def test_french_phrases_format_with_the_same_placeholders() -> None:
    kwargs = {
        "round": 2,
        "total": 10,
        "text": "Quelle est la capitale ?",
        "options": "A, B, C",
        "answer": "Paris",
        "names": "Léa",
        "name": "Léa",
        "seconds": 5,
        "score": 120,
        "streak": 3,
        "points": 50,
    }
    for key in tts_phrases._PHRASES["en"]:
        assert tts_phrases.phrase("fr", key, **kwargs)
    assert (
        tts_phrases.phrase("fr", "question", **kwargs)
        == "Question 2 sur 10 : Quelle est la capitale ?"
    )


def test_french_join_names_and_regional_tag() -> None:
    assert tts_phrases.join_names("fr", ["Léa", "Hugo"]) == "Léa et Hugo"
    assert tts_phrases.join_names("fr", ["A", "B", "C"]) == "A et B et C"
    from custom_components.quizify import tts

    assert tts._PREFERRED_REGIONAL_TAG["fr"] == "fr-FR"


def test_featured_pack_subtitle_for_french_has_every_logic() -> None:
    from custom_components.quizify.server.views import _FEATURED_SUB_TEXT

    assert set(_FEATURED_SUB_TEXT["fr"]) == {
        "most-played",
        "most-difficult",
        "default",
        "seasonal",
    }
