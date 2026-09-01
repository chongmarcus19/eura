"""The single Mart JSONB persistence boundary used by routes and daily builds."""

from __future__ import annotations

from typing import Any

from services.mart.harness.mart import NO_REPEAT_WINDOW

HISTORY_CAP = 50
DROPS_SHOWN_CAP = max(NO_REPEAT_WINDOW, 12)


def ledger_for_storage(mart: Any) -> dict[str, Any]:
    """Serialize a Mart while bounding append-only diagnostic/window state."""
    ledger = mart.snapshot()["ledger"]
    ledger["history"] = (ledger.get("history") or [])[-HISTORY_CAP:]
    ledger["drops_shown"] = (ledger.get("drops_shown") or [])[-DROPS_SHOWN_CAP:]
    return ledger
