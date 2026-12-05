"""One shim names the HA test harness; nobody else does (#1325).

18 test files used to guard with ``pytest.importorskip(
"pytest_homeassistant_custom_component")``. Swapping the requirement without
touching them would have skipped every HA-dependent test and stayed green, so
this file keeps that door shut.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests import ha_harness

TESTS = Path(__file__).resolve().parent
_NAMES = re.compile(r"pytest_homeassistant(_custom_component)?\b")
_ALLOWED = {"ha_harness.py", "test_ha_harness_shim_1325.py", "test_ci_ha_matrix_740.py"}


def test_no_test_file_imports_a_harness_package_directly() -> None:
    offenders = []
    for path in sorted(TESTS.glob("*.py")):
        if path.name in _ALLOWED:
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0].strip()
            if code.startswith(("import ", "from ", "pytest.importorskip")) and _NAMES.search(
                code
            ):
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert not offenders, "route these through tests/ha_harness.py:\n" + "\n".join(
        offenders
    )


def test_the_shim_prefers_the_new_package() -> None:
    assert ha_harness.HARNESS_MODULES[0] == "pytest_homeassistant"
    assert ha_harness.HARNESS_MODULES[1] == "pytest_homeassistant_custom_component"


def test_ha_dependent_tests_are_not_silently_skipped_when_ha_is_installed() -> None:
    """If Home Assistant is importable, a harness must be too.

    CI installs both together. Home Assistant without a harness is exactly the
    state that would make the 17 HA test modules skip while the job is green.
    """
    try:
        import homeassistant  # noqa: F401, PLC0415
    except ImportError:
        return
    assert ha_harness.HARNESS is not None, (
        "homeassistant is installed but no pytest harness is: every "
        "HA-dependent test module would skip silently (#1325)"
    )
    assert ha_harness.MockConfigEntry is not None
