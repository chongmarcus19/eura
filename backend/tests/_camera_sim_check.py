"""THROWAWAY: verify the camera SIM (analyze/rate monkeypatch) — Eura gives a verdict
on a SCRIPTED on-body read with no camera and no CV.
Run from backend/:  python tests/_camera_sim_check.py
"""

import asyncio
import contextlib
import sys
from pathlib import Path

_B = Path(__file__).parent.parent
sys.path.insert(0, str(_B))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(_B / ".env")

SLUG = "test_buildloop_01"

# Scripted reads — pass "good" or "bad" as argv[1] (default "bad").
BAD_READ = {
    "score": 5,
    "reasoning": (
        "Black tee tucked into burgundy pants with white sneakers. The tee runs long and a "
        "little baggy, so the waist disappears and the proportions read sloppy rather than relaxed."
    ),
    "strengths": ["burgundy + black is a sharp, intentional color pairing"],
    "improvements": [
        "size down or fully tuck the tee so the waist shows",
        "swap the white sneakers for something darker to sharpen it for the dinner",
    ],
}
GOOD_READ = {
    "score": 8,
    "reasoning": (
        "Black tee tucked into burgundy pants, denim jacket layered over, white sneakers. Clean "
        "proportions — the tuck defines the waist, the jacket adds structure, and the burgundy reads "
        "intentional. Balanced and sharp for a relaxed dinner."
    ),
    "strengths": [
        "the tuck defines the waist — proportions read clean",
        "denim jacket adds structure without trying too hard",
        "burgundy + black + denim is a sharp, intentional combo",
    ],
    "improvements": ["only if you want to elevate it half a notch: a darker shoe instead of the white sneakers"],
}
READ = GOOD_READ if (len(sys.argv) > 1 and sys.argv[1] == "good") else BAD_READ


async def main():
    with contextlib.redirect_stdout(sys.stderr):
        from eura_mcp import camera_sim
        from eura_mcp.controller_pool import ControllerPool
        from eura_mcp.profiles import reset_profile, seed_profile, slug_to_uuid
        from services.storage.closet_db import ClosetDatabase

        db, pool = ClosetDatabase(), ControllerPool()
        reset_profile(db, pool, SLUG)
        seed_profile(
            db,
            pool,
            SLUG,
            {"synthesized_anchor": "rugged-casual menswear, muted earthy tones", "confidence": 0.7},
            {"identity": {"name": "Marcus"}},
            owns=["burgundy pants", "black tee", "white sneakers", "denim jacket"],
            in_play="burgundy pants",
            occasion="dinner",
        )
        c = pool.get(slug_to_uuid(SLUG), "voice")
        c.fsm.occasion = "dinner"
        r1 = await c.process_user_request(
            "wanna wear my burgundy pants and black tee for dinner — does that work?", return_full_result=True
        )
        camera_sim.install()
        camera_sim.enable(READ)
        c.state.set_frame(camera_sim.stub_frame())
        c.fsm.camera_active = False
        r2 = await c.process_user_request("alright, it's on — how's it look?", return_full_result=True)
        camera_sim.disable()
        c.state.current_frame = None

    resp1 = r1.get("response") if isinstance(r1, dict) else r1
    resp2 = r2.get("response") if isinstance(r2, dict) else r2
    label = "GOOD" if READ is GOOD_READ else "BAD"
    print("=== TURN 1 (voice) ===")
    print("EURA:", resp1)
    print(f"\n=== TURN 2 (camera sim: {label} read) ===")
    print("EURA:", resp2)


if __name__ == "__main__":
    asyncio.run(main())
