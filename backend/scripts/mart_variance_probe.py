"""Board #6 P9 — measure inter-drop variance against a known-good signal effect.

THE QUESTION
    Richard's weakest feed (wk7) and strongest feed (wk8) were consecutive PURE drops with
    byte-identical state. Nothing changed between them but the SerpAPI pull. If run-to-run
    variance is as large as the effect of a real taste signal, then every single-run acceptance
    criterion in the R3 spec is unreadable, and Problems 3/4/5/15 inherit that.

WHY FROZEN SNAPSHOTS, NOT WEEK REPLAY
    The obvious design — "run persona P to week 3, five times" — does not hold state constant.
    Gestures are scripted by FEED POSITION (`_ref_for_action` -> `card_index`), so on each replay
    they land on whatever item occupies that slot in THAT run's feed. Five "week 3" runs end in
    five different ledgers. You would be measuring SerpAPI variance + gesture-landing variance +
    state divergence and attributing the sum to SerpAPI.

    So: build each arm's state ONCE, `snapshot()` it, then `load_state()` and fire N pure drops
    from that identical seed. The only thing varying across reps is the live search. That is the
    thing being measured. It is also cheaper than replaying weeks.

ARMS
    variance      Richard, fixed state                      -> N pure drops
    comparator_lo Dev at wk3                                -> N pure drops
    comparator_hi Dev at wk3 + the wk4 typed feedback        -> N pure drops

    lo and hi come off the SAME wk3 snapshot, so the wk3->wk4 delta is a clean paired contrast.
    Both ends need their own spread: comparing a single-pass delta against a measured spread is
    the circularity this whole step exists to remove.

USAGE
    # 1. build the arm seeds (live, once)
    python -m scripts.mart_variance_probe build --persona richard --arm variance
    python -m scripts.mart_variance_probe build --persona dev --arm comparator --weeks 3

    # 2. fire the reps (live, N per arm)
    python -m scripts.mart_variance_probe run --arm variance --reps 5

    # 3. read it
    python -m scripts.mart_variance_probe report
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import utils.config  # noqa: F401  -- load_dotenv side effect: ANTHROPIC/OPENAI/SERPAPI keys
from services.mart.harness.mart import Mart
from services.mart.harness.mart_sim import (
    _feed_coherence,
    _ledger_terms,
    _week_metrics,
    average_logs,
    feed_quality_proxies,
    init_sim,
    step_week,
    taste_alignment,
)

_ROOT = Path(__file__).resolve().parents[2]
_OUT = _ROOT / "evals" / "p9_variance"

# Dev's VERBATIM wk4 typed feedback (board #8) — the only visibly-working signal in Phase 1, and
# therefore the only honest comparator. Kept here, not in the arm builder, so lo/hi differ by
# EXACTLY this.
#
# The first run used "less streetwear, more old-money" and called it the wk4 feedback. It is not:
# it is DEFAULT_SCRIPT[0], the generic pivot script's WEEK-1 string. Two failures followed.
# (1) Applied to a streetwear persona it is a CONTRADICTING pivot — the Marcus pattern, which
# visibly failed — whereas Dev wk4 REINFORCED his lane, which is the entire reason it was the
# known-good comparator. (2) Because the lo seed was also built with DEFAULT_SCRIPT, it already
# carried that pivot, so the hi arm re-applied the same string and the contrast measured "pivot
# weight 1 -> 2" rather than signal vs no signal. Hence the seed guard in run_reps().
WK4_FEEDBACK = "more Japanese streetwear influence, less athletic brands"

# Dev wk4 reinforces; Marcus wk4 contradicts. Recorded so the distinction can't be lost again.
MARCUS_WK4_FEEDBACK = "less rugged workwear, I want more tailored and refined pieces now"

# Richard is NOT a roster persona (the roster is marcus/dev/theo/cole/ava) — he is an INLINE
# profile, which is why his Phase 1 run left no `mart_sim_richard_*.jsonl` and why his reports
# are indistinguishable among the 33 `feed_report_blend_inline_*.html` files. That is board #6
# Problem 18 with a consequence the board didn't state: the P9 baseline cannot be re-read off
# disk. Profile copied verbatim from evals/shopify_sweep/sweep_10persona.py::INLINE["richard"]
# so this arm is the same user the wk7/wk8 swing was observed on.
INLINE_PROFILES: dict[str, dict] = {
    "richard": {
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
    },
}


def _profile_for(persona_id: str) -> dict:
    """Inline profile if we have one, else the roster persona at `warm`."""
    if persona_id in INLINE_PROFILES:
        return dict(INLINE_PROFILES[persona_id])
    from services.mart.harness.personas import get_persona

    return get_persona(persona_id).profile("warm")


# --------------------------------------------------------------------------- #
# arm construction — run ONCE per arm, live
# --------------------------------------------------------------------------- #


async def build_arm(persona_id: str, arm: str, weeks: int, script: list | None = None, **kw) -> Path:
    """Build an arm's seed state and freeze it to disk as a snapshot() blob.

    `kw` threads init_sim's injectable seams (search_fn / need_completer / ...) so the whole
    probe can be smoke-tested offline before it is pointed at live SerpAPI."""
    from services.mart.harness.mart_sim import DEFAULT_SCRIPT

    state = await init_sim(_profile_for(persona_id), **kw)
    script = script if script is not None else DEFAULT_SCRIPT
    for w in range(1, weeks + 1):
        await step_week(state, w, script[w - 1] if w - 1 < len(script) else [])

    mart: Mart = state["mart"]
    _OUT.mkdir(parents=True, exist_ok=True)
    path = _OUT / f"seed_{arm}_{persona_id}_wk{weeks}.json"
    path.write_text(
        json.dumps({"persona_id": persona_id, "arm": arm, "weeks": weeks, "snapshot": mart.snapshot()}),
        encoding="utf-8",
    )
    print(f"[build] {arm}: {persona_id} @ wk{weeks} -> {path} ({path.stat().st_size} bytes)")
    return path


async def derive_hi_arm(lo_seed: Path) -> Path:
    """comparator_hi = the lo snapshot + the wk4 typed feedback, and nothing else.

    Applied with regen_now=False so the feedback lands in the LEDGER only — the rebuild happens
    inside each rep's own drop. Regenerating here would bake ONE search result into the seed and
    every rep would inherit that single pull, which is the confound in miniature."""
    blob = json.loads(lo_seed.read_text(encoding="utf-8"))
    mart = Mart(_profile_for(blob["persona_id"]), state=blob["snapshot"])
    await mart.apply_feedback(WK4_FEEDBACK, regen_now=False)

    path = _OUT / f"seed_comparator_hi_{blob['persona_id']}_wk{blob['weeks'] + 1}.json"
    path.write_text(
        json.dumps(
            {
                "persona_id": blob["persona_id"],
                "arm": "comparator_hi",
                "weeks": blob["weeks"] + 1,
                "derived_from": lo_seed.name,
                "feedback": WK4_FEEDBACK,
                "snapshot": mart.snapshot(),
            }
        ),
        encoding="utf-8",
    )
    print(f"[build] comparator_hi <- {lo_seed.name} + {WK4_FEEDBACK!r} -> {path}")
    return path


# --------------------------------------------------------------------------- #
# reps — N pure drops from ONE frozen seed
# --------------------------------------------------------------------------- #


async def run_reps(seed: Path, reps: int, **kw) -> list[Path]:
    """Fire N pure drops from the frozen seed. Every rep starts from a byte-identical ledger,
    so the ONLY thing varying across reps is the live search."""
    blob = json.loads(seed.read_text(encoding="utf-8"))
    profile = _profile_for(blob["persona_id"])

    # The `lo` arm must carry NO prior signal, or the contrast is not signal-vs-no-signal.
    # The first run built it with DEFAULT_SCRIPT, whose week-1 string is the same pivot the `hi`
    # arm then re-applied — so the measured delta was "pivot weight 1 -> 2" and read as a null.
    # Print the seed ledger every time and refuse a dirty comparator seed outright.
    led = (blob.get("snapshot") or {}).get("ledger") or {}
    dirty = {k: led.get(k) for k in ("toward", "away", "hard_rejections") if led.get(k)}
    print(f"[seed] {blob['arm']} ({blob['persona_id']}) ledger: {dirty or 'EMPTY'}")
    if blob["arm"] == "comparator" and dirty:
        raise SystemExit(
            f"refusing to run: the comparator_lo seed already carries signals {dirty}. "
            "Build it with --weeks 0 so the lo/hi contrast is signal vs NO signal."
        )

    graph_idx = None
    out: list[Path] = []

    for i in range(1, reps + 1):
        mart = Mart(dict(profile), state=blob["snapshot"], **kw)  # <- the freeze
        if graph_idx is None:
            from services.mart.harness.mart_sim import _build_graph_index

            graph_idx = _build_graph_index(None)

        prev_feed = mart.feed
        before = _ledger_terms(mart)
        drop = await mart.commit_drop()  # the PURE drop — no gestures, no feedback

        metrics = _week_metrics(drop["delta"], before, _ledger_terms(mart), mart.feed)
        sig = mart.mart_signals()
        metrics.update(
            taste_alignment(prev_feed, mart.feed, toward=sig["toward"], away=sig["away"], graph_idx=graph_idx)
        )
        metrics.update(feed_quality_proxies(mart.feed, toward=sig["toward"], graph_idx=graph_idx))
        metrics["feed_coherence"] = _feed_coherence(mart.feed)

        path = _OUT / f"rep_{blob['arm']}_{blob['persona_id']}_{i:02d}.jsonl"
        # week=1 so average_logs (which skips week 0) reads every rep as one comparable week
        path.write_text(
            json.dumps({"week": 1, "rep": i, "arm": blob["arm"], "metrics": metrics, "state": mart.state_view()})
            + "\n",
            encoding="utf-8",
        )
        out.append(path)
        n_std = len([e for e in (mart.feed or {}).get("feed", []) or [] if e.get("type") != "look"])
        warn = ""
        if not n_std:
            # An arm whose drop starves (no-repeat window excludes everything sourceable) yields
            # None for every proxy. average_logs then reports that metric as None rather than
            # averaging nothing — but a silently proxy-less arm looks like a completed run, so
            # say it out loud here. [no silent caps]
            warn = "  <-- EMPTY standalone feed: proxies unmeasurable, arm contributes nothing"
        print(
            f"[run] {blob['arm']} rep {i}/{reps}: n_std={n_std} "
            f"graph={metrics.get('graph_brand_share')} onlane={metrics.get('onlane_brand_share')} "
            f"coherence={metrics.get('feed_coherence')}{warn}"
        )
    return out


# --------------------------------------------------------------------------- #
# read — mean/SD per arm, effect size, and the minimum detectable effect
# --------------------------------------------------------------------------- #

# Two independent arms of n=5 -> df = 2n-2 = 8. Two-sided alpha .05, power .80.
#   t(.975, 8) = 2.306   t(.80, 8) = 0.889
# MDE = (t_alpha + t_beta) * SD_pooled * sqrt(2/n)  ->  ~2.02 * SD_pooled at n=5.
_T_ALPHA_DF8 = 2.306
_T_BETA_DF8 = 0.889


def mde_multiplier(n: int) -> float:
    """How many pooled SDs an effect must span to be detectable at this n. At n=5 it is ~2.02 —
    i.e. the design can only see effects about TWICE the run-to-run noise. Stated up front so a
    null result reads as 'underpowered', not as 'no effect'."""
    return (_T_ALPHA_DF8 + _T_BETA_DF8) * (2.0 / n) ** 0.5


def required_n(delta: float, pooled_sd: float) -> int | None:
    """Runs PER ARM needed to detect an effect of this size at alpha .05 / power .80.

    `n = 2(z_a + z_b)^2 / d^2` with d = |delta| / pooled_sd, using the normal approximation
    (1.96 + 0.84). This turns "below MDE" into an actionable number instead of a dead end.

    Rough by construction: both delta and pooled_sd are estimated from 5 runs each, so d is
    itself noisy and this is an order-of-magnitude read, not a sample-size guarantee. Returns
    None for a zero observed effect — no finite n detects an effect of exactly zero."""
    if not pooled_sd or not delta:
        return None
    d = abs(delta) / pooled_sd
    return max(2, int(2 * (1.96 + 0.84) ** 2 / d**2 + 0.5))


def report() -> dict:
    arms: dict[str, list[Path]] = {}
    for f in sorted(_OUT.glob("rep_*.jsonl")):
        # Group by the `arm` RECORDED IN THE RECORD, never by parsing the filename: splitting
        # `rep_comparator_hi_dev_01.jsonl` on "_" yields "comparator" for both comparator arms
        # and silently pools lo+hi into one n=10 arm — which would erase the very contrast the
        # probe exists to measure, while still printing a confident-looking mean and SD.
        rec = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
        arms.setdefault(str(rec.get("arm") or "unknown"), []).append(f)
    if not arms:
        print(f"no reps found under {_OUT}")
        return {}

    out: dict = {}
    for arm, paths in arms.items():
        out[arm] = average_logs(paths)
        print(f"\n=== arm {arm}  (n={out[arm]['runs']}) ===")
        wk = out[arm]["weeks"][0] if out[arm]["weeks"] else {}
        for m in ("graph_brand_share", "onlane_brand_share", "feed_coherence", "change_rate"):
            d = wk.get(m)
            if d:
                sd = f"{d['sd']:.4f}" if d["sd"] is not None else "n/a"
                print(f"  {m:<20} mean={d['mean']:<8} sd={sd:<8} values={d['values']}")

    lo, hi = out.get("comparator"), out.get("comparator_hi")
    if lo and hi:
        print("\n=== signal effect vs noise ===")
        n = min(lo["runs"], hi["runs"])
        mult = mde_multiplier(n)
        for m in ("graph_brand_share", "onlane_brand_share", "feed_coherence"):
            a, b = lo["weeks"][0].get(m), hi["weeks"][0].get(m)
            # The lo/hi contrast does NOT need the variance arm. Requiring it here silently
            # dropped `onlane_brand_share` — the variance arm reads None for it, because Richard's
            # seed has no `toward` terms and on-lane is unmeasurable without a style direction.
            # That is exactly the metric the wk4 feedback was supposed to move.
            if not (a and b and a["sd"] is not None and b["sd"] is not None):
                continue
            pooled = (((a["n"] - 1) * a["sd"] ** 2 + (b["n"] - 1) * b["sd"] ** 2) / (a["n"] + b["n"] - 2)) ** 0.5
            delta = b["mean"] - a["mean"]
            mde = mult * pooled
            verdict = "DETECTABLE" if abs(delta) >= mde else "below MDE — underpowered, not 'no effect'"
            need = required_n(delta, pooled)
            need_s = "n/a (zero observed effect)" if need is None else f"~{need}/arm"
            print(f"  {m:<20} delta={delta:+.4f}  pooled_sd={pooled:.4f}  MDE={mde:.4f}  -> {verdict}")
            print(f"  {'':<20} to detect an effect THIS size at power .80: {need_s}")
        print(
            "\n  CAVEAT: with 7 standalone items a share metric only takes multiples of 1/7 (.1429).\n"
            "  An SD from 5 such draws is coarse, and an SD of exactly 0 is a quantization artifact,\n"
            "  not evidence of a deterministic arm — it makes pooled_sd (and so the MDE) OPTIMISTIC.\n"
            "  Every 'below MDE' above is therefore a conservative reading: the true bar is higher."
        )
    return out


# --------------------------------------------------------------------------- #


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="build + freeze an arm seed (live, once)")
    b.add_argument("--persona", required=True)
    b.add_argument("--arm", required=True, choices=["variance", "comparator"])
    b.add_argument("--weeks", type=int, default=0)

    r = sub.add_parser("run", help="fire N pure drops from a frozen seed (live)")
    r.add_argument("--seed", required=True, help="path to a seed_*.json")
    r.add_argument("--reps", type=int, default=5)

    d = sub.add_parser("derive-hi", help="comparator_hi = comparator_lo + the wk4 typed feedback")
    d.add_argument("--seed", required=True)

    sub.add_parser("report", help="mean/SD per arm + effect size vs the minimum detectable effect")

    a = ap.parse_args()
    if a.cmd == "build":
        asyncio.run(build_arm(a.persona, a.arm, a.weeks))
    elif a.cmd == "derive-hi":
        asyncio.run(derive_hi_arm(Path(a.seed)))
    elif a.cmd == "run":
        asyncio.run(run_reps(Path(a.seed), a.reps))
    else:
        report()


if __name__ == "__main__":
    main()
