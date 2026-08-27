"""Runner — orchestration the MCP surface wraps.

    run_spec(spec, config)              one spec -> graded result + raw output
    run_spec_set(set_id, config)        a batch -> aggregate scores
    compare_engines(set_id, a, b)       side-by-side per-axis deltas (the A/B)
    inspect_result(result_id)           full breakdown of one run

All four are import-clean and take an injectable search_fn (real SearchService by
default, fake in tests). Taste judging (LLM) and link resolution (network) are
opt-in flags so a fully offline/deterministic run is the default for unit tests.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from services.mart.harness import grader
from services.mart.harness.engine import (
    SearchFn,
    resolve_config,
    run_spec_through_engine,
)
from services.mart.harness.specs import ProductSpec, get_spec_set


def _engine_search_fn() -> SearchFn:
    """The DEFAULT search_fn when a caller injects none — resolved through the retrieval
    factory (EURA_RETRIEVAL_ENGINE) rather than hardcoded to SerpAPI.

    With the flag unset this returns the SerpAPI retriever, which wraps this module's own
    `default_search_fn`, so behaviour is unchanged. Critically, an INJECTED search_fn still
    wins: the frozen A/B harness, the fixture recorder and every test pass their own `fn`,
    so none of them are routed through the flag and the recorded baselines cannot move.
    """
    from services.mart.retrieval import get_search_fn

    return get_search_fn()


logger = logging.getLogger(__name__)

# Axes that MOVE a score, and axes that are reported and weigh nothing. `link_validity` is
# unweighted by long-standing design (network-dependent, see grader._WEIGHTS);
# `allowlist_compliance` is unweighted because it measures graph MEMBERSHIP rather than brand
# QUALITY and made 30% of the vouched score "did we curate it" (`4c16050f`).
_WEIGHTED_AXES: tuple[str, ...] = (
    "retrieval_correctness",
    "constraint_satisfaction",
    "taste_alignment",
    "junk_rate",
    "legitimacy",
)
# Reported, weighs nothing — for three different reasons, which is why they are commented
# individually rather than treated as one bucket:
#   allowlist_compliance — measures graph MEMBERSHIP, not brand quality (`4c16050f`).
#   link_validity        — network-dependent; excluded by long-standing design.
#   price_sanity         — NEW and deliberately unweighted ON ARRIVAL. It is a real quality
#       signal and it is the provenance-independent one this workstream needed, but adding a
#       weighted axis re-scores every historical run and breaks comparability with the locked
#       `brand_gate_filtered` baseline (the +0.083/+0.075 pinned in engine.py) — the exact
#       hazard the coverage guard below exists to catch. It ships as a reported axis and as a
#       hard FLOOR (a widening step that lowers it is reverted), and weighting it is a separate
#       decision that requires a re-baseline. Same discipline `legitimacy` was held to before it
#       earned its 0.30.
_DIAGNOSTIC_AXES: tuple[str, ...] = ("allowlist_compliance", "link_validity", "price_sanity")
_ALL_AXES: tuple[str, ...] = _WEIGHTED_AXES + _DIAGNOSTIC_AXES

# Bounded in-process cache so inspect_result() can re-open a recent run.
_RESULTS: dict[str, dict[str, Any]] = {}
_RESULT_ORDER: list[str] = []
_MAX_RESULTS = 500


def _store(result: dict[str, Any]) -> None:
    rid = result["result_id"]
    _RESULTS[rid] = result
    _RESULT_ORDER.append(rid)
    while len(_RESULT_ORDER) > _MAX_RESULTS:
        evicted = _RESULT_ORDER.pop(0)
        _RESULTS.pop(evicted, None)


async def run_spec(
    spec: ProductSpec,
    config: str | dict[str, Any] | Any = "raw_serpapi",
    *,
    search_fn: SearchFn | None = None,
    with_taste: bool = True,
    check_links: bool = False,
    judge_fn: Any = None,
    resolve_brands: bool = False,
    local_policy: str = "alternate",
) -> dict[str, Any]:
    """Run one spec through one engine config and grade all axes. `judge_fn` (optional)
    injects a frozen taste judge for a deterministic taste axis.

    `resolve_brands` (CD R2 Pass D2, default OFF) rewrites each `Product.brand` from the
    retailer-as-brand value to the real brand (`brands.resolve_brand`) right after search and
    BEFORE grading, so max_per_brand + dedup downstream cap on the true brand (a Taylor Stitch
    listing via Huckberry no longer counts as "Huckberry"). Only the FEED path opts in
    (build_feed); the A/B harness (run_spec_set/compare_engines) leaves it OFF so the frozen
    taste fixtures — whose cache key is the taste prompt, which embeds `p.brand` — stay
    byte-identical. The grader's allowlist/legitimacy axes already resolve brand independently
    via their own detect_brands_in_text fallback, so pre-resolving here changes their scores by
    nothing (see grader.grade_allowlist / _legitimacy_for)."""
    cfg = resolve_config(config)
    fn = search_fn or _engine_search_fn()
    counters: dict[str, Any] = {}

    # Shopify Local Product Index (board #1): when enabled, wrap the search_fn so each
    # per-need search also returns matching brand-direct local_products rows, merged into
    # the engine's raw pool. Local rows then flow through the ENTIRE untouched per-need
    # pipeline + blend, exactly like a SerpAPI row. Flag-gated OFF by default, so the frozen
    # A/B harness / shop-eval fixtures are byte-identical (they never set the flag).
    from services.shopify.feed_hook import augment_search_fn
    from services.shopify.feed_hook import is_enabled as _local_index_enabled

    _local_on = _local_index_enabled()
    if _local_on:
        # local_policy is the surface's EXPLICIT merge policy (CD board id 37): build_feed passes
        # "alternate" (standalone C1), looks_resolver passes the looks policy. Never inferred here.
        fn = augment_search_fn(fn, spec, counters=counters, policy=local_policy)

    # The search call is sync (requests); keep the event loop free.
    products = await asyncio.to_thread(run_spec_through_engine, spec, cfg, fn, counters=counters)

    if _local_on:
        # Instrumentation (spec §11): how many injected local candidates survived the
        # per-need pipeline (gender/constraint/fit/source-quality/grader) into this result.
        # R3 Pass D (P-D5): via the shared `is_local_product` rather than a second hand-written
        # prefix test — see that function for why the duplicate was the risk.
        from services.shopify.feed_hook import is_local_product

        counters.setdefault("shopify_local", {})["survived"] = sum(1 for p in products if is_local_product(p))

    if resolve_brands:
        # Mirrors recommend.py's per-product brand fix; Product is a non-frozen dataclass, so
        # brand is enriched in place before any downstream stage (grading, dedup, max_per_brand).
        from services.mart.harness.brands import resolve_brand

        for p in products:
            p.brand = resolve_brand(p)

    axes = [
        grader.grade_retrieval(products, spec),
        grader.grade_constraints(products, spec),
        grader.grade_junk(products),
        grader.grade_price_sanity(products, spec),
        grader.grade_allowlist(products),
        grader.grade_legitimacy(products),
        grader.grade_links(products, check_links=check_links),
    ]
    if with_taste:
        axes.append(await grader.grade_taste(products, spec, judge_fn=judge_fn))

    aggregate = grader.aggregate(axes, spec.intent)
    result = {
        "result_id": uuid.uuid4().hex[:12],
        "spec_id": spec.spec_id,
        "intent": spec.intent,
        "query": spec.query,
        "engine_config": cfg.describe(),
        "axes": {a.name: {"applicable": a.applicable, "score": a.score, "detail": a.detail} for a in axes},
        "aggregate": aggregate,
        "counters": counters,
        "n_results": len(products),
        "products": [p.to_dict() for p in products],
    }
    _store(result)
    return result


def _axis_scores(result: dict[str, Any]) -> dict[str, float | None]:
    return {name: ax["score"] for name, ax in result["axes"].items()}


def _mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return (sum(vals) / len(vals)) if vals else None


async def run_spec_set(
    set_id: str,
    config: str | dict[str, Any] | Any = "raw_serpapi",
    *,
    search_fn: SearchFn | None = None,
    with_taste: bool = True,
    check_links: bool = False,
    specs: list[ProductSpec] | None = None,
    judge_fn: Any = None,
) -> dict[str, Any]:
    """Run a batch (sequential — SerpAPI rate-friendly) and aggregate scores."""
    batch = specs if specs is not None else get_spec_set(set_id)
    fn = search_fn or _engine_search_fn()

    per_spec: list[dict[str, Any]] = []
    result_ids: list[str] = []
    total_search_calls = 0
    for spec in batch:
        res = await run_spec(
            spec, config, search_fn=fn, with_taste=with_taste, check_links=check_links, judge_fn=judge_fn
        )
        result_ids.append(res["result_id"])
        total_search_calls += res["counters"].get("search_calls", 0)
        per_spec.append(
            {
                "spec_id": spec.spec_id,
                "intent": spec.intent,
                "result_id": res["result_id"],
                "overall": res["aggregate"]["overall"],
                "axis_scores": _axis_scores(res),
                "n_results": res["n_results"],
                # Carried up so a comparison can prove both arms were graded on the SAME axes.
                # `weight_coverage` is how much of the intended weight was actually gradeable;
                # `weighted_axes` names which ones. See `applicable_axes` on the return.
                "weight_coverage": res["aggregate"].get("weight_coverage"),
                "weighted_axes": sorted(res["aggregate"].get("weighted_axes") or {}),
            }
        )

    # Aggregate by axis and by intent.
    #
    # TWO LISTS, AND THE SPLIT IS THE POINT. `_WEIGHTED_AXES` are the axes that move a score;
    # `_DIAGNOSTIC_AXES` are reported and weigh nothing. Both still land in `by_axis_mean` so
    # nothing that reads this dict loses a key — the separation is carried alongside, in
    # `diagnostic_axes`, for renderers and for `compare_engines`' delta block.
    #
    # WHY IT MATTERS HERE AND NOT ONLY IN THE GRADER: `allowlist_compliance` has carried zero
    # weight since `4c16050f`, but it renders as a headline per-axis delta row exactly like a
    # weighted axis. Any change that widens the feed beyond the curated graph — which is the
    # whole point of the brand-diversity work — drives this number DOWN by construction, and a
    # reader scanning `by_axis_delta` sees a large negative next to six real axes. That is a
    # diagnostic reporting the opposite of the truth about the change that succeeded.
    by_axis_mean = {ax: _mean([s["axis_scores"].get(ax) for s in per_spec]) for ax in _ALL_AXES}
    by_intent: dict[str, Any] = {}
    for intent in ("open", "vouched"):
        rows = [s for s in per_spec if s["intent"] == intent]
        if rows:
            by_intent[intent] = {
                "n": len(rows),
                "mean_overall": _mean([s["overall"] for s in rows]),
            }

    return {
        "set_id": set_id,
        "engine_config": resolve_config(config).describe(),
        "n_specs": len(batch),
        "mean_overall": _mean([s["overall"] for s in per_spec]),
        "by_axis_mean": by_axis_mean,
        "diagnostic_axes": list(_DIAGNOSTIC_AXES),
        "by_intent": by_intent,
        # The gradeable-weight footprint of this run. `mean_weight_coverage` below 1.0 means some
        # axis went `applicable=False` and `aggregate` renormalized onto the rest — the score is
        # then a different quantity than a full-coverage score, and comparing the two is a
        # category error. `applicable_axes` is the union of what actually scored.
        "mean_weight_coverage": _mean([s.get("weight_coverage") for s in per_spec]),
        "applicable_axes": sorted({ax for s in per_spec for ax in (s.get("weighted_axes") or [])}),
        "total_search_calls": total_search_calls,
        "per_spec": per_spec,
        "result_ids": result_ids,
    }


async def compare_engines(
    set_id: str,
    config_a: str | dict[str, Any] | Any,
    config_b: str | dict[str, Any] | Any,
    *,
    search_fn: SearchFn | None = None,
    with_taste: bool = True,
    check_links: bool = False,
    judge_fn: Any = None,
) -> dict[str, Any]:
    """Run the same spec set through two configs; report per-axis deltas (b - a).
    This is the harness's headline use case — settling each W1 change by a number.
    Pass a frozen search_fn + judge_fn for a fully deterministic A/B."""
    fn = search_fn or _engine_search_fn()
    run_a = await run_spec_set(
        set_id, config_a, search_fn=fn, with_taste=with_taste, check_links=check_links, judge_fn=judge_fn
    )
    run_b = await run_spec_set(
        set_id, config_b, search_fn=fn, with_taste=with_taste, check_links=check_links, judge_fn=judge_fn
    )

    def _delta(x: float | None, y: float | None) -> float | None:
        return (y - x) if (x is not None and y is not None) else None

    axis_delta = {
        ax: _delta(run_a["by_axis_mean"].get(ax), run_b["by_axis_mean"].get(ax)) for ax in run_a["by_axis_mean"]
    }

    # COMPARABILITY GUARD. `aggregate` renormalizes over whatever axes were gradeable, so if an
    # axis goes `applicable=False` on one arm only, the two "overall" numbers are means over
    # different weight sets and their difference means nothing.
    #
    # THIS IS NOT HYPOTHETICAL AND IT IS THE LIKELIEST WAY THIS HARNESS LIES. `build_taste_prompt`
    # embeds the top-3 products' brand, price and source, and a frozen taste fixture is keyed on
    # that prompt STRING. So any change that reorders results — which is what a retrieval change
    # IS — misses the taste fixture, and `taste_alignment` (0.40 of the vouched weight, plus the
    # `garment_gate` multiplier) silently drops out on the changed arm only. The score moves, the
    # denominator moved with it, and nothing in the output said so.
    #
    # Reported, not raised: `compare_engines` is also used for exploratory arms where partial
    # coverage is expected. The caller decides; it can no longer decide by accident.
    a_axes, b_axes = run_a["applicable_axes"], run_b["applicable_axes"]
    a_cov, b_cov = run_a["mean_weight_coverage"], run_b["mean_weight_coverage"]
    comparable = a_axes == b_axes
    coverage = {
        "comparable": comparable,
        "a_applicable_axes": a_axes,
        "b_applicable_axes": b_axes,
        "a_mean_weight_coverage": a_cov,
        "b_mean_weight_coverage": b_cov,
    }
    if not comparable:
        only_a = sorted(set(a_axes) - set(b_axes))
        only_b = sorted(set(b_axes) - set(a_axes))
        coverage["warning"] = (
            f"axis sets differ (a-only={only_a}, b-only={only_b}) — mean_overall_delta compares "
            f"means over different weight sets and is NOT interpretable. Most likely cause: a "
            f"frozen taste fixture missed because the result ordering changed."
        )
        logger.warning("compare_engines: %s", coverage["warning"])
    a_by_spec = {s["spec_id"]: s for s in run_a["per_spec"]}
    per_spec_delta = []
    for s in run_b["per_spec"]:
        a = a_by_spec.get(s["spec_id"])
        if a is None:
            continue
        per_spec_delta.append(
            {
                "spec_id": s["spec_id"],
                "intent": s["intent"],
                "overall_delta": _delta(a["overall"], s["overall"]),
                "a_overall": a["overall"],
                "b_overall": s["overall"],
            }
        )

    return {
        "set_id": set_id,
        "config_a": run_a["engine_config"],
        "config_b": run_b["engine_config"],
        "mean_overall_delta": _delta(run_a["mean_overall"], run_b["mean_overall"]),
        "by_axis_delta": axis_delta,
        "diagnostic_axes": list(_DIAGNOSTIC_AXES),
        "coverage": coverage,
        "per_spec_delta": per_spec_delta,
        "run_a_summary": {"mean_overall": run_a["mean_overall"], "by_axis_mean": run_a["by_axis_mean"]},
        "run_b_summary": {"mean_overall": run_b["mean_overall"], "by_axis_mean": run_b["by_axis_mean"]},
    }


def inspect_result(result_id: str) -> dict[str, Any]:
    """Full stored breakdown of one run (raw products + per-axis scoring + why)."""
    res = _RESULTS.get(result_id)
    if res is None:
        return {
            "error": f"unknown result_id {result_id!r}; it may have been evicted "
            f"({len(_RESULTS)} cached, cap {_MAX_RESULTS})"
        }
    return res
