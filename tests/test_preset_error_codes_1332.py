"""Preset save errors are localized, never raw server English (#1332)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from tests.admin_sources import ADMIN_SOURCES

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from custom_components.quizify.server import preset_store  # noqa: E402
from custom_components.quizify.server.preset_store import (  # noqa: E402
    PresetValidationError,
)

WWW = REPO / "custom_components" / "quizify" / "www"
ADMIN_JS = ADMIN_SOURCES.read_text(encoding="utf-8")
VIEWS = (REPO / "custom_components" / "quizify" / "server" / "views.py").read_text(
    encoding="utf-8"
)
LOCALES = ("en", "de", "fr", "es")


def _table() -> dict[str, str]:
    block = ADMIN_JS.split("var _PRESET_ERROR_KEYS = {")[1].split("};")[0]
    return dict(re.findall(r"(\w+):\s*'([\w.]+)'", block))


def _codes_in_python() -> set[str]:
    pattern = r'PresetValidationError\(\s*[^()]*?,\s*"(\w+)"'
    codes = set(re.findall(pattern, preset_store_src()))
    codes |= set(re.findall(r'"code":\s*"(\w+)"', VIEWS))
    return codes


def preset_store_src() -> str:
    return Path(preset_store.__file__).read_text(encoding="utf-8")


def test_every_server_code_has_a_key() -> None:
    table = _table()
    missing = _codes_in_python() - set(table)
    assert not missing, f"server codes without an i18n mapping: {missing}"


@pytest.mark.parametrize("locale", LOCALES)
def test_every_mapped_key_exists_in_every_locale(locale: str) -> None:
    data = json.loads((WWW / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))
    for key in set(_table().values()):
        node = data
        for part in key.split("."):
            node = node[part]
        assert isinstance(node, str) and node


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"name": ""}, "name_required"),
        ({"name": "x" * 500}, "name_too_long"),
        ({"name": "a", "rounds": "abc"}, "invalid_number"),
        ({"name": "a", "id": "nope"}, "unknown_id"),
    ],
)
def test_store_errors_carry_a_code(tmp_path, payload, code) -> None:
    import asyncio

    from tests.test_saved_presets_433 import _store

    store = _store(tmp_path)
    with pytest.raises(PresetValidationError) as exc:
        asyncio.run(store.save(payload))
    assert exc.value.code == code


def test_view_returns_code_next_to_message() -> None:
    body = VIEWS.split("async def preset_save_view")[1].split("async def ")[0]
    assert '"code": err.code' in body
    assert '"code": "invalid_json"' in body


def test_admin_never_shows_raw_error_text() -> None:
    body = ADMIN_JS.split("function _postPreset")[1]
    body = body.split("function _deleteCustomPreset")[0]
    assert "err.message" not in body
    assert "body.error" not in body
    assert "_presetErrorText(" in body
