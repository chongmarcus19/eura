"""DOES COACHING FIX THE GENERIC BRIDGE, OR PASS IT THROUGH? — board #690, diagnostic only.

WHAT #689 FOUND. Across 14 real photos the ROOM's bridges give the correct WHAT and a generic HOW:
"swap the dress and heels for casual jeans and sneakers" (tells her to be a different person), "opt
for a more formal and subdued outfit" (says nothing). CD called this the biggest coaching gap.

BUT EVERYTHING IN #688/#689 WAS MEASURED THROUGH THE INSPECT TOOLS — observation, room, call. THE
USER NEVER HEARS THE ROOM BRIDGE. Sonnet 4.6 receives it inside the advisor block and speaks. So the
generic bridge might already be repaired by coaching, or it might pass through unchanged, and those
two worlds need completely different fixes:

    coaching REPAIRS it   -> bridge quality is not the top gap; colour and observation detail are.
    coaching PASSES it    -> the fix point is the coaching prompt, and bridge quality is confirmed.

THIS SCRIPT ANSWERS ONLY THAT. It runs the FULL path — run_ab, run_c, then the real rating narrator
that production uses — and prints the ROOM's bridge beside the SPOKEN LINE for the same turn.

Not `send_message` on the profile-injection MCP as #690 suggested, because that server is not
reachable from this session; this is the same pipeline by a different door. voice_baseline.py has
been running it all session with used_fork 48/48, so the narrator is genuinely engaging rather than
falling back to prod — and the script asserts that per row rather than assuming it.

Run:  python -m scripts.bridge_vs_spoken --runs 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"
OLD_MONEY = "5106dc43-4216-57e4-a3cb-68843862a89e"  # #690: same profile as the inspect runs

# The three #690 named, with the occasions from CD's blind assignment and the utterance a user would
# actually say. The utterance matters: Round 3 showed the pipeline answers the question it is asked.
CASES = [
    ("smart_casual_my_casino_outfit_from_last_night_31", "running errands", "how do I look"),
    ("business_office_corset_and_lace_lt_3_40", "a work day at the office", "is this ok for work"),
    ("casual_streetwear_heatwave_gone_for_now_01", "a work day at the office", "is this ok for work"),
]


def _load(name: str) -> bytes:
    for d in (_BACKEND / "data/reddit_source", _BACKEND / "data/clothing_images"):
        p = d / f"{name}.jpg"
        if p.exists():
            return p.read_bytes()
    raise FileNotFoundError(name)


async def _one(photo: str, occasion: str, said: str) -> dict:
    from controller.mira_controller import MiraController
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        utterance=said,
        raw_ref=RawRef(),
        situational_context=[said],
    )
    ab = await run_ab(_load(photo), subject)
    art = await run_c(ab, session_id="bridge-diag", turn_index=0, base_subject=subject, user_id=OLD_MONEY)
    verdict = artifact_to_dict(art)

    controller = MiraController(user_id=OLD_MONEY, modality="voice")
    controller.state.set_verdict(verdict)
    line = await controller._narrate_rating_coaching(
        base_response="(template)",
        score_result={},
        user_input=said,
        analysis_mode=False,
        occasion=occasion,
        occasion_known=True,
    )
    sit = verdict.get("situation_block") or {}
    fb = verdict.get("fit_block") or {}
    fixes = [f.get("fix") for f in (fb.get("fixes") or []) if isinstance(f, dict)]
    return {
        "photo": photo,
        "occasion": occasion,
        "said": said,
        "disposition": art.derived.disposition,
        "occasion_fit": sit.get("occasion_fit"),
        "room_bridge": (sit.get("bridge") or "").strip(),
        "room_what_clashes": (sit.get("what_clashes") or "").strip(),
        "taste_fixes": fixes,
        "register": fb.get("register"),
        "spoken": (line or "").strip(),
        # If the narrator fell back to prod, the spoken line is NOT the reasoned path and the
        # comparison would be meaningless. Recorded per row rather than assumed.
        "used_fork": bool(getattr(controller, "_last_narration_used_fork", False)),
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()

    rows: list[dict] = []
    for photo, occasion, said in CASES:
        for i in range(args.runs):
            try:
                r = await _one(photo, occasion, said)
            except Exception as e:
                print(f"  {photo[:40]:42s} run{i + 1} FAILED {type(e).__name__}: {e}", flush=True)
                continue
            r["run"] = i + 1
            rows.append(r)
            print(f"  {photo[:38]:40s} run{i + 1} [{r['disposition']:6s}] fork={r['used_fork']}", flush=True)

    (_OUT / "bridge_vs_spoken.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")

    for photo, occasion, said in CASES:
        rs = [r for r in rows if r["photo"] == photo]
        if not rs:
            continue
        print("\n" + "=" * 100)
        print(f"{photo}\n  occasion: {occasion}   |   he says: {said!r}")
        print(f"  ROOM BRIDGE : {rs[0]['room_bridge'] or '(none)'}")
        print(f"  what clashes: {rs[0]['room_what_clashes'] or '(none)'}")
        print(f"  TASTE FIXES : {rs[0]['taste_fixes'] or '(none)'}")
        for r in rs:
            print(f"\n  run{r['run']} [{r['disposition']}/{r['occasion_fit']}] register={r['register']}")
            print(f"    SPOKEN: {r['spoken']}")
    print(f"\n-> evals/reasoner/bridge_vs_spoken.json ({len(rows)} rows)")


if __name__ == "__main__":
    asyncio.run(main())
