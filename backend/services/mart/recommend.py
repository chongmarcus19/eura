"""Conversational product recommendation — coaching's entry to Mart.

This is the FIRST production caller of the calibrated retrieval engine. Until now
the engine (`harness/engine.py`) was real product logic exercised only by the eval
harness (runner/grader/MCP). Coaching's shop handler builds a need from the live
user model — taste identity + gender + an optional budget parsed from the utterance
— and calls `recommend_products`, which runs it through the LOCKED shipping config
(`brand_gate_filtered`): brand gate + constraint filter + knowledge-layer fit rules.
Same engine the harness A/Bs, here invoked for real instead of by the simulation.

The engine files stay under `harness/` on purpose — relocating them would disturb
the locked frozen fixtures (a billable re-record) for no functional gain. This
module is the clean seam between coaching and that engine; the simulation
(runner/grader/MCP) stays behind.
"""

from __future__ import annotations

import asyncio
from typing import Any

# The shipping config — the string the feed/preview paths also lock to (see
# harness/engine.py ENGINE_CONFIGS). brand gate + constraint filter + fit rules.
_SHIP_CONFIG = "brand_gate_filtered"

# Lazily-built real search function (SerpAPI-backed SearchService). Cached so a
# coaching turn doesn't reconstruct the service every call.
_search_fn: Any = None


def _get_search_fn() -> Any:
    global _search_fn
    if _search_fn is None:
        from services.mart.harness.engine import default_search_fn

        _search_fn = default_search_fn()
    return _search_fn


def _card(p: Any) -> dict[str, Any]:
    """Trim a normalized engine Product to the fields a coaching card needs."""
    return {
        "title": p.title,
        "brand": p.brand,
        "price": p.raw_price,
        "source": p.source,
        "image_url": p.image_url,
        "product_url": p.product_url,
    }


async def recommend_products(
    query: str,
    *,
    taste_identity: str = "",
    gender: str = "men",
    budget_max: float | None = None,
    currency: str = "USD",
    category: str = "",
    top_n: int = 5,
) -> list[dict[str, Any]]:
    """Find on-taste, in-budget, gender-correct products for a conversational ask.

    Builds a VOUCHED ProductSpec from the live user model and runs it through the
    locked shipping engine. Returns up to `top_n` normalized product dicts
    (title, brand, price, source, image_url, product_url). Vouched intent so the
    brand gate steers toward brands Eura vouches for (open intent would bypass it
    to raw results). `gender` defaults to "men" for the men-first launch — the
    live user model has no gender column yet.

    The engine's search call is synchronous (requests/SerpAPI); it's offloaded to
    a thread so the coaching event loop stays free — mirrors runner.run_spec.
    """
    from services.mart.harness.engine import run_spec_through_engine
    from services.mart.harness.specs import ProductSpec

    user_context: dict[str, Any] = {}
    if taste_identity:
        user_context["taste_identity"] = taste_identity
    if gender in ("men", "women"):
        user_context["gender"] = gender

    constraints: dict[str, Any] = {}
    if budget_max:
        constraints["budget_max"] = budget_max
        constraints["currency"] = currency

    spec = ProductSpec(
        spec_id="conversational",
        query=query,
        intent="vouched",
        constraints=constraints,
        user_context=user_context,
        category=category,
    )

    products = await asyncio.to_thread(run_spec_through_engine, spec, _SHIP_CONFIG, _get_search_fn())
    return [_card(p) for p in products[: max(1, top_n)]]
