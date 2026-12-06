"""A pack whose content changes must carry a higher version.

``test_pack_version_sources_agree.py`` checks that the pack file and
``questions/versions.json`` state the same number. It cannot tell whether that
number moved: a PR that edits questions and leaves both at the old version is
consistent, green, and wrong. Installations that already have the pack never
learn the content changed.

Until now only the nightly release-candidate cut compared packs against the
last tag, so the miss surfaced at 02:00, days after the PR merged. On
2026-12-06 the v1.30.0-RC2 cut stopped on ``tech-en``/``technik-de``: #1372
fixed a fun fact without a bump, and #1393 had to repair it mid-cut.

This test applies the same rule at PR time. Every pack file that differs from
the merge base with ``origin/main`` must state a strictly higher ``version``
than it had there, and ``versions.json`` must hold that same new number. New
packs and deleted packs are not compared.

Without ``origin/main`` (a shallow clone, or no git) the test skips locally.
In CI it fails instead, so the guard cannot rot behind a silent skip; the
pytest job checks out with full history for this reason.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
QUESTIONS_REL = "custom_components/quizify/questions/"
VERSIONS_REL = QUESTIONS_REL + "versions.json"
BASE_REF = os.environ.get("QUIZIFY_PACK_VERSION_BASE", "origin/main")


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _merge_base() -> str:
    try:
        return _git("merge-base", "HEAD", BASE_REF).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        reason = f"cannot find the merge base with {BASE_REF}: {exc}"
        if os.environ.get("CI"):
            pytest.fail(reason + " (CI must check out with fetch-depth: 0)")
        pytest.skip(reason)


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in str(version).split("."))


def _changed_packs(base: str) -> list[str]:
    """Pack slugs modified (not added, not deleted) between base and the work tree."""
    out = _git("diff", "--name-only", "--diff-filter=M", base, "--", QUESTIONS_REL)
    slugs = []
    for path in out.split():
        name = Path(path)
        if name.parent.as_posix() + "/" != QUESTIONS_REL or name.suffix != ".json":
            continue
        if name.name == "versions.json":
            continue
        slugs.append(name.stem)
    return sorted(slugs)


def test_version_key_orders_numerically() -> None:
    """``1.10`` is newer than ``1.9``; a string compare would say otherwise."""
    assert _version_key("1.10") > _version_key("1.9")
    assert _version_key("2.0") > _version_key("1.3")
    assert _version_key("1.3") == _version_key("1.3")


def test_changed_packs_carry_a_higher_version() -> None:
    base = _merge_base()
    catalogue = json.loads((REPO / VERSIONS_REL).read_text(encoding="utf-8"))
    problems = []
    for slug in _changed_packs(base):
        rel = f"{QUESTIONS_REL}{slug}.json"
        old = json.loads(_git("show", f"{base}:{rel}")).get("version", "1.0")
        new = json.loads((REPO / rel).read_text(encoding="utf-8")).get("version", "1.0")
        if _version_key(new) <= _version_key(old):
            problems.append(
                f"{slug}: content changed but version stays {new!r} "
                f"(was {old!r} on {BASE_REF}); bump the pack file and versions.json"
            )
        elif catalogue.get(slug) != new:
            problems.append(
                f"{slug}: pack file bumped to {new!r} but versions.json "
                f"says {catalogue.get(slug)!r}"
            )
    assert not problems, "\n".join(problems)
