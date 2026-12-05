"""The modern CI leg must not lag Home Assistant by more than one release (#1325).

#740 removed a ``homeassistant<2026.3`` cap that froze the suite for seven
months. #1325 is the same failure with a different cause: the unpinned
``pytest-homeassistant-custom-component`` was discontinued upstream after
0.13.375, so the modern leg quietly stayed on 2026.10.4 while users ran
2026.12 - and nothing turned red.

The harness pins one exact ``homeassistant`` release, so "unpinned" only
follows core as long as somebody publishes the harness. This test closes that
gap from the other side: it asks PyPI for the newest stable Home Assistant and
fails when the version the job actually resolved is more than one release
(one ``YYYY.M`` series) behind.

Scope and failure modes:

* Only the modern leg is checked. The floor leg is *supposed* to lag; it is
  recognised by its harness (``pytest-homeassistant-custom-component``).
* PyPI being unreachable is not a regression in this repo: the check is
  skipped, never failed.
* One release of slack, because the harness is published a few days after
  core and a PR opened in that window must not go red.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys

import pytest

from tests import ha_harness

_STABLE = re.compile(r"^(\d{4})\.(\d{1,2})\.(\d+)$")
_PYPI = "https://pypi.org/pypi/homeassistant/json"

#: Releases the modern leg may trail the newest stable by.
MAX_RELEASES_BEHIND = 1


def _series(version: str) -> tuple[int, int] | None:
    match = _STABLE.match(version)
    return (int(match.group(1)), int(match.group(2))) if match else None


def releases_behind(installed: str, stable_versions: list[str]) -> int:
    """How many release series ``installed`` trails the newest stable by.

    Series are ``YYYY.M`` pairs that actually appear in ``stable_versions``,
    so a month core skipped does not count as a release.
    """
    known = sorted({s for v in stable_versions if (s := _series(v)) is not None})
    mine = _series(installed)
    assert mine is not None, f"unparseable Home Assistant version {installed!r}"
    newer = [s for s in known if s > mine]
    return len(newer)


_FETCH = (
    "import json, sys, urllib.request;"
    "print(json.dumps(json.load(urllib.request.urlopen(sys.argv[1], timeout=15))))"
)


def _fetch_stable_versions() -> list[str]:
    # A subprocess, because the HA harness disables sockets and DNS inside the
    # test process (pytest-socket); the guard must really reach PyPI.
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _FETCH, _PYPI],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout
    data = json.loads(out)
    return [
        version
        for version, files in data["releases"].items()
        if _STABLE.match(version) and files and not all(f.get("yanked") for f in files)
    ]


# -- the arithmetic, offline -------------------------------------------------


def test_current_series_is_zero_behind() -> None:
    versions = ["2026.10.4", "2026.11.0", "2026.12.0", "2026.12.1"]
    assert releases_behind("2026.12.0", versions) == 0
    assert releases_behind("2026.12.1", versions) == 0


def test_a_patch_release_of_the_previous_series_is_one_behind() -> None:
    versions = ["2026.11.0", "2026.11.3", "2026.12.0"]
    assert releases_behind("2026.11.3", versions) == 1


def test_the_frozen_case_from_1325_is_two_behind() -> None:
    versions = ["2026.10.4", "2026.11.0", "2026.12.0"]
    assert releases_behind("2026.10.4", versions) == 2
    assert releases_behind("2026.10.4", versions) > MAX_RELEASES_BEHIND


def test_year_boundary_counts_as_one_release() -> None:
    versions = ["2026.12.0", "2027.1.0"]
    assert releases_behind("2026.12.0", versions) == 1


def test_prereleases_and_months_core_skipped_are_ignored() -> None:
    versions = ["2026.11.0", "2026.12.0b3", "2026.12.0.dev1", "2027.1.0"]
    # 2026.12 never shipped a stable: only 2027.1 is newer.
    assert releases_behind("2026.11.0", versions) == 1


# -- the guard itself --------------------------------------------------------


def test_the_modern_leg_follows_home_assistant_stable() -> None:
    """Fails when the resolved Home Assistant is >1 release behind PyPI."""
    if ha_harness.HARNESS != "pytest_homeassistant":
        # No harness (base run) or the floor leg, which lags on purpose.
        return
    from homeassistant.const import __version__ as installed  # noqa: PLC0415

    try:
        stable = _fetch_stable_versions()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as err:
        pytest.skip(f"PyPI unreachable, lag guard not evaluated: {err}")

    behind = releases_behind(installed.split("+")[0], stable)
    assert behind <= MAX_RELEASES_BEHIND, (
        f"The modern leg runs Home Assistant {installed}, {behind} releases "
        f"behind the newest stable on PyPI. requirements_test.txt must follow "
        f"core (#740, #1325): check that `pytest-homeassistant` is still "
        f"published and unpinned."
    )
