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
        from utils.config import EURA_SHOP_SERPAPI_MAX_RETRIES, EURA_SHOP_SERPAPI_TIMEOUT

        # Voice-scoped budget: fail fast (5s/1 by default) so a slow SerpAPI call
        # can't blow the spoken-response cap. The feed/fixture paths build their own
        # SearchService at the global 15s/2 default — untouched.
        _search_fn = default_search_fn(timeout=EURA_SHOP_SERPAPI_TIMEOUT, max_retries=EURA_SHOP_SERPAPI_MAX_RETRIES)
    return _search_fn


def _card(p: Any) -> dict[str, Any]:
    """Trim a normalized engine Product to the fields a coaching card needs.

    `immersive_token` rides along so the retailer-link enrichment can resolve the
    real store URL; it's popped from the card before it's returned to the handler.
    """
    return {
        "title": p.title,
        "brand": p.brand,
        "price": p.raw_price,
        "source": p.source,
        "image_url": p.image_url,
        "product_url": p.product_url,
        "category": getattr(p, "category", "") or "",
        "immersive_token": getattr(p, "immersive_token", "") or "",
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
    resolve_links: bool = True,
    link_resolver: Any = None,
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

    `resolve_links` (board #133, default ON) repoints each surfaced item's URL from
    Google's intermediate page to the real retailer via the Immersive Product API,
    and swaps in a side-profile thumbnail for footwear. It is token-gated and
    graceful: items without a token (mock/test data) or on any failure keep the
    existing Google link, so it's a safe no-op offline. Pass `link_resolver` to
    inject a fake in tests.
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

    # v1: skip the open-web requery fallback on the voice path (a 2nd sequential
    # SerpAPI call); gated by EURA_SHOP_REQUERY_ENABLED (default OFF). The engine
    # default stays True, so feed/eval/frozen fixtures are unaffected.
    from utils.config import EURA_SHOP_REQUERY_ENABLED

    products = await asyncio.to_thread(
        run_spec_through_engine,
        spec,
        _SHIP_CONFIG,
        _get_search_fn(),
        allow_requery=EURA_SHOP_REQUERY_ENABLED,
    )
    cards = [_card(p) for p in products[: max(1, top_n)]]
    # Items carry the spec category for the footwear thumbnail heuristic.
    for c in cards:
        if not c.get("category"):
            c["category"] = category
    if resolve_links:
        from services.mart.retailer_links import default_link_resolver, resolve_retailer_links

        await resolve_retailer_links(cards, resolver=link_resolver or default_link_resolver())
    for c in cards:
        c.pop("immersive_token", None)
    return cards
