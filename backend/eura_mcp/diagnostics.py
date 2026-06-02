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


def reset_enrichment_routing() -> None:
    """Clear last-turn enrichment routing metrics before a turn, so a stale value
    from a prior turn can't be misread if this turn never fires enrichment."""
    try:
        from services.fashion import web_enrichment as we

        we.LAST_ENRICHMENT_METRICS.clear()
    except Exception:
        pass


def enrichment_routing() -> dict:
    """Last-turn web-enrichment routing signal, read-only from
    web_enrichment.LAST_ENRICHMENT_METRICS. `drop_reason` is the key field:
      None              -> enriched (or about to inject; see enrichment_injected)
      "flag_off"        -> EURA_WEB_ENRICHMENT_ENABLED / TAVILY_API_KEY gate closed
      "no_candidate"    -> no entity in the turn at all
      "curated_covered" -> entity present but the curated corpus already covers it
      "tavily_empty"    -> triggered, but Tavily returned nothing usable
      "tavily_exception"-> triggered, but the search call raised
    Empty dict if no enrichment ran in this process yet."""
    try:
        from services.fashion import web_enrichment as we

        m = we.LAST_ENRICHMENT_METRICS or {}
        return {
            "drop_reason": m.get("drop_reason"),
            "trigger_matched": m.get("trigger_matched"),
            "matched_entity": m.get("matched_entity"),
            "curated_covered": m.get("curated_covered"),
            "tavily_called": m.get("tavily_called"),
        }
    except Exception:
        return {}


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


# --------------------------------------------------------------------------- #
# knowledge_fired capture — which entries the selector returned this turn      #
# --------------------------------------------------------------------------- #
# The controller records only a COUNT (_pipeline_metrics["knowledge_entries"]).
# To surface *which* entries fired, we wrap the select_knowledge reference inside
# prompts.eura_coaching_system at runtime. This edits no file: the wrapper calls
# the original and returns its result unchanged, only recording a summary. stdio
# MCP is serial, so a module-global capture is safe.
_last_knowledge: dict = {"entries": None}


def _entry_summary(e):
    if not isinstance(e, dict):
        return {"value": str(e)}
    return {"type": e.get("type"), "domain": e.get("domain"), "rule": e.get("rule")}


def install_knowledge_capture() -> None:
    """Idempotently wrap eura_coaching_system.select_knowledge to record the
    entries it returns. Behavior-preserving — no edit to the high-risk file."""
    import prompts.eura_coaching_system as ecs

    if getattr(ecs.select_knowledge, "_eura_mcp_wrapped", False):
        return
    orig = ecs.select_knowledge

    def wrapper(*args, **kwargs):
        result = orig(*args, **kwargs)
        try:
            _last_knowledge["entries"] = [_entry_summary(e) for e in (result or [])]
        except Exception:
            _last_knowledge["entries"] = None
        return result

    wrapper._eura_mcp_wrapped = True
    ecs.select_knowledge = wrapper


def take_knowledge_fired():
    """Return and clear the entries captured during the most recent turn."""
    entries = _last_knowledge.get("entries")
    _last_knowledge["entries"] = None
    return entries
