"""B3 — memory-WRITE path check (live integration).

Exercises the REAL moat-write path end-to-end:
    coaching turns -> extraction -> raw_session_logs -> session-end distillation
    -> merge into users.known_facts

`known_facts` is written ONLY at session-end distillation (distillation_service.py),
NOT mid-session — so we drive a few turns, then call the SYNCHRONOUS distill entry
point (`MiraController.on_session_end_async`, which drains the extraction bg-tasks
into raw_session_logs BEFORE distilling) and inspect the written users.known_facts
row. A mid-session known_facts diff is empty by design and is intentionally NOT
asserted. A green test means the write path actually produced facts — not that an
in-session slice was empty.

LIVE: loads the controller stack (torch/FashionCLIP) and makes OpenAI + Anthropic
calls against the real DB, using an isolated `test_`-prefixed user wiped on
teardown. Opt-in only so it never runs (or burns tokens) in the default suite:

    EURA_RUN_LIVE_TESTS=1 backend/.venv311/bin/python -m pytest \
        tests/knowledge_layer/test_b3_memory_write.py -v -s

Cross-session compounding (separate sessions) is out of scope — that needs the
deferred end_session/new-session harness controls.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

pytestmark = pytest.mark.skipif(
    os.getenv("EURA_RUN_LIVE_TESTS") != "1",
    reason="live integration (torch + OpenAI/Anthropic + real DB); set EURA_RUN_LIVE_TESTS=1 to run",
)

# Explicit, durable identity signals a reasonable extractor should capture.
_TURNS = [
    "Hey, quick intro — I work as a software engineer and I'm based in Chicago.",
    "Style-wise I basically live in all black, and I've got black chelsea boots I wear constantly.",
    "I'm pretty tall, around 6 foot 3, so I'm always fighting not to look lanky.",
]


async def _drive_and_distill(pool, user_uuid: str) -> None:
    """Drive the turns through the real controller, then distill synchronously.

    on_session_end_async drains the pending extraction bg-tasks (the raw_session_logs
    writes) before distillation reads them — without that drain the final turns are
    absent and identity facts silently go missing.
    """
    controller = pool.get(user_uuid, "text")
    for turn in _TURNS:
        await controller.process_user_request(turn, return_full_result=True)
    await controller.on_session_end_async()


def test_memory_write_path():
    from dotenv import load_dotenv

    load_dotenv(_BACKEND / ".env")

    from eura_mcp.controller_pool import ControllerPool
    from eura_mcp.profiles import reset_profile, seed_profile, slug_to_uuid
    from services.storage.closet_db import ClosetDatabase

    slug = f"test_b3_memwrite_{uuid.uuid4().hex[:8]}"
    db = ClosetDatabase()
    pool = ControllerPool()
    user_uuid = slug_to_uuid(slug)

    try:
        # Clean, empty-known_facts baseline (reset wipes, seed recreates the bare row).
        reset_profile(db, pool, slug)
        seed_profile(db, pool, slug, taste_identity=None, known_facts=None)
        before = (db.get_user(user_uuid) or {}).get("known_facts") or {}

        asyncio.run(_drive_and_distill(pool, user_uuid))

        after = (db.get_user(user_uuid) or {}).get("known_facts") or {}
        print(f"\n[B3] known_facts before: {before}")
        print(f"[B3] known_facts after:  {after}")

        assert isinstance(after, dict), f"known_facts is not a dict: {after!r}"
        assert after, (
            "known_facts EMPTY after session-end distillation — the moat-write path "
            "(extraction -> raw_session_logs -> distill -> known_facts) produced nothing "
            "for explicit identity signals. Do not assume the Taste Ledger write works."
        )
        assert after != before, "known_facts unchanged across the session"
    finally:
        # Wipe the isolated test user regardless of outcome.
        reset_profile(db, pool, slug)
