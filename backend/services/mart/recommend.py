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
import re
from typing import Any

from services.mart.garment_vocab import GARMENT_NOUNS, detected_color, first_garment_noun

# The shipping config — the string the feed/preview paths also lock to (see
# harness/engine.py ENGINE_CONFIGS). brand gate + constraint filter + fit rules.
_SHIP_CONFIG = "brand_gate_filtered"

# Major multi-brand retailers — used only as a dedup tie-break (prefer a trusted
# retailer over a marketplace listing of the same product). Not exhaustive; a miss
# just falls through to the lowest-price tie-break.
_MAJOR_RETAILERS: tuple[str, ...] = (
    "nordstrom",
    "ssense",
    "end.",
    "endclothing",
    "mr porter",
    "mrporter",
    "mytheresa",
    "matchesfashion",
    "zappos",
    "huckberry",
    "backcountry",
    "rei",
    "todd snyder",
    "j.crew",
    "jcrew",
    "uniqlo",
    "everlane",
    "bloomingdale",
)

# Title tokens that mark the end of a leading brand phrase (gender/section words).
_PRODUCT_BOUNDARY = re.compile(r"^(?:men'?s|women'?s|mens|womens|unisex|kids?)$", re.IGNORECASE)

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


def _brand_prefix(title: str) -> str:
    """Last-resort brand guess: the 1-2 leading title tokens before a gender/section
    word or a garment noun. "Timberland Men's Premium 6 Boot" -> "Timberland"."""
    out: list[str] = []
    for tok in title.split():
        low = tok.lower().strip(".,'\"")
        if _PRODUCT_BOUNDARY.match(low):
            break
        base = low[:-1] if low.endswith("s") else low
        if low in GARMENT_NOUNS or base in GARMENT_NOUNS:
            break
        out.append(tok)
        if len(out) >= 2:
            break
    return " ".join(out).strip(" -|").strip()


def _resolve_brand(p: Any) -> str:
    """Replace the retailer-as-brand with the real brand.

    (a) brand-graph match on the title -> canonical full_name; (b) else a leading-token
    prefix heuristic; (c) else the raw source (retailer) as a last resort.
    """
    title = (getattr(p, "title", "") or "").strip()
    if title:
        try:
            from services.fashion.brand_graph import get_brand_graph

            hits = get_brand_graph().detect_brands_in_text(title, max_brands=1)
            if hits:
                name = str(hits[0].get("full_name") or hits[0].get("brand") or "").strip()
                if name:
                    return name
        except Exception:
            pass  # brand graph is best-effort enrichment, never fatal
        prefix = _brand_prefix(title)
        if prefix:
            return prefix
    return (getattr(p, "source", "") or "").strip()


def _is_major(p: Any) -> bool:
    blob = f"{getattr(p, 'source', '') or ''} {getattr(p, 'domain', '') or ''}".lower()
    return any(r in blob for r in _MAJOR_RETAILERS)


def _pick_winner(a: Any, b: Any) -> Any:
    """Dedup tie-break: a trusted major retailer beats a marketplace; else lower price."""
    a_major, b_major = _is_major(a), _is_major(b)
    if a_major != b_major:
        return a if a_major else b
    pa = a.price_amount if a.price_amount is not None else float("inf")
    pb = b.price_amount if b.price_amount is not None else float("inf")
    return a if pa <= pb else b


def _dedup(products: list[Any]) -> list[Any]:
    """Collapse the same product surfaced by multiple retailers.

    Groups by (resolved_brand, detected_color, first_garment_noun) — looser than full-
    title matching (which is too brittle across retailer title formats), but color keeps
    distinct colorways apart. Two same-color/same-category models of one brand may merge;
    over-dedup beats showing the same boot 3x. First-seen order is preserved.
    """
    winners: dict[tuple[str, str, str], int] = {}
    result: list[Any] = []
    for p in products:
        title = getattr(p, "title", "") or ""
        key = (str(getattr(p, "brand", "") or "").lower(), detected_color(title), first_garment_noun(title))
        if not any(key):  # no signal to group on — keep as-is
            result.append(p)
            continue
        if key in winners:
            idx = winners[key]
            result[idx] = _pick_winner(result[idx], p)
        else:
            winners[key] = len(result)
            result.append(p)
    return result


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
    # Problem 2/3: fix retailer-as-brand, then collapse cross-retailer duplicates —
    # BOTH before the top_n slice so we don't slice a list full of dups. Product is a
    # non-frozen dataclass, so brand is enriched in place.
    for p in products:
        p.brand = _resolve_brand(p)
    products = _dedup(products)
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
