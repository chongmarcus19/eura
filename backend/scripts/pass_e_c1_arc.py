"""R3 Pass E, C1 — the falsification test for Hypothesis 3.

THE QUESTION CD ASKED
    Does `gate_open_fallback` fire on the needs that actually served a workwear brand after
    Marcus's wk4 away-pivot? Pass E Step 0 read the control flow and claimed the away prune
    empties a gated pool, which trips the open-web requery (engine.py:1106), which re-issues
    with brands=None and REPLACES the product set with an unfiltered pull — so the prune
    triggers its own undo. That was inferred, never observed. If the fallback does NOT fire on
    the needs serving workwear post-pivot, the diagnosis inverts and the requery fix is void.

WHY A BASELINE DROP
    "Served a workwear brand" is only interesting relative to what the feed served BEFORE the
    pivot. Drop 0 is pure (no ledger), so it names the needs whose lane the pivot is actually
    contradicting. Without it, a post-pivot workwear brand is unattributable — it could be a
    need that never had anything else to serve.

WHAT IS HELD CONSTANT
    One Mart object across all five drops, so the ledger accumulates exactly as it would in a
    real arc. The only thing injected is the wk4 feedback, once, with regen_now=False so it
    lands in the ledger and the NEXT commit_drop is the drop that reflects it.

USAGE
    python -m scripts.pass_e_c1_arc              # live, ~5 drops
    python -m scripts.pass_e_c1_arc --drops 2    # shorter smoke
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import utils.config  # noqa: F401  -- load_dotenv side effect: SERPAPI / ANTHROPIC / OPENAI keys
from services.fashion.brand_graph import get_brand_graph
from services.mart.harness.mart import Mart
from services.mart.harness.personas import get_persona

_OUT = Path(__file__).resolve().parents[2] / "evals" / "pass_e_c1"

# The verbatim Marcus wk4 pivot, copied from scripts/mart_variance_probe.py so the two probes
# cannot drift. Dev's wk4 REINFORCES his lane; Marcus's CONTRADICTS it, which is the whole reason
# this arc is the one Problems 4 and 5 were observed on.
MARCUS_WK4_FEEDBACK = "less rugged workwear, I want more tailored and refined pieces now"

# What the away term resolves to (verified by executing brand_gate._parse_taste in Step 0).
AWAY_TAGS = {"workwear", "outdoor"}


def _brand_dirs() -> dict[str, set[str]]:
    """brand full_name (lowercased) -> its graph taste_directions. Read-only over the graph."""
    out: dict[str, set[str]] = {}
    for rec in getattr(get_brand_graph(), "brands", {}).values():
        name = str(rec.get("full_name") or "").strip().lower()
        if name:
            out[name] = {str(t).strip().lower() for t in (rec.get("taste_directions") or [])}
    return out


def _std_items(feed: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [e for e in ((feed or {}).get("feed") or []) if e.get("type") != "look"]


def _snapshot_drop(feed: dict[str, Any], dirs: dict[str, set[str]]) -> dict[str, Any]:
    """Pull the C1 evidence out of one built feed: the signal_effect rollup, and per need whether
    the fallback fired alongside what that need actually shipped."""
    meta = feed.get("standalone_meta") or {}
    per_need = ((feed.get("standalone_diag") or {}).get("per_need")) or []

    # need spec_id -> the brands that need's picks shipped. Items carry `need`, set in feed.py.
    shipped: dict[str, list[str]] = {}
    for it in _std_items(feed):
        shipped.setdefault(str(it.get("need") or "?"), []).append(str(it.get("brand") or "?"))

    rows = []
    for pn in per_need:
        nid = str(pn.get("need") or "?")
        brands = shipped.get(nid, [])
        on_away = sorted({b for b in brands if dirs.get(b.strip().lower(), set()) & AWAY_TAGS})
        fb = pn.get("gate_open_fallback") or {}
        rows.append(
            {
                "need": nid,
                "category": pn.get("category"),
                "query": pn.get("query"),
                "shipped_brands": brands,
                "shipped_away_lane": on_away,  # the brands the away term should have removed
                "fallback": bool(fb),
                "fallback_reason": fb.get("reason"),
                "vouched_count": fb.get("vouched_count"),
                "pool_excluded": pn.get("eliminated_by_rejection") or [],
                "reordered": (pn.get("graph_prefer") or {}).get("reordered"),
                "n_results": pn.get("n_results"),
                "considered": pn.get("candidates_considered"),
            }
        )
    return {
        "size": feed.get("size"),
        "signal_effect": meta.get("signal_effect"),
        "coverage": meta.get("coverage"),
        "shopify_local": meta.get("shopify_local"),
        "per_need": rows,
    }


async def main(drops: int) -> None:
    dirs = _brand_dirs()
    profile = get_persona("marcus").profile("warm")
    mart = Mart(
        profile,
        looks_count=1,
        standalone_count=7,
        config="brand_gate_filtered_sourced",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
    )

    record: dict[str, Any] = {
        "persona": "marcus",
        "feedback": MARCUS_WK4_FEEDBACK,
        "away_tags": sorted(AWAY_TAGS),
        "drops": [],
    }

    # ---- drop 0: the pre-pivot baseline. No ledger, so this names the needs the pivot contradicts.
    feed = await mart.ensure_feed()
    snap = _snapshot_drop(feed, dirs)
    snap["label"] = "wk3 baseline (pre-pivot, no signals)"
    snap["ledger"] = mart.mart_signals()
    record["drops"].append(snap)
    print(f"[drop 0] baseline · size={snap['size']} · signal_effect={snap['signal_effect']}")

    # ---- the pivot. regen_now=False so it lands in the LEDGER and the next drop reflects it.
    await mart.apply_feedback(MARCUS_WK4_FEEDBACK, regen_now=False)
    sig = mart.mart_signals()
    print(f"[pivot] ledger now: toward={sig['toward']} away={sig['away']} drop_exact={sig['drop_exact']}")
    record["post_pivot_signals"] = sig

    # ---- drops 1..N: the pivot drop, then pure drops. No further signals of any kind.
    for i in range(1, drops + 1):
        await mart.commit_drop()
        snap = _snapshot_drop(mart.feed, dirs)
        snap["label"] = f"wk{3 + i} " + ("(the pivot drop)" if i == 1 else "(pure drop)")
        snap["ledger"] = mart.mart_signals()
        record["drops"].append(snap)
        fired = sum(1 for r in snap["per_need"] if r["fallback"])
        leaked = sum(1 for r in snap["per_need"] if r["shipped_away_lane"])
        print(
            f"[drop {i}] {snap['label']} · size={snap['size']} · fallback fired {fired}"
            f"/{len(snap['per_need'])} · needs shipping away-lane {leaked}"
        )

    _OUT.mkdir(parents=True, exist_ok=True)
    path = _OUT / "c1_marcus_arc.json"
    path.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    print(f"\nwrote {path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--drops", type=int, default=4, help="post-pivot drops (default 4: pivot + 3 pure)")
    args = ap.parse_args()
    asyncio.run(main(args.drops))
