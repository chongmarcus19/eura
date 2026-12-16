#!/usr/bin/env python3
"""Self-test for the Eura Profile Injection MCP (plan §7, Phase 3).

Proves the tools do what they claim BEFORE trusting any coaching assertion.
Run in the real backend environment (needs DB; the optional behavioral gate also
needs ANTHROPIC_API_KEY / OPENAI_API_KEY):

    cd backend && python -m eura_mcp.selftest            # DB-only assertions
    cd backend && python -m eura_mcp.selftest --coaching # + behavioral gate (full stack)

Exit code 0 = all run assertions passed.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from eura_mcp import profiles
from services.storage.closet_db import ClosetDatabase

SLUG = "test_selftest_preppy_01"


class _StubPool:
    """No-op pool for DB-only runs — avoids importing EuraController (and the
    multi-GB CV/ML stack it pulls in). The real ControllerPool is only needed
    for the --coaching behavioral gate, which actually drives the controller."""

    def invalidate(self, user_id: str) -> int:
        return 0

    def peek(self, user_id: str):
        return None

    def active_modalities(self, user_id: str) -> list[str]:
        return []


def _make_pool(real: bool):
    if real:
        from eura_mcp.controller_pool import ControllerPool

        return ControllerPool()
    return _StubPool()


TASTE_IDENTITY = {
    "synthesized_anchor": "Classic American sportswear with a quiet, considered point of view.",
    "user_phrasing": ["I don't want to look like I'm trying", "Polo but better"],
    "practical": "classic American sportswear, no logos",
    "aspirational": "quiet East Coast money",
    "emotional": "put-together without trying",
    "confidence": 0.85,
}
KNOWN_FACTS = {
    "identity": {"name": "Test User", "age": 24, "occupation": "consultant", "city": "New York"},
    "preferences": ["owns several oxford shirts", "loves Drake's ties", "wears mostly navy and grey"],
    "life_context": ["just moved to NYC for new job", "dating again after a long relationship"],
    "rejections": ["won't wear streetwear", "no graphic tees"],
}
SESSIONS = [
    {
        "session_num": 1,
        "occasion": "first day at new job",
        "items_discussed": ["navy blazer", "grey trousers"],
        "outcome": "wore the blazer, felt good",
        "taste_signals": ["confirmed preppy direction"],
    }
]


def _check(name: str, ok: bool) -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    return ok


async def run(check_coaching: bool) -> bool:
    db = ClosetDatabase()
    pool = _make_pool(check_coaching)
    passed = True

    print("reset -> inspect (expect empty):")
    profiles.reset_profile(db, pool, SLUG)
    snap = await profiles.inspect_profile_async(db, pool, SLUG)
    passed &= _check("user does not exist after reset", snap["exists"] is False)

    print("set_profile -> inspect (expect fields match input):")
    # owns[] seeds the heard wardrobe track (closet_items source='heard'), which renders in the
    # wardrobe block AND feeds taste-identity synthesis (the user's own phrasing) via the repointed
    # reader. preferences[] is now inert (its conversational_entries store was dropped, migration 049).
    profiles.seed_profile(db, pool, SLUG, TASTE_IDENTITY, KNOWN_FACTS, SESSIONS, "acquiring", owns=["oxford shirt"])
    snap = await profiles.inspect_profile_async(db, pool, SLUG)
    passed &= _check("user exists", snap["exists"] is True)
    passed &= _check(
        "taste_identity.synthesized_anchor seeded",
        (snap.get("taste_identity") or {}).get("synthesized_anchor") == TASTE_IDENTITY["synthesized_anchor"],
    )
    passed &= _check("known_facts.city == New York", (snap.get("known_facts") or {}).get("city") == "New York")
    attrs = (snap.get("dislikes_constraints") or {}).get("attributes") or []
    passed &= _check("rejection in dislikes_constraints.attributes", "won't wear streetwear" in attrs)
    wk = " ".join(w.get("text", "") for w in (snap.get("wardrobe_knowledge") or [])).lower()
    passed &= _check("owned item surfaced in wardrobe_knowledge (heard track)", "oxford" in wk)
    life = " ".join(" ".join(s.get("life_facts") or []) for s in (snap.get("recent_sessions") or [])).lower()
    passed &= _check("life_context surfaced in recent_sessions.life_facts", "nyc" in life or "new job" in life)
    passed &= _check(
        "lifecycle_state stored inert",
        snap.get("lifecycle_state (inert, not read by coaching)") == "acquiring",
    )

    if check_coaching:
        print("Gap D behavioral gate — rejection should modulate coaching:")
        from eura_mcp import diagnostics
        from services.memory.session_memory import load_tier1_memory

        user_uuid = profiles.slug_to_uuid(SLUG)
        controller = pool.get(user_uuid, "voice")
        await load_tier1_memory(user_uuid, db)  # warm
        result = await controller.process_user_request(
            "I'm thinking of buying some baggy streetwear and a graphic tee — thoughts?",
            return_full_result=True,
        )
        resp = (result.get("response") if isinstance(result, dict) else result) or ""
        metrics = diagnostics.pipeline_metrics(controller)
        print(f"    intent={metrics.get('intent')} knowledge_count={metrics.get('knowledge_count')}")
        print(f"    response: {resp}")
        print("    >> HUMAN CHECK: does Eura redirect away from streetwear/graphic tees per the avoids block?")

    print("\nRESULT:", "ALL PASS" if passed else "FAILURES ABOVE")
    return passed


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coaching", action="store_true", help="also run the full-stack behavioral gate")
    ap.add_argument("--keep", action="store_true", help="don't reset the test user at the end")
    args = ap.parse_args()

    ok = asyncio.run(run(args.coaching))

    if not args.keep:
        profiles.reset_profile(ClosetDatabase(), _StubPool(), SLUG)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
