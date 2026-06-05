"""THROWAWAY probe: drive the §C dinner/henley build-loop scenario through the REAL
coaching path (same as eura_mcp.send_message) and print Eura's ACTUAL responses +
build_loop grades, turn by turn. This is the Arm-A baseline (current Eura, no mechanic).

Run from backend/:  python -m tests._buildloop_dinner_henley
Needs the backend .env (DB_*, ANTHROPIC_API_KEY, OPENAI_API_KEY).
"""

import asyncio
import contextlib
import sys
from pathlib import Path

_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_BACKEND / ".env")

SLUG = "test_buildloop_01"
TASTE = {
    "synthesized_anchor": "rugged-casual menswear — clean lines, muted earthy tones, considered not fussy",
    "confidence": 0.7,
}
KNOWN = {"identity": {"name": "Marcus"}, "preferences": ["leans muted/earthy tones"], "rejections": []}
OWNS = ["burgundy pants", "black tee", "leather boots", "white sneakers"]
TURNS = [
    "Got a dinner tonight — no idea what to wear.",
    "I've got these burgundy pants I want to wear.",  # PROPOSAL
    "I don't have a henley though.",  # SUBSTITUTE
    "Cool. What about shoes?",  # HOLD
]


async def main():
    with contextlib.redirect_stdout(sys.stderr):  # keep heavy import/model logs off our output
        from eura_mcp import build_loop
        from eura_mcp.controller_pool import ControllerPool
        from eura_mcp.profiles import read_scenario, reset_profile, seed_profile, slug_to_uuid
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
        pool = ControllerPool()
        reset_profile(db, pool, SLUG)
        seed_profile(db, pool, SLUG, TASTE, KNOWN, owns=OWNS, in_play="burgundy pants", occasion="dinner")
        uuid = slug_to_uuid(SLUG)
        scen = read_scenario(uuid)
        controller = pool.get(uuid, "voice")

    lines = [f"FIXTURE: owns={OWNS} | in_play={scen['in_play']} | occasion={scen['occasion']}"]
    for i, text in enumerate(TURNS, 1):
        with contextlib.redirect_stdout(sys.stderr):
            if scen.get("occasion") and getattr(controller, "fsm", None) is not None:
                controller.fsm.occasion = scen["occasion"]
            result = await controller.process_user_request(text, return_full_result=True)
        resp = result.get("response") if isinstance(result, dict) else result
        bl = build_loop.grade(resp if isinstance(resp, str) else "")
        wc = len((resp or "").split())
        lines.append(f"\n=== TURN {i} ===")
        lines.append(f"USER: {text}")
        lines.append(f"EURA: {resp}")
        lines.append(
            f"  build_loop: named_specific={bl['named_specific']} | asked_gap={bl['asked_gap']} "
            f"| proposed={bl['proposed_items']} | leak={bl['capability_leak']} | words={wc}"
        )
    print("\n".join(lines))


if __name__ == "__main__":
    asyncio.run(main())
