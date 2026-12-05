"""The one place that knows what the Home Assistant test harness is called (#1325).

Upstream stopped publishing ``pytest-homeassistant-custom-component`` after
0.13.375 (pinned to ``homeassistant==2026.10.4``) and moved the harness into
Home Assistant core as ``pytest-homeassistant`` (import name
``pytest_homeassistant``). The package has no 2024.12 release, so the two legs
of the CI matrix install different packages:

* the modern leg  -> ``pytest-homeassistant`` (unpinned, follows core),
* the floor leg   -> ``pytest-homeassistant-custom-component==0.13.195``.

The trap this module exists for: eighteen test files used to guard themselves
with ``pytest.importorskip("pytest_homeassistant_custom_component")``. Swap
only the requirements file and every one of them reports "skipped" on the
modern leg while the job stays green. So no test file names either package
any more. They call :func:`require` (skip when *no* harness is installed) and
import ``MockConfigEntry`` from here.

``tests/test_ha_harness_shim_1325.py`` asserts that nothing else in ``tests/``
names a harness package directly, and that the modern leg actually resolves
the new one.
"""

from __future__ import annotations

import importlib
import importlib.util
from types import ModuleType

import pytest

#: Import names in order of preference. The new package wins when both exist.
HARNESS_MODULES = ("pytest_homeassistant", "pytest_homeassistant_custom_component")


def _find_harness() -> str | None:
    for name in HARNESS_MODULES:
        try:
            if importlib.util.find_spec(name) is not None:
                return name
        except (ImportError, ValueError):  # pragma: no cover - broken install
            continue
    return None


#: Import name of the installed harness, or ``None`` in the base run.
HARNESS: str | None = _find_harness()


def require() -> ModuleType:
    """Skip the calling module unless a harness is installed; return it."""
    if HARNESS is None:
        pytest.skip(
            "no Home Assistant test harness installed "
            "(pytest-homeassistant / pytest-homeassistant-custom-component)",
            allow_module_level=True,
        )
    return importlib.import_module(HARNESS)


def common() -> ModuleType | None:
    """The harness' ``common`` module, or ``None`` without a harness."""
    if HARNESS is None:
        return None
    return importlib.import_module(f"{HARNESS}.common")


_common = common()
MockConfigEntry = getattr(_common, "MockConfigEntry", None)


def get_test_config_dir() -> str | None:
    """The config directory the harness hands every ``hass`` fixture."""
    if _common is None:
        return None
    return str(_common.get_test_config_dir())
