#!/usr/bin/env python3
"""Cluster R commit A — does the causal WHY actually come back, and is `register` reachable?

P3/P4/P5/P6 from CLUSTER_R_A_PREDICTION.md can only be settled by a live call. The cases are chosen
so each BRANCH has an outfit that should reach it — P5 fails silently if every case is a working
outfit, because then a constant "agree" would look like success.

Usage (from backend/):  python -m scripts.cluster_r_a_probe --env /path/to/.env
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# occasion chosen to put each case on a different branch, so a constant register is VISIBLE
# RUN 1 was underpowered on P5: two of three outfits failed the floor, which the join FORCES to
# "direct", so only ONE case ever exercised the taste layer's free choice. "agree unreachable" cannot
# be concluded from n=1. This mix pairs each outfit with an occasion its formality clearly CLEARS, so
# the register is C's own call in most rows — plus one deliberate floor violation to keep P6 covered.
CASES = [
    ("biz_casul", "a work dinner", "floor should PASS — free choice; agree if nothing to steer on"),
    ("biz_casul", "drinks with friends", "floor should PASS — free choice"),
    ("black_tank", "the gym", "floor should PASS — free choice, and it is on-intent"),
    ("black_puffer", "running errands", "floor should PASS — free choice"),
    ("80s_fit", "a night out", "floor should PASS — free choice"),
    ("black_tank", "a wedding", "floor should FAIL — direct, and taste_why must sound direct too"),
]


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default=None, help="path to a .env with OPENAI/ANTHROPIC/DB creds")
    ap.add_argument("--user-id", default="5106dc43-4216-57e4-a3cb-68843862a89e")
    # repo-root evals/reasoner/, where every prior prediction doc lives (ADVISOR_PREDICTION.md,
    # SITUATION_CONTEXT_PREDICTION.md). backend/evals/ holds harness MODULES, not artifacts.
    ap.add_argument("--out", default="../evals/reasoner/cluster_r_a_probe.json")
    args = ap.parse_args()

    if args.env:
        from dotenv import load_dotenv

        load_dotenv(args.env)

    from board_mcp.pipeline_inspect import _run_full, load_image

    async def one(name: str, occasion: str, expectation: str) -> dict:
        try:
            art = await _run_full(load_image(name), args.user_id, occasion, None, None)
        except Exception as e:  # a dead case must not take the other two down
            return {"image": name, "occasion": occasion, "error": f"{type(e).__name__}: {e}"}
        v, f = art.verdict_block, art.fit_block
        return {
            "image": name,
            "occasion": occasion,
            "expectation": expectation,
            "occasion_floor": (v.occasion_floor.resolved if v and v.occasion_floor else None),
            "mechanical_why": v.mechanical_why if v else None,
            "whats_carrying_it": v.whats_carrying_it if v else None,  # P-secondary: is it a duplicate?
            "register": f.register if f else None,
            "taste_why": f.taste_why if f else None,
            "breaks": len(v.breaks) if v else None,
            "call": art.derived.disposition,
        }

    rows = await asyncio.gather(*(one(*c) for c in CASES))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    print(json.dumps(rows, indent=2))
    print("\n--- PREDICTIONS ---")
    ok = [r for r in rows if "error" not in r]
    mw = [r["mechanical_why"] or "" for r in ok]
    tw = [r["taste_why"] or "" for r in ok]
    regs = {r["register"] for r in ok}
    print(
        f"P3 fields populate     : mechanical_why {sum(bool(x) for x in mw)}/{len(ok)}, "
        f"taste_why {sum(bool(x) for x in tw)}/{len(ok)}"
    )
    print(f"P3 one clause (<200ch) : {[len(x) for x in mw]} / {[len(x) for x in tw]}")
    # P5 is only meaningful on rows where the register was C's OWN call. A floor-fail row is forced
    # to "direct" at the join, so counting it toward "agree is unreachable" measures my override, not
    # her judgement — which is exactly how run 1 reached a conclusion it had no power to support.
    free = [r for r in ok if r["occasion_floor"] != "fail"]
    free_regs = {r["register"] for r in free}
    print(f"P3 over 30 words       : {[len(x.split()) for x in mw]} / {[len(x.split()) for x in tw]}")
    print(f"P5 register varies     : {regs}  {'PASS' if len(regs) > 1 else 'FAIL — CONSTANT'}")
    print(f"P5 FREE-CHOICE rows    : n={len(free)} registers={free_regs or '(none — underpowered)'}")
    if not free:
        print("P5 'agree' reachable   : INCONCLUSIVE — every row was floor-forced, no free choice")
    else:
        print(f"P5 'agree' reachable   : {'PASS' if 'agree' in free_regs else 'FAIL — she always objects'}")
    print("\nregister/prose agreement on floor violations (the run-1 defect):")
    for r in ok:
        if r["occasion_floor"] == "fail":
            steerish = any(w in (r["taste_why"] or "").lower() for w in ("steer", "not broken", "forward-looking"))
            print(f"  {r['image']}: register={r['register']} prose_reads_as_steer={steerish}")
    for r in ok:
        if r["occasion_floor"] == "fail":
            print(
                f"P6 floor override      : {r['image']} floor=fail register={r['register']} "
                f"{'PASS' if r['register'] == 'direct' else 'FAIL'}"
            )
    print("\nsecondary — is mechanical_why just whats_carrying_it again?")
    for r in ok:
        print(f"  {r['image']}:\n    why : {r['mechanical_why']}\n    carry: {r['whats_carrying_it']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
