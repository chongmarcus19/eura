"""Read-only diagnostics extracted around a `process_user_request` turn.

Everything here reads existing state — no edits to `mira_controller.py`. Verified
reachable (see EURA_MCP_IMPLEMENTATION_PLAN.md §2 Gap A):
  - intent           -> controller._pipeline_metrics["intent"]   (set at :640)
  - knowledge_count  -> controller._pipeline_metrics["knowledge_entries"]
  - fsm state        -> controller.fsm.state (enum)
  - memory diff      -> load_tier1_memory() before vs after
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any


def jsonable(value: Any) -> Any:
    """Coerce DB/enriched values (UUID, datetime, enum, RealDictRow) to JSON-safe."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    # enums (EuraState) and anything else -> their value or str
    inner = getattr(value, "value", None)
    if inner is not None and not callable(inner):
        return jsonable(inner)
    return str(value)


def fsm_state(controller) -> str | None:
    """Current FSM state as a string, or None if the FSM isn't initialized."""
    fsm = getattr(controller, "fsm", None)
    if fsm is None or getattr(fsm, "state", None) is None:
        return None
    return jsonable(fsm.state)


def pipeline_metrics(controller) -> dict:
    """Per-turn metrics the controller already collected this turn.

    `intent` is fully populated; `knowledge_entries` is a COUNT (not the list of
    which entries fired — see plan §4). Returns {} if the attribute is absent.
    """
    metrics = getattr(controller, "_pipeline_metrics", None)
    if not isinstance(metrics, dict):
        return {}
    return {
        "intent": metrics.get("intent"),
        "knowledge_count": metrics.get("knowledge_entries"),
        "enrichment_available": metrics.get("enrichment_available"),
        "enrichment_injected": metrics.get("enrichment_injected"),
    }


def known_facts_diff(before: dict | None, after: dict | None) -> dict:
    """Keys whose value changed in users.known_facts across the turn."""
    before = (before or {}).get("known_facts") or {}
    after = (after or {}).get("known_facts") or {}
    changed: dict[str, Any] = {}
    for key in set(before) | set(after):
        if before.get(key) != after.get(key):
            changed[key] = {"from": jsonable(before.get(key)), "to": jsonable(after.get(key))}
    return changed


def session_count_delta(before: dict | None, after: dict | None) -> int:
    """How many distilled sessions appeared this turn (memory-write signal)."""
    b = len((before or {}).get("recent_sessions") or [])
    a = len((after or {}).get("recent_sessions") or [])
    return a - b
