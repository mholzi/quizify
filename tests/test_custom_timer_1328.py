"""Custom per-question timer, 5-300 s (#1328)."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from tests.admin_sources import ADMIN_SOURCES

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from custom_components.quizify.server.preset_store import (  # noqa: E402
    MAX_TIMER,
    MIN_TIMER,
    PresetValidationError,
)
from tests.test_saved_presets_433 import _store  # noqa: E402

WWW = REPO / "custom_components" / "quizify" / "www"
ADMIN_JS = ADMIN_SOURCES.read_text(encoding="utf-8")
ADMIN_HTML = (WWW / "admin.html").read_text(encoding="utf-8")
README = (REPO / "README.md").read_text(encoding="utf-8")
LOCALES = ("en", "de", "fr", "es")


def _save(tmp_path: Path, timer):
    return asyncio.run(_store(tmp_path).save({"name": "t", "timer": timer}))


@pytest.mark.parametrize("timer", [5, 6, 77, 299, 300, "42"])
def test_store_accepts_values_in_range(tmp_path: Path, timer) -> None:
    assert _save(tmp_path, timer)["timer"] == int(timer)


@pytest.mark.parametrize("timer", [-1, 0, 4, 301, 1000])
def test_store_rejects_values_out_of_range(tmp_path: Path, timer) -> None:
    with pytest.raises(PresetValidationError) as exc:
        _save(tmp_path, timer)
    assert exc.value.code == "timer_out_of_range"


def test_bounds_match_the_game_clamp() -> None:
    assert (MIN_TIMER, MAX_TIMER) == (5, 300)


def test_timer_is_optional(tmp_path: Path) -> None:
    rec = asyncio.run(_store(tmp_path).save({"name": "t"}))
    assert "timer" not in rec


# ------------------------------------------------------------- client


def test_custom_chip_and_field_exist_in_markup() -> None:
    group = re.search(r'id="timer-chips".*?</div>', ADMIN_HTML, re.DOTALL)
    assert group and 'data-value="custom"' in group.group(0)
    field = re.search(r'<input[^>]*id="timer-custom-input"[^>]*>', ADMIN_HTML)
    assert field
    assert 'min="5"' in field.group(0) and 'max="300"' in field.group(0)
    assert 'id="timer-custom-row"' in ADMIN_HTML


def test_client_range_matches_server() -> None:
    assert f"var TIMER_MIN = {MIN_TIMER};" in ADMIN_JS
    assert f"var TIMER_MAX = {MAX_TIMER};" in ADMIN_JS
    assert "Math.min(TIMER_MAX, Math.max(TIMER_MIN, n))" in ADMIN_JS


def test_set_timer_is_the_single_writer() -> None:
    assert "function _setTimer(" in ADMIN_JS
    after = ADMIN_JS.split("function _applyPreset(")[1]
    body = after.split("function _setAutoAdvance")[0]
    assert "_setTimer(timer)" in body
    assert "selectedTimer = timer" not in body
    # a value without a chip lights Custom
    st = ADMIN_JS.split("function _setTimer(")[1].split("function _activateChip")[0]
    assert "'custom'" in st and "row.hidden" in st


def test_server_code_is_mapped_and_localized() -> None:
    assert "timer_out_of_range: 'setup.preset.errTimerRange'" in ADMIN_JS


@pytest.mark.parametrize("locale", LOCALES)
def test_new_strings_in_every_locale(locale: str) -> None:
    data = json.loads((WWW / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))
    for key in ("timerCustom", "timerCustomLabel", "timerCustomHint"):
        assert data["setup"]["eigene"][key]
    assert data["setup"]["preset"]["errTimerRange"]


def test_readme_mentions_the_custom_chip() -> None:
    assert "**Custom** chip" in README
