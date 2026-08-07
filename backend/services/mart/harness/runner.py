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
            }
        )

    # Aggregate by axis and by intent.
    axis_names = [
        "retrieval_correctness",
        "constraint_satisfaction",
        "taste_alignment",
        "junk_rate",
        "allowlist_compliance",
        "legitimacy",
        "link_validity",
    ]
    by_axis_mean = {ax: _mean([s["axis_scores"].get(ax) for s in per_spec]) for ax in axis_names}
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
        "by_intent": by_intent,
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
