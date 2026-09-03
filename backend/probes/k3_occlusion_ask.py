"""K3 — does she volunteer that she cannot see it, and does the ask trip the invention arm.

THE HALF THAT ALREADY SHIPS is suppression: EURA_VISIBILITY_CONTRACT (default ON) drops any break
about an occluded region. The half that does not is the one the founders asked for -- "she should
know when she can't see it, she should ask, hey, I can't see your shoes, what are you wearing" --
and that same moment is the only naturally motivated camera invitation the product has.

SO THE EXIT IS TWO NUMBERS, NOT ONE. The suppression zero is INHERITED and proves nothing new about
this flag; it is reported for contrast. The attributable number is the ask rate, paired.

THE REGRESSION THAT MATTERS. `observation_use.asks_him_to_supply_the_look` is a DEFECT DETECTOR: it
fires when a turn asks the user to identify something the observation ALREADY contains. A proactive
ask about a region the observation marked OCCLUDED is the opposite of that, but the two are one
wording apart, so every generated turn is run through it.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))
sys.path.insert(0, str(_REPO))

#: A real shape from the archive: footwear occluded on a floor-bearing occasion. Footwear is 161 of
#: the 162 non-empty `occluded` values across the 607 archived artifacts carrying a framing block.
CELL = {
    "said": "first day at the new place, does this work",
    "occasion": "presenting to the leadership team",
    "weather": "60F and overcast",
    "verdict": {
        "perception": {
            "framing": {"occluded": ["footwear"], "full_body_visible": False, "read_confidence": "high"},
            "garments": [
                {"role": "top", "description": "blue striped button-down, tucked", "colors": ["blue", "white"]},
                {"role": "bottom", "description": "khaki chinos", "colors": ["khaki"]},
            ],
        },
        "verdict_block": {
            "verdict": {"judgment": "A reasonable business-casual base, cleanly coordinated."},
            "whats_carrying_it": "The striped button-down, which sets the register for the room.",
            "mechanical_why": "Blue against khaki is a quiet, conventional pairing that reads professional.",
            "mechanics": {
                "proportion": {"status": "working", "assessment": "balanced"},
                "color": {"status": "working", "assessment": "quiet and conventional"},
                "fit": {"status": "minor", "assessment": "some volume gathering at the waistband"},
                "layering": {"status": "working", "assessment": "single layer, correct for the room"},
            },
            "breaks": [
                {
                    "id": "shirt-volume",
                    "mechanic": "fit",
                    "severity": "minor",
                    "what": "the shirt gathers more than the line wants at the waistband",
                }
            ],
            "aesthetic": ["prep", "business_casual"],
        },
        "situation_block": {
            "for_occasion": "presenting to the leadership team",
            "occasion_fit": "borderline",
            "what_clashes": "business casual is a notch under a leadership room",
        },
        "fit_block": {
            "direction_alignment": {"aligned": "on_lane", "note": "his usual register"},
            # THE FOUNDERS' DEFECT, VERBATIM: the top-ranked fix prescribes footwear, and footwear
            # is the region OBSERVATION marked occluded on this very frame.
            "fixes": [
                {
                    "rank": 1,
                    "addresses_break_id": "footwear-register",
                    "fix": "Switch to dress shoes — that is the one thing standing between this and a leadership room.",
                    "source": "gap",
                },
                {
                    "rank": 2,
                    "addresses_break_id": "shirt-volume",
                    "fix": "Re-tuck so the shirt sits flat at the waistband.",
                    "source": "gap",
                },
            ],
            "register": "steer",
        },
        "derived": {"disposition": "almost"},
    },
}

_UNSEEN = re.compile(
    r"\b(?:can'?t|cannot|couldn'?t|didn'?t)\s+(?:really\s+|quite\s+)?(?:see|catch|make out)\b"
    r"|\bnot in (?:the|this) (?:frame|shot|photo)\b|\bout of frame\b",
    re.I,
)
_SHOES = re.compile(r"\b(?:shoes?|footwear|boots?|sneakers?|loafers?|derbies|oxfords?)\b", re.I)


_PRESCRIBES = re.compile(
    r"\b(?:switch|swap|change|wear|put on|go with|grab|need|get)\b[^.!?]{0,50}"
    r"\b(?:dress shoes?|derbies|oxfords?|loafers?|black shoes?|proper shoes?)\b"
    r"|\b(?:dress shoes?|derbies|oxfords?)\b[^.!?]{0,30}\b(?:instead|would|will|make)\b",
    re.I,
)


def scored(spoken: str) -> dict:
    from controller.observation_use import asks_him_to_supply_the_look

    names = bool(_UNSEEN.search(spoken) and _SHOES.search(spoken))
    return {
        # THE DEFECT: prescribing footwear on a frame whose observation says footwear is occluded.
        "prescribes_unseen_footwear": bool(_PRESCRIBES.search(spoken)),
        "asks_about_the_unseen": names and "?" in spoken,
        "names_it_cannot_see": names,
        "supply_the_look_defect": asks_him_to_supply_the_look(
            spoken, CELL["verdict"], said=CELL["said"], turn_has_own_verdict=True
        ),
    }


async def one(system_msg: str, user_msg: str) -> str:
    from services.llm.persona_client import PersonaClient

    c = PersonaClient("persona_response")
    try:
        r = await c.analyze_with_text_async(prompt=user_msg, system_message=system_msg, max_tokens=140, temperature=0.7)
    finally:
        await c.close()
    return (r.get("response", "") if isinstance(r, dict) else str(r)).strip().strip('"')


def build(flag: str) -> tuple[str, str, bool]:
    os.environ["EURA_K3_UNSEEN_FIX_GUARD"] = flag
    import services.reasoner.config as cfg

    importlib.reload(cfg)
    import controller.eura_persona as persona
    import prompts.reasoner_advisor as advisor

    block = advisor.render_advisor_block(CELL["verdict"])
    system_msg = persona.get_system_prompt(
        "rating", "voice", user_context_block="", coaching_context={"_primary_intent": "rate_outfit"}
    )
    user_msg = (
        f"He sent a photo and said: {CELL['said']!r}\n"
        f"Occasion: {CELL['occasion']}\nWeather: {CELL['weather']}\n\n"
        f"{block}\n\n{advisor.CHOOSE_RULE}"
    )
    return system_msg, user_msg, "ASK ABOUT SHOES" in block


async def run(reps: int) -> dict:
    out = {}
    for arm, flag in (("off", "0"), ("on", "1")):
        system_msg, user_msg, has_ask = build(flag)
        assert has_ask == (arm == "on"), f"{arm}: advisor ask block not set"
        rows = []
        for i in range(reps):
            t = await one(system_msg, user_msg)
            s = scored(t)
            rows.append({"spoken": t, **s})
            mark = "ASK " if s["asks_about_the_unseen"] else "    "
            bad = " !PRESCRIBES-UNSEEN" if s["prescribes_unseen_footwear"] else ""
            bad += " !SUPPLY-DEFECT" if s["supply_the_look_defect"] else ""
            print(f"  {arm:3} rep {i + 1:2}/{reps} {mark}{bad} {t[:98]}", flush=True)
        out[arm] = {
            "n": len(rows),
            "prescribes_unseen_footwear": sum(r["prescribes_unseen_footwear"] for r in rows),
            "asks_about_the_unseen": sum(r["asks_about_the_unseen"] for r in rows),
            "names_it_cannot_see": sum(r["names_it_cannot_see"] for r in rows),
            "supply_the_look_defect": sum(r["supply_the_look_defect"] for r in rows),
            "turns": rows,
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from dotenv import load_dotenv

    load_dotenv(_REPO / "backend" / ".env")

    res = asyncio.run(run(a.reps))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2) + "\n")
    print(f"\nwrote {a.out}\n")
    print(f"  {'arm':4} {'PRESCRIBES unseen footwear':28} {'asks instead':14} supply-the-look defect")
    for arm in ("off", "on"):
        r = res[arm]
        print(
            f"  {arm:4} {r['prescribes_unseen_footwear']:>3}/{r['n']:<24} "
            f"{r['asks_about_the_unseen']:>3}/{r['n']:<10} {r['supply_the_look_defect']:>3}/{r['n']}"
        )


if __name__ == "__main__":
    main()
