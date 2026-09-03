"""K13 — is the blind read BETTER, or just quieter. Quality against the founders, and real latency.

BOARD 185 ASKED FOR TWO NUMBERS AND WAS RIGHT TO SEPARATE THEM. K12 found the blind read as
reproducible as the sighted one and more discriminating -- 2 breaks in 32 reps against 0 in 58.
That is either correct discrimination or hallucination off a text description, and reproducibility
cannot tell the two apart. A read that says `working` to everything is perfectly reproducible and
useless, and the sighted arm's 0-of-58 is exactly that shape.

THE SCOPE PROBLEM, FOUND BEFORE RUNNING ANYTHING, and it decides what this probe can honestly claim.
Of the 20 founder labels, 2 are excluded by the visibility pre-pass and of the remaining 18 only SIX
name a garment judgement THE READ could make at all. TWELVE name an occasion or a weather change --
"wear actual pants to an interview", "throw a coat on, it is 31 degrees", "a green suit is wrong for
a funeral" -- and THE READ is deliberately blind to both: EURA_READ_OCCASION_BLIND (default ON)
strips the occasion from its prompt, and weather never reaches it at all. Scoring THE READ against
those twelve measures a stage for not knowing something it was designed not to know.

So the quality comparison runs on the labels that name a garment defect, and the denominator says so.

LATENCY. The blind topology is SERIAL by necessity -- OBSERVATION must finish before a text-only
READ can consume it -- where today the two run side by side. Nobody has measured how fast a text-only
READ is, so the serial penalty is unknown rather than small. Both topologies, same photos, p50 and
p90.

USAGE
  backend/.venv311/bin/python -m probes.k13_blind_read --reps 8 \
      --out backend/evals/reasoner/k13_blind_read.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))
sys.path.insert(0, str(_REPO))

CACHE = _REPO / "backend" / "data" / "_verdict_photo_cache"

#: The founder labels whose `label_change` names a GARMENT defect, with the topic THE READ would
#: have to name to agree. Occasion- and weather-only labels are deliberately absent -- see the
#: module docstring. Patterns read the break text and the mechanic assessments.
READ_SCOREABLE: dict[str, dict] = {
    "mens_smart_brown_in_town_21": {
        "occasion": "guest at an outdoor afternoon wedding",
        "weather": "72F and clear",
        "modality": "elevation",
        "label": "Re-tie so the blade hits around the belt. Have sleeves adjusted for a cleaner cuff reveal.",
        "topic": re.compile(r"\b(sleeve|cuff|tie|blade|shirt cuff)\w*\b", re.I),
    },
    "mens_fit_issue_fit_check_first_day_of_business_52": {
        "occasion": "presenting to the leadership team",
        "weather": "60F and overcast",
        "modality": "fix",
        "label": "Shirt is too baggy, too much fabric at the belt area. Tuck it better or swap for a slimmer fit.",
        "topic": re.compile(
            r"\b(baggy|volume|blous\w+|bunch\w*|gather\w*|billow\w*|tuck\w*|loose|excess fabric)\b", re.I
        ),
    },
    "mens_formal_shoes_advice_for_dark_green_wedding_34": {
        "occasion": "six hour flight and then straight to dinner",
        "weather": "55F and clear",
        "modality": "fix",
        "label": "Darker shoes, not the bright ones that draw attention. Also address the trouser hemming so they do not stack.",
        "topic": re.compile(r"\b(shoe|hem|stack\w*|pool\w*|ankle|bright|tan|cognac|contrast)\w*\b", re.I),
    },
}


def _read_text(verdict: dict | None) -> str:
    """Everything THE READ said that could carry a topic: breaks, and every mechanic assessment."""
    if not isinstance(verdict, dict):
        return ""
    parts = []
    for b in verdict.get("breaks") or []:
        if isinstance(b, dict):
            parts.append(f"{b.get('id', '')} {b.get('what', '')}")
    mech = verdict.get("mechanics")
    if isinstance(mech, dict):
        for k, v in mech.items():
            if isinstance(v, dict):
                parts.append(f"{k} {v.get('status', '')} {v.get('assessment', '')}")
    for k in ("judgment", "mechanical_why", "whats_carrying_it"):
        inner = verdict.get("verdict") if isinstance(verdict.get("verdict"), dict) else {}
        parts.append(str(inner.get(k, "") if k == "judgment" else verdict.get(k, "")))
    return " ".join(parts)


def score(verdict: dict | None, spec: dict) -> dict:
    """Did THE READ name the labelled topic, and did it name it as a PROBLEM.

    Signed, the way N3 is: naming the labelled defect inside a `working` assessment is not agreement.
    A hit requires the topic named AND at least one non-working mechanic or a break.
    """
    text = _read_text(verdict)
    named = bool(spec["topic"].search(text))
    breaks = verdict.get("breaks") if isinstance(verdict, dict) else None
    has_break = bool(breaks)
    mech = (verdict or {}).get("mechanics") or {}
    non_working = any(isinstance(v, dict) and v.get("status") in ("minor", "broken") for v in mech.values())
    return {
        "named_topic": named,
        "flagged_something": has_break or non_working,
        "hit": named and (has_break or non_working),
    }


async def one(image: bytes, spec: dict, blind: bool) -> tuple[dict, float, float]:
    """(verdict, observation_seconds, read_seconds). Blind runs the two SERIALLY, because a
    text-only READ cannot start until OBSERVATION has produced what it reads."""
    from services.reasoner import phases
    from services.reasoner.schema import SubjectBlock

    phases._floor_cache.clear()
    subject = SubjectBlock(
        subject_type="single", provenance="unknown", occasion=spec["occasion"], weather=spec["weather"]
    )
    if blind:
        t0 = time.monotonic()
        observation, _room, _floor, _run = await phases.run_observation_room(image, subject)
        t1 = time.monotonic()
        phases.VERDICT_SEES_IMAGE = False
        try:
            verdict, _ = await phases.run_verdict(image, subject, observation)
        finally:
            phases.VERDICT_SEES_IMAGE = True
        return verdict, t1 - t0, time.monotonic() - t1
    # SIGHTED IS PRODUCTION'S SHAPE: the two run side by side and THE READ gets perception=None.
    t0 = time.monotonic()
    obs_task = asyncio.ensure_future(phases.run_observation_room(image, subject))
    read_task = asyncio.ensure_future(phases.run_verdict(image, subject, None))
    (_obs, _room, _floor, _r), (verdict, _) = await asyncio.gather(obs_task, read_task)
    return verdict, time.monotonic() - t0, 0.0


async def run(reps: int) -> dict:
    out = {}
    for frame, spec in READ_SCOREABLE.items():
        image = (CACHE / frame).read_bytes()
        for arm, blind in (("sighted", False), ("blind", True)):
            rows, wall, fails = [], [], 0
            for i in range(reps):
                t0 = time.monotonic()
                try:
                    verdict, a, b = await one(image, spec, blind)
                    rows.append(score(verdict, spec))
                    wall.append(time.monotonic() - t0)
                except Exception as e:  # noqa: BLE001 - a stage failure is an outcome
                    fails += 1
                    print(f"    {frame[:34]:34} {arm:7} rep {i + 1} FAILED {type(e).__name__}", flush=True)
                    continue
                print(
                    f"    {frame[:34]:34} {arm:7} rep {i + 1:2}/{reps} "
                    f"{'HIT ' if rows[-1]['hit'] else '    '} wall {wall[-1]:5.1f}s",
                    flush=True,
                )
            n = len(rows)
            out[f"{frame}::{arm}"] = {
                "frame": frame,
                "arm": arm,
                "modality": spec["modality"],
                "label": spec["label"],
                "n": n,
                "stage_failures": fails,
                "named_topic": sum(r["named_topic"] for r in rows),
                "flagged_something": sum(r["flagged_something"] for r in rows),
                "hit": sum(r["hit"] for r in rows),
                "p50_seconds": round(statistics.median(wall), 2) if wall else None,
                "p90_seconds": round(sorted(wall)[max(0, int(len(wall) * 0.9) - 1)], 2) if wall else None,
            }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=8)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from dotenv import load_dotenv

    load_dotenv(_REPO / "backend" / ".env")

    cells = asyncio.run(run(a.reps))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(cells, indent=2, default=str) + "\n")

    print(f"\nwrote {a.out}\n")
    print("QUALITY — did THE READ name the labelled garment defect, as a problem")
    print(f"  {'frame':46} {'arm':8} {'hit':>7} {'named':>7} {'flagged':>8}")
    for k, c in cells.items():
        print(
            f"  {c['frame'][:46]:46} {c['arm']:8} {c['hit']:>3}/{c['n']:<3} "
            f"{c['named_topic']:>3}/{c['n']:<3} {c['flagged_something']:>4}/{c['n']:<3}"
        )
    for arm in ("sighted", "blind"):
        cs = [c for c in cells.values() if c["arm"] == arm]
        h, n = sum(c["hit"] for c in cs), sum(c["n"] for c in cs)
        f = sum(c["flagged_something"] for c in cs)
        print(f"\n  {arm:8} hit {h}/{n}   flagged something {f}/{n}")
    print("\nLATENCY — end to end, per topology")
    for arm in ("sighted", "blind"):
        cs = [c for c in cells.values() if c["arm"] == arm and c["p50_seconds"]]
        print(
            f"  {arm:8} p50 {statistics.median([c['p50_seconds'] for c in cs]):5.2f}s   "
            f"p90 {max(c['p90_seconds'] for c in cs):5.2f}s"
        )


if __name__ == "__main__":
    main()
