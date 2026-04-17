#!/usr/bin/env python3
"""
Multi-session user journey harness.

Simulates a returning user across 4 sessions. Captures the full memory
data flow at every transition:
  - What Tier 1 loaded at session start
  - The raw transcript for each session
  - What distillation wrote at session end
  - What users.known_facts looked like after each distillation

Output: a single markdown report that makes it possible to trace any
surface-level weirdness back to exactly where the signal was lost (or
preserved) in the pipeline.

Usage:
  cd backend && python3 scripts/user_journey_harness.py

Creates a dedicated test user on first run and wipes its state so runs
are reproducible. The user is NOT the mock-closet user — cold start means
no closet data, no style_dna, nothing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import uuid
from datetime import datetime
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

from controller.mira_controller import MiraController  # noqa: E402
from services.memory.distillation_service import distill_session_async  # noqa: E402
from services.storage.closet_db import ClosetDatabase  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(message)s")
logging.getLogger("controller").setLevel(logging.WARNING)

# Deterministic UUID so successive runs target the same test account.
# Derived from the string "journey-harness-user-v1" so it's stable and
# obviously-not-a-real-user.
JOURNEY_USER_ID = str(uuid.UUID("a0b1c2d3-e4f5-6789-abcd-ef0123456789"))
JOURNEY_USER_EMAIL = "journey-harness@test.local"


def _wipe_user(db: ClosetDatabase, user_id: str) -> None:
    """Wipe everything about the test user so sessions run clean.

    We only touch rows owned by this user_id. Existing users are untouched.
    """
    with db.get_connection() as conn:
        cursor = conn.cursor()
        # Order matters — children first, users row last.
        for table in (
            "conversational_entries",
            "raw_session_logs",
            "distilled_sessions",
            "closet_items",
            "user_style_dna",
            "user_memories",
        ):
            try:
                cursor.execute(f"DELETE FROM {table} WHERE user_id = %s", (user_id,))
            except Exception:
                pass
        cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))


def _ensure_user(db: ClosetDatabase, user_id: str, email: str) -> None:
    """Create the test user with a minimal row. Cold start = no style_dna,
    no closet, nothing. The name column is NOT-NULL so we seed a
    placeholder that distillation will overwrite via known_facts, not
    via the name column (they're separate paths)."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO users (user_id, email, name, created_at)
            VALUES (%s, %s, %s, NOW())
            ON CONFLICT (user_id) DO NOTHING
            """,
            (user_id, email, "Journey Test"),
        )


def _fetch_tier1_snapshot(tier1: dict | None) -> dict:
    """Extract the fields the report cares about, in a stable order."""
    tier1 = tier1 or {}
    return {
        "known_facts": tier1.get("known_facts") or {},
        "wardrobe_knowledge_count": len(tier1.get("wardrobe_knowledge") or []),
        "wardrobe_knowledge_sample": (tier1.get("wardrobe_knowledge") or [])[:5],
        "recent_sessions_count": len(tier1.get("recent_sessions") or []),
        "recent_sessions": [
            {
                "occasion": s.get("occasion"),
                "items_worn": s.get("items_worn"),
                "outcome": s.get("outcome"),
                "preference_facts": s.get("preference_facts"),
                "life_facts": s.get("life_facts"),
                "what_worked": s.get("what_worked"),
            }
            for s in (tier1.get("recent_sessions") or [])
        ],
        "aesthetic_fingerprint": tier1.get("aesthetic_fingerprint") or {},
    }


def _fetch_distilled(db: ClosetDatabase, session_id: str) -> dict | None:
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT occasion, items_worn, decisions_made, outcome,
                   taste_signals, preference_facts, life_facts, what_worked,
                   turn_count, distilled_at
            FROM distilled_sessions WHERE session_id = %s
            """,
            (session_id,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return dict(row)


def _fetch_known_facts(db: ClosetDatabase, user_id: str) -> dict:
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT known_facts FROM users WHERE user_id = %s", (user_id,))
        row = cursor.fetchone()
        if row is None:
            return {}
        kf = row.get("known_facts")
        return kf if isinstance(kf, dict) else {}


# ---------------------------------------------------------------------------
# The 4-session journey. Turns are scripted, Eura responds live.
# ---------------------------------------------------------------------------

JOURNEY = [
    {
        "label": "Session 1 — cold start, weekday morning",
        "description": (
            "Brand new user. No closet, no style_dna, no prior sessions. "
            "Introduces themselves naturally, mentions occupation, gets a "
            "first read. Should capture: identity (name, occupation), "
            "conversational wardrobe mentions, first session's occasion."
        ),
        "turns": [
            "hey, I'm Marcus",
            "I'm a software engineer, just trying to figure out what to wear to work",
            "I have a navy blazer and some chinos I was thinking about",
            "what do you think — does that work for a regular day in the office?",
            "yeah I hate skinny jeans by the way, never wear them",
        ],
    },
    {
        "label": "Session 2 — next morning, casual weekend",
        "description": (
            "Same user returns the next day. Different occasion — casual "
            "weekend plans. Validates: Tier 1 loads Session 1's "
            "distillation, Eura knows the name 'Marcus', references navy "
            "blazer / chinos / skinny-jeans preference without being asked."
        ),
        "turns": [
            "morning",
            "meeting a friend for brunch, nothing fancy",
            "the chinos from yesterday still clean, what else would work",
            "are the skinny jeans an option here?",
        ],
    },
    {
        "label": "Session 3 — a week later, specific event planning",
        "description": (
            "User returns with an upcoming event. Validates: Tier 1 now "
            "loads 3 sessions of continuity, Eura has a style arc sense "
            "(mostly smart casual + casual weekend), captures life_facts "
            "('sister's wedding next month'), episodic recall via Tier 2 "
            "if referenced."
        ),
        "turns": [
            "hey, been a week",
            "my sister's wedding is next month, I need to start thinking about it",
            "it's a spring afternoon ceremony, kind of cocktail",
            "what did I wear for that interview again",
            "yeah I want something like that but spring-y",
        ],
    },
    {
        "label": "Session 4 — returning with pushback, preference persistence",
        "description": (
            "User comes back, explicitly invokes a preference stated before. "
            "Validates: preference_facts from prior distillations actually "
            "land in the prompt, Eura respects 'I don't like skinny jeans' "
            "without being told again, identity still intact."
        ),
        "turns": [
            "need a fit for a date tonight",
            "something that feels like me but a little sharper",
            "don't suggest skinny jeans, I already told you",
            "what about that navy blazer situation again",
        ],
    },
]


async def _run_session(
    db: ClosetDatabase,
    user_id: str,
    session_spec: dict,
) -> dict:
    controller = MiraController(user_id=user_id, modality="voice")
    controller.init_fsm()

    # Pre-load Tier 1 so we can snapshot what she knows at session start.
    await controller._ensure_tier1_loaded()
    tier1_start = _fetch_tier1_snapshot(controller._tier1_memory)

    transcript = []
    for user_text in session_spec["turns"]:
        result = await controller.process_user_request(user_text, return_full_result=True)
        response_text = (
            result.get("response", "") if isinstance(result, dict) else str(result)
        )
        data_summary = None
        if isinstance(result, dict) and result.get("data"):
            d = result["data"]
            if isinstance(d, dict):
                if "score" in d and "items" in d:
                    data_summary = f"rating score={d.get('score')}"
                elif "items" in d:
                    data_summary = f"outfit with {len(d.get('items') or [])} items"
        transcript.append({
            "user": user_text,
            "eura": response_text,
            "data": data_summary,
            "fsm": controller.get_fsm_state(),
        })

    # End session → drain pending bg tasks, then distill synchronously so
    # the report captures a complete pipeline state. on_session_end_async
    # guarantees log writes finish before distillation reads raw_session_logs.
    session_id = controller.state.session_id
    await controller.on_session_end_async()

    distilled = _fetch_distilled(db, session_id)
    known_facts_after = _fetch_known_facts(db, user_id)

    return {
        "label": session_spec["label"],
        "description": session_spec["description"],
        "session_id": session_id,
        "tier1_at_start": tier1_start,
        "transcript": transcript,
        "distilled": distilled,
        "known_facts_after": known_facts_after,
    }


# ---------------------------------------------------------------------------
# Report writer
# ---------------------------------------------------------------------------


def _json_block(obj) -> str:
    return "```json\n" + json.dumps(obj, indent=2, default=str) + "\n```"


def _write_report(results: list[dict]) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports_dir = _backend_root / "reports" / "coaching"
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"{stamp}_user_journey.md"

    lines = []
    lines.append("# Multi-Session User Journey — Full Data Flow\n")
    lines.append(f"Run: {datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"User: `{JOURNEY_USER_ID}` (fresh cold-start test user, wiped before run)")
    lines.append("")
    lines.append(
        "Each session shows four things: what Tier 1 loaded at session start, "
        "the transcript, what distillation wrote at session end, and the "
        "accumulated `users.known_facts` after that session. Trace a surface "
        "issue in the transcript back through the layers below."
    )
    lines.append("")

    for r in results:
        lines.append(f"---\n\n## {r['label']}\n")
        lines.append(f"*{r['description']}*\n")

        lines.append(f"**Session ID:** `{r['session_id']}`\n")

        lines.append("### Tier 1 loaded at session start\n")
        lines.append(_json_block(r["tier1_at_start"]))
        lines.append("")

        lines.append("### Transcript\n")
        lines.append("| Turn | USER | EURA | FSM | Data |")
        lines.append("|---|---|---|---|---|")
        for i, t in enumerate(r["transcript"], 1):
            user_txt = t["user"].replace("|", "\\|")
            eura_txt = (t["eura"] or "").replace("|", "\\|").replace("\n", " ")
            if len(eura_txt) > 400:
                eura_txt = eura_txt[:400] + "…"
            data_txt = t.get("data") or ""
            lines.append(f"| {i} | {user_txt} | {eura_txt} | {t['fsm']} | {data_txt} |")
        lines.append("")

        lines.append("### Distillation wrote at session end\n")
        if r["distilled"] is None:
            lines.append("_(no distilled_session row — distillation may have failed)_\n")
        else:
            lines.append(_json_block(r["distilled"]))
        lines.append("")

        lines.append("### `users.known_facts` after this session\n")
        lines.append(_json_block(r["known_facts_after"]))
        lines.append("")

    path.write_text("\n".join(lines))
    return path


async def main() -> int:
    db = ClosetDatabase()

    print(f"Wiping test user {JOURNEY_USER_ID}...")
    _wipe_user(db, JOURNEY_USER_ID)
    _ensure_user(db, JOURNEY_USER_ID, JOURNEY_USER_EMAIL)

    results = []
    for i, session_spec in enumerate(JOURNEY, 1):
        print(f"\n[{i}/{len(JOURNEY)}] {session_spec['label']}")
        result = await _run_session(db, JOURNEY_USER_ID, session_spec)
        for j, t in enumerate(result["transcript"], 1):
            print(f"    T{j}  USER: {t['user']}")
            print(f"         EURA: {t['eura'][:120]}")
        if result["distilled"]:
            print(
                f"    distilled: occasion={result['distilled'].get('occasion')}, "
                f"prefs={result['distilled'].get('preference_facts')}, "
                f"life={result['distilled'].get('life_facts')}"
            )
        print(f"    known_facts now: {result['known_facts_after']}")
        results.append(result)

    report_path = _write_report(results)
    print(f"\n📝 Report: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
