"""Featured-pack fallback is per language, es/fr included (#1427)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.quizify.server.context import APP_CTX_KEY  # noqa: E402
from custom_components.quizify.server.views import (  # noqa: E402
    featured_pack_view,
)


class _Bank:
    def __init__(self, packs: dict[str, dict]) -> None:
        self._packs = packs

    @property
    def categories(self) -> dict:
        return {}

    def get_pack_versions(self) -> dict:
        return {k: dict(v) for k, v in self._packs.items()}


def _featured(packs: dict[str, dict], lang: str) -> dict:
    ctx = SimpleNamespace(
        game=SimpleNamespace(question_bank=_Bank(packs)),
        analytics=None,
        question_stats=None,
    )
    request = SimpleNamespace(app={APP_CTX_KEY: ctx}, query={"lang": lang})
    resp = asyncio.run(featured_pack_view(request))  # type: ignore[arg-type]
    return json.loads(resp.body)


@pytest.mark.parametrize(
    ("lang", "default", "other", "family_text"),
    [
        ("de", "geographie", "aaa-de", "Familienfreundlich"),
        ("en", "geography", "aaa-en", "Family-friendly"),
        ("es", "geografia-es", "aaa-es", "Para toda la familia"),
        ("fr", "geographie-fr", "aaa-fr", "Pour toute la famille"),
    ],
)
def test_default_is_the_languages_geography_pack(
    lang: str, default: str, other: str, family_text: str
) -> None:
    # ``other`` loads first, so an arbitrary-first-pack fallback picks it.
    packs = {
        other: {"language": lang, "question_count": 5, "name": "Other"},
        default: {"language": lang, "question_count": 7, "name": "Geo"},
    }
    out = _featured(packs, lang)
    assert out["value"] == default
    assert out["logic"] == "default"
    assert family_text in out["meta"]
