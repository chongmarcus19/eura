#!/usr/bin/env python3
"""Eura Profile Injection MCP — local stdio server.

Four tools (V0): set_profile, send_message, inspect_state, reset. Routes through
the real MiraController; seeds synthetic `test_`-prefixed users. See
EURA_MCP_IMPLEMENTATION_PLAN.md.

Run from backend/ (so backend modules import cleanly):
    cd backend && python -m eura_mcp.server
Requires the backend's own env (.env: DB_*, ANTHROPIC_API_KEY, OPENAI_API_KEY).
`send_message` exercises the full coaching stack; the other three need only DB.
"""

from __future__ import annotations

import contextlib
import sys
import time
from pathlib import Path

# Allow `from controller...` / `from services...` when run as a module.
sys.path.insert(0, str(Path(__file__).parent.parent))

from mcp.server.fastmcp import FastMCP

# Backend imports + DB init emit model-load chatter, some of it via print() to
# stdout — which would corrupt the MCP stdio JSON-RPC stream. Redirect stdout to
# stderr for the noisy parts; FastMCP grabs the real stdout at run() time, after
# this block restores it.
with contextlib.redirect_stdout(sys.stderr):
    from eura_mcp import diagnostics
    from eura_mcp.controller_pool import ControllerPool
    from eura_mcp.profiles import (
        ProfileError,
        inspect_profile_async,
        reset_profile,
        seed_profile,
        slug_to_uuid,
    )
    from services.storage.closet_db import ClosetDatabase

    _db = ClosetDatabase()

mcp = FastMCP("eura-profile-injection")
_pool = ControllerPool()


@mcp.tool()
def set_profile(
    user_id: str,
    taste_identity: dict | None = None,
    known_facts: dict | None = None,
    sessions_summary: list[dict] | None = None,
    lifecycle_state: str | None = None,
) -> dict:
    """Seed a synthetic test user, then return the seeded state for confirmation.

    user_id: readable slug, MUST start with 'test_' (e.g. 'test_preppy_01').
    taste_identity: dict written to users.taste_identity (clean overwrite).
    known_facts: NESTED spec shape — {identity:{}, preferences:[], life_context:[], rejections:[]}.
                 Routed per the verified destination table (rejections -> dislikes_constraints, etc.).
    sessions_summary: optional list of prior-session summaries (distilled_sessions rows).
    lifecycle_state: optional INERT placeholder (no DB column yet; not read by coaching).
    """
    try:
        return seed_profile(_db, _pool, user_id, taste_identity, known_facts, sessions_summary, lifecycle_state)
    except ProfileError as e:
        return {"error": str(e)}


@mcp.tool()
async def send_message(user_id: str, text: str, modality: str = "voice") -> dict:
    """Send a turn through the real MiraController and return response + diagnostics.

    Diagnostics are reconstructed read-only (no controller edits):
    response, latency_ms, intent, knowledge_count, and a state_diff (FSM + known_facts).
    `knowledge_fired` (per-entry list) is not surfaced in V0 — only the count.
    """
    try:
        slug = user_id
        from eura_mcp.profiles import require_test_slug

        require_test_slug(slug)
    except ProfileError as e:
        return {"error": str(e)}

    user_uuid = slug_to_uuid(user_id)
    from services.memory.session_memory import load_tier1_memory

    # The coaching turn can print to stdout; keep it off the MCP protocol stream.
    with contextlib.redirect_stdout(sys.stderr):
        controller = _pool.get(user_uuid, modality)
        before_mem = await load_tier1_memory(user_uuid, _db)
        before_fsm = diagnostics.fsm_state(controller)

        t0 = time.monotonic()
        result = await controller.process_user_request(text, return_full_result=True)
        latency_ms = round((time.monotonic() - t0) * 1000)

        after_mem = await load_tier1_memory(user_uuid, _db)
        after_fsm = diagnostics.fsm_state(controller)
        metrics = diagnostics.pipeline_metrics(controller)

    response = result.get("response") if isinstance(result, dict) else result

    return {
        "user_id": user_id,
        "modality": modality,
        "response": response,
        "latency_ms": latency_ms,
        "intent": metrics.get("intent"),
        "knowledge_count": metrics.get("knowledge_count"),
        "enrichment_available": metrics.get("enrichment_available"),
        "state_diff": {
            "fsm": {"from": before_fsm, "to": after_fsm},
            "known_facts_changed": diagnostics.known_facts_diff(before_mem, after_mem),
            "sessions_added": diagnostics.session_count_delta(before_mem, after_mem),
        },
    }


@mcp.tool()
async def inspect_state(user_id: str) -> dict:
    """Return the Tier-1 memory snapshot + dislikes + live FSM state for a test user."""
    try:
        return await inspect_profile_async(_db, _pool, user_id)
    except ProfileError as e:
        return {"error": str(e)}


@mcp.tool()
def reset(user_id: str) -> dict:
    """Wipe a test user back to empty state (clears DB rows + invalidates controllers)."""
    try:
        return reset_profile(_db, _pool, user_id)
    except ProfileError as e:
        return {"error": str(e)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
