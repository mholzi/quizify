"""#1596: a pack with exactly one question reads "1 question", not "1 questions"."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from custom_components.quizify.server import views


def test_single_question_pack_tile_reads_singular() -> None:
    pack_versions = {
        "solo": {
            "language": "en",
            "name": "Solo",
            "question_count": 1,
        },
        "many": {
            "language": "en",
            "name": "Many",
            "question_count": 2,
        },
    }

    chips = views._render_category_chips(pack_versions, "en")

    counts = re.findall(r'<span class="pack-card-count">([^<]*)</span>', chips)
    assert "1 question" in counts
    assert "1 questions" not in counts
    assert "2 questions" in counts

    featured = views._build_featured_response(
        "en",
        "solo",
        {"language": "en", "name": "Solo", "question_count": 1},
        "default",
        None,
    )
    assert featured["meta"].startswith("1 question ")
    assert "1 questions" not in featured["meta"]


_I18N = Path(views.__file__).resolve().parent.parent / "www" / "i18n"
_I18N_JS = _I18N.parent / "js" / "i18n.js"
_STUB = Path(__file__).resolve().parent / "fixtures" / "dom_stub.js"

# The ready-screen line under the pack grid and the broken-pack tile are
# painted by the admin page from the UI bundles, not by views.py.
_SCRIPT = """
require({stub});
QZ.serveI18n({i18n});
QZ.load({i18njs});
(async function () {{
    var I = window.QuizifyI18n;
    var out = {{}};
    for (var lang of ['en', 'de', 'es', 'fr', 'nl']) {{
        await I.setLanguage(lang);
        out[lang] = [1, 2].map(function (n) {{
            return [
                I.t('admin.questionsOnly', {{ questions: n, n: n }}),
                I.t('brokenPack.reason.noValidQuestions', {{ count: n }}),
            ];
        }});
    }}
    console.log(JSON.stringify(out));
}})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_admin_bundle_strings_read_singular_for_one_question() -> None:
    script = _SCRIPT.format(
        stub=json.dumps(str(_STUB)),
        i18n=json.dumps(str(_I18N)),
        i18njs=json.dumps(str(_I18N_JS)),
    )
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    out = json.loads(result.stdout.strip().splitlines()[-1])

    words = {
        "en": ("question", "questions"),
        "de": ("Frage", "Fragen"),
        "es": ("pregunta", "preguntas"),
        "fr": ("question", "questions"),
        "nl": ("vraag", "vragen"),
    }
    for lang, (one, many) in words.items():
        (line_one, broken_one), (line_two, broken_two) = out[lang]
        assert line_one == f"1 {one}"
        assert line_two == f"2 {many}"
        assert "1" not in broken_one
        assert "2" in broken_two and many in broken_two
