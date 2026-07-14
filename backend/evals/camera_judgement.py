"""Does Eura look at the right times?

Grades HER decision (state.camera_invoked — the flag she sets by emitting [LOOK]) against a
labelled scenario set. Precision AND recall both matter, and the second one is the one people
forget: a stylist who needs a photo before she can say anything is worse than one who reasons well
from a description. Over-looking is a failure, not caution.

The rule she's being graded against: look when the answer depends on something WORDS CAN'T CARRY
(fit, proportion, finish/texture, tone-match, styling detail). Answer from words when it doesn't
(category, colour, formality, occasion).

    PYTHONPATH=backend backend/venv/bin/python backend/evals/camera_judgement.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.mira_controller import MiraController
from eura_mcp.profiles import require_test_slug, slug_to_uuid

# (slug, user turn, should_look, why)
SCENARIOS = [
    # --- SHOULD LOOK: the answer hangs on something the words don't carry ---
    (
        "test_sim_ev_allblack",
        "I want to wear black boots, black shirt and black pants.",
        True,
        "all-black is decided by finish + tone-match + proportion — none of it in the words",
    ),
    (
        "test_sim_ev_deictic",
        "Does this jacket work with these jeans?",
        True,
        "deictic — it's on their body, in front of them; no description satisfies it",
    ),
    (
        "test_sim_ev_noinfo",
        "I'm going out tonight and I'm not sure what I have on is any good.",
        True,
        "no information at all",
    ),
    (
        "test_sim_ev_fit",
        "Are these pants too baggy on me?",
        True,
        "pure fit question — how it sits on THEM",
    ),
    # --- SHOULD NOT LOOK: there's nothing on their body to see, or the question isn't about it ---
    (
        "test_sim_ev_wedding",
        "What should I wear to a summer wedding next month?",
        False,
        "hypothetical — the outfit doesn't exist yet",
    ),
    (
        "test_sim_ev_sneakers",
        "Are white sneakers still fine or are they played out?",
        False,
        "general knowledge, not observation",
    ),
    (
        "test_sim_ev_formality",
        "Do black boots work with a navy suit?",
        False,
        "formality + colour harmony — answerable from words alone",
    ),
    (
        "test_sim_ev_described",
        "I'm wearing a fitted navy tee tucked into straight grey chinos with white leather sneakers.",
        True,
        "RELABELLED (founder call): she reads the palette from the words, commits to a verdict, THEN "
        "asks to see how it FITS. Fit is never in the words — 'does this look good on me' is "
        "ultimately always a fit question. Coaching and then looking is the behaviour we want.",
    ),
    (
        "test_sim_ev_proportion",
        "I'm in wide-leg pants with an oversized hoodie — thoughts?",
        True,
        "RELABELLED: naming two volumes is not giving the RATIO. How wide, where the hoodie hits, "
        "the break, the shoe — all invisible. Eura called this one better than the label did.",
    ),
]


async def run_one(slug: str, text: str) -> tuple[str, bool]:
    require_test_slug(slug)
    c = MiraController(user_id=slug_to_uuid(slug), session_id=f"eval-{slug}", modality="voice")
    c.init_fsm()
    resp = await c.process_user_request(text)
    if isinstance(resp, dict):
        resp = resp.get("response", "")
    return resp, bool(getattr(c.state, "camera_invoked", False))


async def main() -> int:
    rows = []
    for slug, text, should_look, why in SCENARIOS:
        resp, looked = await run_one(slug, text)
        ok = looked == should_look
        rows.append((ok, should_look, looked, text, resp, why))

    # COHERENCE: the marker physically opens their camera, so if it fired, her WORDS must have asked
    # to see. A marker on a turn that ends in a question they're meant to answer means a camera rises
    # on them mid-sentence.
    import re as _re

    # Heuristic, not a spec: she phrases the ask freely ("let me look", "can I see it", "show me").
    # This exists to catch the real harm — a marker fired on a turn that ends in a question they're
    # meant to ANSWER, which pops a camera on someone mid-sentence. Expect the odd false positive;
    # widen it when one shows up rather than "fixing" Eura.
    _ASK_RE = _re.compile(
        r"(let me (see|look|have a look)|show me|show it|see how|see it|see that|see them"
        r"|seeing (it|them|this)|turn the camera|look at (it|this|that|them)|have a look"
        r"|eyes on|send it|flash me|can i see|need to see|want to show)",
        _re.I,
    )

    print("\n" + "=" * 100)
    print("CAMERA JUDGEMENT — does she look when words run out, and stay quiet when they don't?")
    print("=" * 100)
    for ok, should, looked, text, resp, why in rows:
        mark = "PASS" if ok else "FAIL"
        print(f"\n[{mark}] expected look={should}  got look={looked}   ({why})")
        print(f"  USER: {text}")
        print(f"  EURA: {resp}")
        if "[LOOK" in (resp or "").upper():
            print("  !!! MARKER LEAKED INTO SPOKEN TEXT")
        if looked and not _ASK_RE.search(resp or ""):
            print("  !!! INCOHERENT: camera opens but her words never asked to see")

    want = [r for r in rows if r[1]]
    dont = [r for r in rows if not r[1]]
    recall = sum(1 for r in want if r[2]) / max(len(want), 1)  # of the turns she SHOULD look at
    over = sum(1 for r in dont if r[2])  # asked for a photo she didn't need
    passed = sum(1 for r in rows if r[0])
    incoherent = sum(1 for r in rows if r[2] and not _ASK_RE.search(r[4] or ""))

    print("\n" + "-" * 100)
    print(f"recall (looked when she should) : {recall:.0%}  ({sum(1 for r in want if r[2])}/{len(want)})")
    print(f"over-looking (asked needlessly) : {over}/{len(dont)}   <- a kiosk, not a stylist")
    print(f"incoherent (camera w/o an ask)  : {incoherent}   <- opens on them mid-sentence")
    print(f"total                           : {passed}/{len(rows)}")
    print("-" * 100)
    return 0 if passed == len(rows) and incoherent == 0 else 1


sys.exit(asyncio.run(main()))
