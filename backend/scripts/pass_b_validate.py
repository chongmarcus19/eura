"""R4 Pass B, B6 — the validation arcs. Marcus and Richard, 11 drops each.

WHY A SCRIPT AND NOT THE MCP TOOLS
    CD's harness discipline (board id 44) is written for the MCP path and its three real hazards:
    session creation exactly once per persona, session state not surviving an MCP restart, and a
    typed feedback followed by a stray regen doubling the drop. A script removes all three by
    construction rather than by discipline — ONE process, ONE Mart per persona held in a local
    variable, and an explicit action list where a regen after feedback would have to be typed on
    purpose. It uses the SAME `build_mart` door the MCP tool and the app REST route use (§6), so
    what it measures is what ships.

    The remaining discipline still applies and is enforced here: `looks_count` / `standalone_count`
    are set explicitly at construction, `EURA_MART_DISABLE_SCORE_DECAY` is asserted before any
    spend, and the run document is rewritten after EVERY drop so an interrupted run still leaves a
    readable artifact.

WHAT IT COSTS
    Real SerpAPI and Anthropic calls — roughly 20-25 SerpAPI calls per drop (7 needs plus per-role
    look resolution) across 22 drops, plus one need-generation call per drop and one feedback
    classification per typed nudge. Run it deliberately. `--dry-run` prints the arc plan and the
    estimated call count without spending anything.

THE EIGHT CRITERIA (board id 38 + id 44 item 3)
    1. replacement items sit in the stated direction's lane, measured across >=4 post-signal drops
    2. mass-tier brands with NO matching tag do not fill the gap a demote creates (TIER judgement,
       CD id 44 item 1 — a `classic`-tagged Abercrombie is the steer working, not a failure)
    3. Richard: standalone items align with his resolved look lane; streetwear share drops
       materially from the 5-of-11 baseline
    4. cold-start look in-lane, or no look served
    5. short-feed frequency does not increase vs the 5-in-33 baseline
    6. dial-down still does not zero the lane
    7. R3's shipped behaviour intact
    8. `gate_open_fallback` does not increase on steered drops, and every fire is attributed

    This script produces the ARTIFACT and the mechanical counters (2, 5, 8, and the pool-depth
    funnel for Step 10 Q1/Q2). Criteria 1, 3, 4, 6 and 7 are read off the rendered arc by a human —
    they are taste judgements, and a script that scored them would be grading its own homework.

USAGE
    python -m scripts.pass_b_validate --dry-run
    python -m scripts.pass_b_validate --persona richard
    python -m scripts.pass_b_validate                     # both arcs
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import utils.config as config
from services.mart.harness.looks import get_look_set
from services.mart.harness.personas import get_persona
from services.mart.mart_factory import (
    MART_LOOK_SET,
    MART_STANDALONE_COUNT,
    build_mart,
)

# THE VALIDATION RATIO IS 1:7, NOT THE PROD CONSTANT'S 2:7 (CD board id 44). Phase 1 and the R3
# validation both ran 1 look to 7 standalone, and a 2:7 ratio moves the change_rate denominator and
# breaks the short-feed and streetwear-share baselines every criterion is measured against. Pinned
# as a literal rather than imported from `MART_LOOKS_COUNT` precisely so a change to the prod
# constant cannot silently make a new arc non-comparable with the old ones.
VALIDATION_LOOKS_COUNT = 1

# Richard is an INLINE profile (evals/shopify_sweep/sweep_10persona.py), not a roster persona.
# Reproduced verbatim rather than imported so the arc cannot silently drift if that sweep is edited.
RICHARD_PROFILE: dict[str, Any] = {
    "gender": "men",
    "taste_identity": "refined casual, quality-first, investment dressing, elevated basics, premium fabrics",
    "preferences": ["investment pieces", "premium quality", "Italian fabrics", "timeless"],
    "rejections": ["fast fashion", "trendy"],
    "owns": [
        "cashmere crewneck sweater",
        "suede chelsea boots",
        "tailored wool trousers",
        "leather weekend bag",
        "linen shirt",
    ],
}

# The two arcs. Each entry is ONE drop. `feedback` regenerates on its own — never followed by a
# regen, or the drop doubles (CD id 44). `signals` accumulate into the drop that follows them.
#
# Marcus's arc reproduces the R3-validation shape that produced the defect: a clean cold start, a
# few drops of accumulation, the wk4 pivot ("less rugged workwear, I want more tailored and refined
# pieces now") and then the six post-pivot drops where the mass-tier fill was observed.
MARCUS_ARC: list[dict[str, Any]] = [
    {"week": 0},
    {"week": 1},
    {"week": 2},
    {"week": 3},
    {"week": 4, "feedback": "less rugged workwear, I want more tailored and refined pieces now"},
    {"week": 5},
    {"week": 6},
    {"week": 7},
    {"week": 8},
    {"week": 9},
    {"week": 10},
]

# Richard's arc is the LANE-DRIFT case: his look resolved correctly at wk1 and held ten drops while
# his standalone items ignored it. No typed pivot — the point is that the drift happened without one.
RICHARD_ARC: list[dict[str, Any]] = [{"week": w} for w in range(11)]

ARCS: dict[str, dict[str, Any]] = {
    "marcus": {"profile": None, "persona_id": "marcus", "arc": MARCUS_ARC},
    "richard": {"profile": RICHARD_PROFILE, "persona_id": None, "arc": RICHARD_ARC},
}


def _assert_decay_disabled() -> None:
    """CD id 44: confirmed set BEFORE starting. A decaying ledger across an 11-drop arc makes the
    persistence criterion unreadable, and discovering it afterwards wastes the whole spend."""
    if not getattr(config, "EURA_MART_DISABLE_SCORE_DECAY", False):
        raise SystemExit(
            "EURA_MART_DISABLE_SCORE_DECAY is not set. Set it in backend/.env before running — "
            "an 11-drop arc under decay cannot answer the persistence criterion."
        )


def _counters(feed: dict[str, Any] | None) -> dict[str, Any]:
    """The mechanical half of the criteria, per drop. Everything here is already computed by
    build_feed / assemble_blend — this only reads it, so it cannot disagree with the artifact."""
    if not feed:
        return {}
    meta = feed.get("standalone_meta") or {}
    per_need = (feed.get("standalone_diag") or {}).get("per_need") or []
    return {
        "size": feed.get("size"),
        "thin": bool(feed.get("thin")),
        "short_reasons": meta.get("short_reasons") or {},
        "coverage": meta.get("coverage") or {},
        # Criterion 8. The requery REPLACES the gated pool with unsteered open-web results, so a
        # bypassed steer fills the slot and never reads as a short feed.
        "requeried": [
            {"need": r.get("need"), **(r.get("gate_open_fallback") or {})}
            for r in per_need
            if r.get("gate_open_fallback")
        ],
        # Step 10 Q1/Q2 — pool depth per need, at assembly time.
        "pool_depth": [
            {
                "need": r.get("need"),
                "considered": r.get("candidates_considered"),
                "excluded": r.get("candidates_excluded"),
            }
            for r in per_need
        ],
        "brands": sorted({(it.get("brand") or "?") for it in (feed.get("items") or [])}),
        "looks": [le.get("look_id") for le in (feed.get("looks") or [])],
        "look_buckets": feed.get("look_buckets") or {},
    }


async def run_arc(name: str, *, dry_run: bool) -> dict[str, Any]:
    spec = ARCS[name]
    profile = spec["profile"] or get_persona(spec["persona_id"]).profile("cold")
    arc = spec["arc"]

    if dry_run:
        serp = len(arc) * 22
        print(
            f"  {name}: {len(arc)} drops, ~{serp} SerpAPI calls, {sum(1 for a in arc if a.get('feedback'))} typed nudge(s)"
        )
        print(f"    taste_identity: {profile['taste_identity']}")
        return {}

    # ONE Mart for the whole arc, built through the shared factory — the same door the MCP tool and
    # the app REST route use, with the ratio set explicitly per CD's discipline.
    mart = build_mart(
        profile,
        looks=get_look_set(MART_LOOK_SET),
        looks_count=VALIDATION_LOOKS_COUNT,
        standalone_count=MART_STANDALONE_COUNT,
        resolve_links=False,  # retailer-link resolution is not needed to review lane alignment
    )

    from mart_mcp.server import _run_stamp, write_run_report

    run_id = _run_stamp()
    weeks: list[dict[str, Any]] = []
    per_drop: list[dict[str, Any]] = []

    for step in arc:
        wk = step["week"]
        if step.get("feedback"):
            # Typed feedback REGENERATES ON ITS OWN. Never followed by a commit_drop.
            turn = await mart.apply_feedback(step["feedback"])
            print(f"  wk{wk}: typed -> {step['feedback']!r} | reply={turn.get('reply')!r}")
        elif wk == 0:
            await mart.ensure_feed()
        else:
            await mart.commit_drop()

        feed = dict(mart.feed or {})
        feed["who"] = {"persona_id": name, "name": name.title(), "week": wk}
        feed["profile"] = profile
        weeks.append(feed)
        row = {"week": wk, **_counters(mart.feed)}
        per_drop.append(row)
        print(
            f"  wk{wk}: size={row.get('size')} thin={row.get('thin')} "
            f"looks={row.get('looks')} requeried={len(row.get('requeried') or [])}"
        )

        # Rewritten after EVERY drop (CD id 44: generate the report as you go). An interrupted run
        # still leaves a readable artifact rather than nothing.
        path = write_run_report(weeks, name, run_id=run_id)

    print(f"  -> {path}")
    return {"persona": name, "run_id": run_id, "report": path, "drops": per_drop}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--persona", choices=sorted(ARCS), action="append", help="default: both arcs")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and the estimated spend, then exit")
    args = ap.parse_args()
    names = args.persona or sorted(ARCS)

    if not args.dry_run:
        _assert_decay_disabled()
    print(f"R4 Pass B / B6 — {'PLAN' if args.dry_run else 'RUNNING'}: {', '.join(names)}")

    out = []
    for name in names:
        print(f"\n{name}:")
        out.append(await run_arc(name, dry_run=args.dry_run))
    if args.dry_run:
        return

    summary = Path(__file__).resolve().parents[2] / "evals" / f"pass_b_validation_{out[0]['run_id']}.json"
    summary.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print(f"\ncounters -> {summary}")
    # Criterion 5 and 8 read straight off the counters, so print them rather than making a reviewer
    # open the JSON to find out whether the run is even worth reading.
    for arc in out:
        short = sum(1 for d in arc["drops"] if d.get("thin"))
        requeried = sum(len(d.get("requeried") or []) for d in arc["drops"])
        print(f"  {arc['persona']}: {short}/{len(arc['drops'])} short drops · {requeried} gate_open_fallback fires")


if __name__ == "__main__":
    asyncio.run(main())
