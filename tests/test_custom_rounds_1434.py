"""Custom round count, 1-50, next to the round chips (#1434)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from tests.admin_sources import ADMIN_SOURCES

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from custom_components.quizify.const import (  # noqa: E402
    MAX_NUM_ROUNDS,
    MIN_NUM_ROUNDS,
)

WWW = REPO / "custom_components" / "quizify" / "www"
ADMIN_JS = ADMIN_SOURCES.read_text(encoding="utf-8")
ADMIN_HTML = (WWW / "admin.html").read_text(encoding="utf-8")
LOCALES = ("en", "de", "fr", "es")


def test_custom_chip_and_field_exist_in_markup() -> None:
    group = re.search(r'id="rounds-chips".*?</div>', ADMIN_HTML, re.DOTALL)
    assert group and 'data-value="custom"' in group.group(0)
    field = re.search(r'<input[^>]*id="rounds-custom-input"[^>]*>', ADMIN_HTML)
    assert field
    assert f'min="{MIN_NUM_ROUNDS}"' in field.group(0)
    assert f'max="{MAX_NUM_ROUNDS}"' in field.group(0)
    row = re.search(r'<div[^>]*id="rounds-custom-row"[^>]*>', ADMIN_HTML)
    assert row and "hidden" in row.group(0)  # only shown once Custom is picked


def test_client_range_matches_server() -> None:
    assert f"var ROUNDS_MIN = {MIN_NUM_ROUNDS};" in ADMIN_JS
    assert f"var ROUNDS_MAX = {MAX_NUM_ROUNDS};" in ADMIN_JS
    assert "Math.min(ROUNDS_MAX, Math.max(ROUNDS_MIN, n))" in ADMIN_JS


def test_set_rounds_is_the_single_writer() -> None:
    assert "function _setRounds(" in ADMIN_JS
    after = ADMIN_JS.split("function _applyPreset(")[1]
    body = after.split("function _setAutoAdvance")[0]
    assert "_setRounds(rounds)" in body
    assert "selectedRounds = rounds" not in body
    # a value without a chip (a 35-round preset) lights Custom
    sr = ADMIN_JS.split("function _setRounds(")[1].split("function _setTimer")[0]
    assert "'custom'" in sr and "row.hidden" in sr


def test_custom_field_is_flagged_when_out_of_range() -> None:
    after = ADMIN_JS.split("if (roundsCustomInput) {")[1]
    handlers = after.split("if (timerCustomInput)")[0]
    assert handlers.count("_flagRoundsRange(roundsCustomInput)") == 2


@pytest.mark.parametrize("locale", LOCALES)
def test_new_strings_in_every_locale(locale: str) -> None:
    data = json.loads((WWW / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))
    for key in ("roundsCustomLabel", "roundsCustomHint"):
        assert data["setup"]["eigene"][key]
