"""The standalone scripts guests and the TV load ship without comments (#1440).

#1224 stripped comments from the generated bundles only. ``dashboard.js``,
``i18n.js``, ``utils.js``, ``icons.js``, ``sw-update.js``, ``pack-submit.js``
and the launcher's ``tokens.css`` are loaded as they are, so every comment went
to every phone and the TV. aiohttp serves ``<file>.gz`` in place of ``<file>``,
so the sibling is what carries the stripped bytes; the source keeps its
comments.
"""

from __future__ import annotations

import gzip
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "scripts"))

import asset_gzip as ag  # noqa: E402
from strip_comments import js_tokens, strip_css, strip_js  # noqa: E402

_JS_TARGETS = sorted(r for r in ag.STRIPPED_TARGETS if r.endswith(".js"))


def test_the_expected_standalone_assets_are_stripped() -> None:
    expected = {
        "js/dashboard.js",
        "js/pack-submit.js",
        "js/i18n.js",
        "js/utils.js",
        "js/icons.js",
        "js/sw-update.js",
        "css/tokens.css",
    }
    assert set(ag.STRIPPED_TARGETS) == expected
    assert set(ag.STRIPPED_TARGETS) <= set(ag.GZIP_TARGETS)


@pytest.mark.parametrize("rel", sorted(ag.STRIPPED_TARGETS))
def test_the_sibling_is_the_source_minus_its_comments(rel: str) -> None:
    source = ag.WWW / rel
    served = gzip.decompress(ag.gzip_path(source).read_bytes()).decode("utf-8")
    text = source.read_text("utf-8")
    stripper = strip_css if rel.endswith(".css") else strip_js
    assert served == stripper(text)
    assert len(served) < len(text), f"{rel} has no comments to strip any more"
    # The file on disk is untouched: a client without gzip still gets it as written.
    assert served != text


@pytest.mark.parametrize("rel", _JS_TARGETS)
def test_stripping_removes_comments_and_nothing_else(rel: str) -> None:
    text = (ag.WWW / rel).read_text("utf-8")
    assert js_tokens(strip_js(text)) == js_tokens(text)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("rel", _JS_TARGETS)
def test_the_stripped_script_still_parses(rel: str, tmp_path: Path) -> None:
    served = gzip.decompress(ag.gzip_path(ag.WWW / rel).read_bytes())
    target = tmp_path / "served.js"
    target.write_bytes(served)
    subprocess.run(["node", "--check", str(target)], check=True, capture_output=True)


def test_tokens_css_has_a_gzip_sibling_now() -> None:
    assert "css/tokens.css" in ag.GZIP_TARGETS
    assert ag.gzip_path(ag.WWW / "css/tokens.css").is_file()
