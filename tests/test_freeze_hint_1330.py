"""The Freeze hint must not claim a pause (issue #1330).

Freeze is a lockout (#300): the target cannot submit for 5 s, but their round
clock keeps running. The hint under the button once said "pauses the timer".
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_I18N = _ROOT / "custom_components" / "quizify" / "www" / "i18n"
_LOCALES = sorted(p.stem for p in _I18N.glob("??.json"))

# Words that describe a pause / stopped clock, per locale.
_PAUSE = re.compile(r"paus|pause|en pause", re.IGNORECASE)


def test_locales_found() -> None:
    assert {"en", "de", "es", "fr"} <= set(_LOCALES)


def test_freeze_hint_says_lockout_not_pause() -> None:
    for code in _LOCALES:
        hint = json.loads((_I18N / f"{code}.json").read_text("utf-8"))["powerups"][
            "freezeHint"
        ]
        assert not _PAUSE.search(hint), f"{code}: {hint!r}"
        assert "5" in hint, f"{code}: {hint!r}"


def test_powerups_py_comment_not_stale() -> None:
    src = (_ROOT / "custom_components" / "quizify" / "game" / "powerups.py").read_text()
    assert "timer pauses" not in src
