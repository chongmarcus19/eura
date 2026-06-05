"""Adaptive graded build-loop run (Claude Code role-plays the user).

COLD mode: seeds taste + occasion but NO owns — Eura must discover the closet by probing.
The user's closet lives in the role-player's head, not in Eura's profile.

Replay-style so one controller sees a coherent conversation each call:
  python tests/_buildloop_run.py '["turn 1", "turn 2", ...]'
A turn may be a string, OR a dict {"text": "...", "camera_result": <read>} to SHOW Eura a
scripted on-body read that turn (free text, or {score,reasoning,strengths,improvements}).
Prints USER / EURA / build_loop per turn. Re-call with the growing list to advance adaptively.
"""

import asyncio
import contextlib
import json
import sys
from pathlib import Path

_B = Path(__file__).parent.parent
sys.path.insert(0, str(_B))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(_B / ".env")

SLUG = "test_run_rugged"
# COLD: taste + occasion only. NO owns — Eura must ask what he has.
TASTE = {"synthesized_anchor": "rugged-casual menswear, muted earthy tones, considered not fussy", "confidence": 0.7}
KNOWN = {"identity": {"name": "Marcus"}, "preferences": ["earthy muted tones"], "rejections": ["nothing flashy"]}
OCCASION = "dinner"


async def main(turns):
    with contextlib.redirect_stdout(sys.stderr):
        from eura_mcp import build_loop, camera_sim, diagnostics
        from eura_mcp.controller_pool import ControllerPool
        from eura_mcp.profiles import reset_profile, seed_profile, slug_to_uuid
        from services.storage.closet_db import ClosetDatabase

        db, pool = ClosetDatabase(), ControllerPool()
        reset_profile(db, pool, SLUG)
        seed_profile(db, pool, SLUG, TASTE, KNOWN, occasion=OCCASION)  # NO owns (cold)
        c = pool.get(slug_to_uuid(SLUG), "voice")
        out = []
        for item in turns:
            text = item["text"] if isinstance(item, dict) else item
            cam = item.get("camera_result") if isinstance(item, dict) else None
            c.fsm.occasion = OCCASION
            if cam is not None:  # SHOW Eura a scripted read this turn
                camera_sim.install()
                camera_sim.enable(cam)
                c.state.set_frame(camera_sim.stub_frame())
                c.fsm.camera_active = False
            diagnostics.reset_prompt_capture()
            with diagnostics.knowledge_capture() as cap:
                r = await c.process_user_request(text, return_full_result=True)
            fired = cap.fired
            if cam is not None:
                camera_sim.disable()
                c.state.current_frame = None
            metrics = diagnostics.pipeline_metrics(c)
            psnap = diagnostics.prompt_snapshot()
            resp = r.get("response") if isinstance(r, dict) else r
            why = {
                "intent": metrics.get("intent"),
                "knowledge_fired": fired,
                "knowledge_count": metrics.get("knowledge_count"),
                "brevity": psnap.get("brevity_directive"),
            }
            out.append((text, bool(cam), resp, build_loop.grade(resp if isinstance(resp, str) else ""), why))
    for i, (u, showed, e, bl, why) in enumerate(out, 1):
        print(f"\n=== TURN {i}{' [SHOWED Eura a read]' if showed else ''} ===")
        print("USER:", u)
        print("EURA:", e)
        g = {k: bl[k] for k in ("named_specific", "asked_gap", "proposed_items", "camera_invite", "capability_leak")}
        print("grade:", g)
        print("why  :", why)


turns = json.loads(sys.argv[1]) if len(sys.argv) > 1 else []
asyncio.run(main(turns))
