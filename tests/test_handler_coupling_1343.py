"""Guard for #1343: the extracted server modules must not couple to the handler.

The #1124 split moved code out of ``QuizifyWebSocketHandler`` but left the
modules taking the whole handler and reaching into its private attributes.
This test counts both and fails if either number goes UP. When you move a
module onto a narrow port (``server/ports.py``), lower the budget here.
"""

from __future__ import annotations

import re
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "custom_components/quizify/server"

# ``handler._x`` private accesses in the extracted modules, and modules whose
# functions still take the whole handler. Only ever lower these.
MAX_PRIVATE_ACCESSES = 124  # was 417 before #1343 step 1, 370 before step 2, 305 before step 3
MAX_WHOLE_HANDLER_MODULES = 2  # was 13 before #1343 step 1, 7 before step 2, 4 before step 3

_PRIVATE = re.compile(r"\bhandler\._\w+")
_WHOLE = re.compile(r"(?<![\w])handler:\s*QuizifyWebSocketHandler")


def measure() -> tuple[int, list[str]]:
    """Return (private access count, modules taking the whole handler)."""
    private = 0
    whole: list[str] = []
    for path in sorted(SERVER.glob("*.py")):
        if path.name == "websocket.py":
            continue
        text = path.read_text(encoding="utf-8")
        private += len(_PRIVATE.findall(text))
        if _WHOLE.search(text):
            whole.append(path.name)
    return private, whole


def test_private_handler_accesses_only_go_down() -> None:
    private, _ = measure()
    assert private <= MAX_PRIVATE_ACCESSES, (
        f"{private} `handler._x` accesses (budget {MAX_PRIVATE_ACCESSES}); "
        "use a narrow port from server/ports.py instead"
    )


def test_whole_handler_modules_only_go_down() -> None:
    _, whole = measure()
    assert len(whole) <= MAX_WHOLE_HANDLER_MODULES, (
        f"{len(whole)} modules take the whole handler "
        f"(budget {MAX_WHOLE_HANDLER_MODULES}): {whole}"
    )
