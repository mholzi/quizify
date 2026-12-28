"""The host page on a phone: no extra scroll, controls and connection dot reachable."""

from __future__ import annotations

from pathlib import Path

WWW = Path(__file__).resolve().parent.parent / "custom_components" / "quizify" / "www"
CSS = (WWW / "css" / "src" / "08-responsive.css").read_text(encoding="utf-8")


def _rule(selector: str, source: str = CSS) -> str:
    start = source.index(selector + " {")
    return source[start : source.index("}", start)]


def _phone_block() -> str:
    start = CSS.index("body.surface-host {")
    start = CSS.rindex("@media (max-width: 767px)", 0, start)
    return CSS[start : CSS.index("/* ---- end recap", start)]


def test_connection_dot_sits_in_the_header_row() -> None:
    assert "position: static" in _rule(".admin-header-actions .connection-indicator")


def test_phone_host_page_has_no_extra_viewport_height_or_footer() -> None:
    block = _phone_block()
    assert "min-height: 0" in _rule(".surface-host .admin-content", block)
    assert "position: sticky" in _rule(".surface-host .admin-header", block)
    hidden = ".surface-host:has(.view.active .admin-actions) .version-badge"
    assert "display: none" in _rule(hidden, block)


def test_safe_areas_are_dropped_inside_the_home_assistant_frame() -> None:
    block = _phone_block()
    assert "safe-area-inset-bottom" in _rule("body.surface-host", block)
    assert "--host-bottom: 0px" in _rule("body.surface-host.host-embedded", block)
    for name in ("admin.js", "admin.bundle.js"):
        js = (WWW / "js" / name).read_text(encoding="utf-8")
        assert "classList.add('host-embedded')" in js
