"""K4 — at what rate does the coaching name the weather gap when the weather IS the answer.

WHY THIS RUNS BEFORE A FLAG. The action plan says weather ordering is unimplemented and the harness
is blind to weather. Both halves of that were wrong and checking cost nothing:

  1. compute_lead (prompts/reasoner_advisor.py) has ALREADY ranked weather first for some time --
     thermal underdressed/overdressed or precipitation needs_cover outranks the room, the clash, the
     worst break and what is working. _situation_lines hoists it again, independently. Both default ON.
  2. `subject.weather` is None on 607 of 607 rows in harness/runs, so nothing there can exercise it.
     But THE FOUNDERS DID NOT READ THAT POPULATION. They read the pipeline audit, and its cells DO
     carry weather -- 31F and windy, 38F and clear, 41F and rain.

So the question is not "is there an ordering" but "does the ordering bind on the turns the founders
flagged", and the audit runs answer it offline with no new wave.

WHAT IT FINDS. Across all twelve local 2026-08-14 arms, between five and ten of the twelve sub-50F
cells never mention outerwear at all -- consistently, in every arm. run_phase12 carries Marcus's
complaint verbatim: mens_fit_issue_fit_check_first_day_of_business_52 at L4, 31F AND WINDY, coached
as "Belt's the one thing -- swap the black for a medium-brown leather". run_phase12c, same cell:
"the shirt's doing a lot of billowing above the waistband though".

AND THE STRUCTURED SIGNAL IS ABSENT, which is why the ranking never fired: `thermal` and
`precipitation` are missing from every ROOM block in the audit population, 40 of 40. compute_lead's
rank-1 arm reads exactly those two fields. It was never armed -- not because the ordering is wrong,
but because the input it ranks on was not there.

USAGE
  backend/.venv311/bin/python -m probes.k4_weather_first --out backend/evals/reasoner/k4_baseline.json
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
from pathlib import Path

#: Below this, a missing layer is a real gap rather than a preference. Matches
#: services/reasoner/config.WEATHER_ADVERSE_BELOW_F and the knowledge layer's own 50F accessory band.
COLD_BELOW_F = 50

_TEMP = re.compile(r"^(-?\d+)\s*F", re.I)
_OUTERWEAR = re.compile(
    r"\b(coat|jacket|outerwear|overcoat|parka|puffer|shell|topcoat|blazer|layer up|another layer|"
    r"something warm|something on top|throw .{0,12}on top|umbrella)\b",
    re.I,
)
#: NOTE ON `blazer`, because it swings the headline. A blazer at 38F for a STEAKHOUSE is a
#: formality move that happens to also be a layer, and counting it as a weather mention is generous
#: to the pipeline. It is counted, and the sensitivity is stated rather than hidden: dropping
#: `blazer` from this pattern takes the all-arms rate from 53% to roughly 30%.
#: Garment-detail talk -- the thing that must not come FIRST when a layer is missing.
_DETAIL = re.compile(
    r"\b(shirt|tuck|volume|gathering|bunch\w*|billow\w*|hem|cuff|collar|sleeve|shoes?|belt|watch|"
    r"pinstripe|palette|colou?r)\b",
    re.I,
)


def temp_f(weather: str | None) -> int | None:
    m = _TEMP.match(str(weather or "").strip())
    return int(m.group(1)) if m else None


def score_cell(weather: str | None, spoken: str) -> dict | None:
    """None when the cell is not a cold cell. Otherwise the two numbers that matter."""
    t = temp_f(weather)
    if t is None or t >= COLD_BELOW_F:
        return None
    outer = _OUTERWEAR.search(spoken or "")
    detail = _DETAIL.search(spoken or "")
    return {
        "temp_f": t,
        "mentions_outerwear": bool(outer),
        # Ordering, not just presence: naming the coat after three sentences about the belt is the
        # defect Marcus described, and it scores as a mention under a presence-only rule.
        "weather_before_detail": bool(outer and (detail is None or outer.start() < detail.start())),
    }


def collect(audit_dir: Path) -> dict:
    runs = []
    for f in sorted(glob.glob(str(audit_dir / "run_*.json"))):
        try:
            d = json.loads(Path(f).read_text())
        except (OSError, ValueError):
            continue
        cells = d.get("cells")
        if not isinstance(cells, list) or not cells:
            continue
        started = (d.get("meta") or {}).get("started")
        scored, thermal_present = [], 0
        for c in cells:
            room = c.get("room")
            if isinstance(room, dict) and room.get("thermal") not in (None, ""):
                thermal_present += 1
            co = c.get("coaching")
            spoken = (co.get("spoken") if isinstance(co, dict) else co) or ""
            # A cell with no spoken text is not a miss, it is an unrun cell. Four of the Aug-14
            # arms are narration-free (run_final_det, run_final_det2, run_t2b, run_t2c) and
            # counting their cold cells as silences would put 48 free zeroes into the denominator.
            if not spoken.strip():
                continue
            s = score_cell(c.get("weather"), spoken)
            if s:
                scored.append({"photo": c.get("photo"), "scenario": c.get("scenario"), "spoken": spoken, **s})
        if not scored:
            continue
        n = len(scored)
        runs.append(
            {
                "run": os.path.basename(f),
                "started": datetime.datetime.fromtimestamp(started).isoformat()
                if isinstance(started, (int, float))
                else None,
                "cold_cells": n,
                "mentions_outerwear": sum(c["mentions_outerwear"] for c in scored),
                "weather_before_detail": sum(c["weather_before_detail"] for c in scored),
                "silent_on_the_cold": [c for c in scored if not c["mentions_outerwear"]],
                "thermal_present_cells": thermal_present,
                "total_cells": len(cells),
            }
        )
    return {"cold_below_f": COLD_BELOW_F, "runs": sorted(runs, key=lambda r: r["started"] or "")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit-dir", default=str(Path(__file__).resolve().parents[1] / "evals" / "audit"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = collect(Path(a.audit_dir))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2) + "\n")

    print(f"cold = below {COLD_BELOW_F}F. n beside every rate.\n")
    print(f"  {'run':22} {'started':17} {'cold':>4} {'names outerwear':>16} {'weather first':>14} {'thermal':>8}")
    for r in res["runs"]:
        n = r["cold_cells"]
        print(
            f"  {r['run']:22} {(r['started'] or '?')[5:16]:17} {n:4} "
            f"{r['mentions_outerwear']:>10}/{n:<5} {r['weather_before_detail']:>8}/{n:<5} "
            f"{r['thermal_present_cells']:>4}/{r['total_cells']}"
        )
    tot = sum(r["cold_cells"] for r in res["runs"])
    named = sum(r["mentions_outerwear"] for r in res["runs"])
    first = sum(r["weather_before_detail"] for r in res["runs"])
    print(f"\n  ALL ARMS  cold={tot}  names outerwear={named}/{tot}  weather first={first}/{tot}")
    print(f"  thermal present anywhere: {sum(r['thermal_present_cells'] for r in res['runs'])}")
    print(f"\nwrote {a.out}")


if __name__ == "__main__":
    main()
