"""R3 Pass E, Step 7 — the 5-runs-averaged validation for Problems 3, 4 and 5.

WHY THIS IS NOT A SINGLE-RUN SCRIPT. The R3 protocol requires 5 runs averaged for these three
problems because SerpAPI variance on brand-provenance metrics is large (graph_brand_share SD 0.161
on Richard) — larger than the effect being measured. A single run cannot distinguish signal from
noise, and the C1 arc's single pass was reported as directional for exactly that reason.

DECAY IS PINNED OFF for the whole run (EURA_MART_DISABLE_SCORE_DECAY). Read-time decay makes the
feed a function of the wall clock, so two runs minutes apart would differ by a hair and a comparison
arm taken tomorrow by more — unreproducible in the metric the protocol averages to stabilise.

P3 MEASURES RANK POSITION, NOT APPEARANCE (ruling G16). Binary appearance over 4 drops x 5 runs is
20 observations; at 0.50 vs 0.25 that is p ~ 0.10, not significant. Worse, it is self-defeating: a
like calls `_add_saved`, which feeds `_terminal_excludes`, so each like permanently removes that
exact product and three likes can exhaust a brand's inventory in a <=10-row pool. Rank position of
the brand's best candidate within each need's ranked list gives 7 needs x 4 drops x 5 runs = 140
continuous observations from the same runs, and it isolates the sort from the rotation and the
window.

USAGE
    python -m scripts.pass_e_validate --runs 5
    python -m scripts.pass_e_validate --runs 1 --problems p4     # smoke
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import utils.config as config

config.EURA_MART_DISABLE_SCORE_DECAY = True  # set BEFORE the harness imports read it

from services.fashion.brand_graph import brand_slug, get_brand_graph  # noqa: E402
from services.mart.harness.mart import Mart  # noqa: E402
from services.mart.harness.personas import get_persona  # noqa: E402

_OUT = Path(__file__).resolve().parents[2] / "evals" / "pass_e_validation"

MARCUS_PIVOT = "less rugged workwear, I want more tailored and refined pieces now"
AWAY_TAGS = {"workwear", "outdoor"}
ELIMINATION_MSG = "stop showing me Taylor Stitch"


def _brand_dirs() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for rec in getattr(get_brand_graph(), "brands", {}).values():
        name = str(rec.get("full_name") or "").strip().lower()
        if name:
            out[name] = {str(t).strip().lower() for t in (rec.get("taste_directions") or [])}
    return out


def _mart(persona: str = "marcus", *, diagnostics: bool = False) -> Mart:
    return Mart(
        get_persona(persona).profile("warm"),
        diagnostics=diagnostics,
        looks_count=1,
        standalone_count=7,
        config="brand_gate_filtered_sourced",
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
    )


def _std(feed: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [e for e in ((feed or {}).get("feed") or []) if e.get("type") != "look"]


def _lane_share(feed: dict[str, Any] | None, dirs: dict[str, set[str]]) -> float:
    """Share of standalone items whose brand carries an away-lane tag. The P4/P5 metric."""
    items = _std(feed)
    if not items:
        return 0.0
    hits = sum(1 for it in items if dirs.get(str(it.get("brand") or "").strip().lower(), set()) & AWAY_TAGS)
    return hits / len(items)


# --------------------------------------------------------------------------- #
# P4 / P5 — a dial-down reduces the lane, holds for 4 drops, and does NOT zero it
# --------------------------------------------------------------------------- #


async def run_p4(dirs: dict[str, set[str]]) -> dict[str, Any]:
    m = _mart()
    await m.ensure_feed()
    baseline = _lane_share(m.feed, dirs)
    await m.apply_feedback(MARCUS_PIVOT, regen_now=False)
    post = []
    for _ in range(4):
        await m.commit_drop()
        post.append(_lane_share(m.feed, dirs))
    return {"baseline": baseline, "drops": post}


# --------------------------------------------------------------------------- #
# P3 — rank position of a liked brand's best candidate vs a zero-signal brand
# --------------------------------------------------------------------------- #


def _best_rank(per_need: list[dict[str, Any]], slug: str) -> list[float]:
    """Normalized rank (0 = top) of `slug`'s best candidate in each need that carried it.

    Normalized by pool depth so needs with different candidate counts are comparable. Needs that
    never held the brand contribute nothing — the question is "when it competed, where did it
    land", not "how often was it in the pool".
    """
    out: list[float] = []
    for pn in per_need:
        cands = pn.get("candidates") or []
        if not cands:
            continue
        hits = [i for i, c in enumerate(cands) if brand_slug(c.get("brand") or "") == slug]
        if hits:
            out.append(hits[0] / max(1, len(cands) - 1))
    return out


async def run_p3(target: str = "Taylor Stitch") -> dict[str, Any]:
    """Same persona, same drops, two arms: the brand with 3 likes vs the brand with none.

    `diagnostics=True` is required — the per-candidate array is the measurement substrate and it is
    gated off by default because `per_need` is persisted.
    """
    slug = brand_slug(target)
    arms: dict[str, list[float]] = {}
    for arm in ("liked", "control"):
        m = _mart(diagnostics=True)
        await m.ensure_feed()
        if arm == "liked":
            for _ in range(3):
                m._score(target, 1.0)
        ranks: list[float] = []
        for _ in range(4):
            await m.commit_drop()
            per_need = ((m.feed or {}).get("standalone_diag") or {}).get("per_need") or []
            ranks += _best_rank(per_need, slug)
        arms[arm] = ranks
    return {"target": target, "slug": slug, **{k: v for k, v in arms.items()}}


# --------------------------------------------------------------------------- #
# The elimination criterion — the target does not appear at all for 4 drops
# --------------------------------------------------------------------------- #


async def run_elimination(target: str = "Taylor Stitch") -> dict[str, Any]:
    slug = brand_slug(target)
    m = _mart()
    await m.ensure_feed()
    await m.apply_feedback(ELIMINATION_MSG, regen_now=False)
    score = m.score_for("brand", slug)
    appearances = []
    for _ in range(4):
        await m.commit_drop()
        appearances.append(sum(1 for it in _std(m.feed) if brand_slug(it.get("brand") or "") == slug))
    return {"target": target, "score_after_message": score, "appearances": appearances}


def _summarize(label: str, runs: list[Any]) -> None:
    print(f"\n=== {label} ===")
    print(json.dumps(runs, indent=2, default=str)[:2000])


async def main(n_runs: int, problems: set[str]) -> None:
    dirs = _brand_dirs()
    out: dict[str, Any] = {"runs": n_runs, "decay": "pinned OFF"}

    if "p4" in problems:
        rs = [await run_p4(dirs) for _ in range(n_runs)]
        base = statistics.mean(r["baseline"] for r in rs)
        per_drop = [statistics.mean(r["drops"][i] for r in rs) for i in range(4)]
        out["p4"] = {"baseline_mean": base, "post_pivot_mean_by_drop": per_drop, "raw": rs}
        print(f"\nP4/P5 away-lane share, {n_runs} runs averaged")
        print(f"  baseline (pre-pivot): {base:.3f}")
        for i, v in enumerate(per_drop):
            print(f"  drop {i + 1} (wk{4 + i}):      {v:.3f}")
        print(f"  reduced: {all(v < base for v in per_drop)}   not zeroed: {any(v > 0 for v in per_drop)}")

    if "p3" in problems:
        rs = [await run_p3() for _ in range(n_runs)]
        liked = [x for r in rs for x in r["liked"]]
        ctrl = [x for r in rs for x in r["control"]]
        out["p3"] = {
            "liked_mean_rank": statistics.mean(liked) if liked else None,
            "control_mean_rank": statistics.mean(ctrl) if ctrl else None,
            "n_liked": len(liked),
            "n_control": len(ctrl),
            "raw": rs,
        }
        print(f"\nP3 normalized rank of the liked brand's best candidate (0 = top), {n_runs} runs")
        print(f"  liked   n={len(liked):3d} mean={statistics.mean(liked):.3f}" if liked else "  liked   n=0")
        print(f"  control n={len(ctrl):3d} mean={statistics.mean(ctrl):.3f}" if ctrl else "  control n=0")

    if "elim" in problems:
        rs = [await run_elimination() for _ in range(n_runs)]
        total = sum(sum(r["appearances"]) for r in rs)
        out["elimination"] = {"total_appearances": total, "raw": rs}
        print(f"\nELIMINATION, {n_runs} runs x 4 drops")
        print(f"  score after message: {rs[0]['score_after_message']}")
        print(f"  total appearances across all runs/drops: {total}   (criterion: 0)")

    _OUT.mkdir(parents=True, exist_ok=True)
    p = _OUT / f"validation_{n_runs}runs.json"
    p.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"\nwrote {p}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--problems", default="p3,p4,elim")
    a = ap.parse_args()
    asyncio.run(main(a.runs, {x.strip() for x in a.problems.split(",") if x.strip()}))
