"""Regression guard for board #319 item 1 — the compatibility-graph read stays out of
the fashion-question handler. Pure source assertion (no DB).

The services.compatibility ENGINE module is intentionally left intact (it has its own
guard in test_closet_routes.py); this only asserts chat_handlers no longer READS it,
which is what caused the NULL-avg crash for edge-less users.
"""

from pathlib import Path

_HANDLER = Path(__file__).resolve().parent.parent / "controller" / "handlers" / "chat_handlers.py"


def test_chat_handlers_does_not_read_the_compatibility_graph():
    src = _HANDLER.read_text(encoding="utf-8")
    assert "get_connectivity_stats" not in src
    assert "get_orphan_items" not in src
    assert "services.compatibility" not in src
    # The injected prompt lines are gone too.
    assert "Average item compatibility" not in src
