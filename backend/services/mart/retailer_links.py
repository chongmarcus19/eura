"""Post-select retailer-link + thumbnail enrichment (board #133).

The `url` on a feed/shop item is SerpAPI's `product_link` — Google's intermediate
shopping page, NOT the retailer. Marcus wants the real store URL (and it's a
prerequisite for affiliate rewriting: Skimlinks/Sovrn match on merchant URLs, not
Google redirects). SerpAPI's `google_shopping` engine doesn't return a direct link
in `shopping_results`, but each result carries an `immersive_product_page_token`;
calling the Immersive Product API with it returns `product_results.stores[].link`
(direct retailer URLs) plus `product_results.thumbnails[]` (alternate angles).

This module runs that resolution as a GATED, POST-SELECT pass over ONLY the final
8-10 surfaced items (not the full result set), so cost is bounded (~1 extra SerpAPI
call per surfaced item). It is deliberately decoration: it rewrites `url`/`image_url`
and never touches which items were selected or their scores, so the locked gate
measurement (frozen fixtures, compare_engines) is untouched — those paths don't run
the feed/shop assembly this hooks into.

Safety invariants:
  * Per-item graceful: any missing token / resolver failure / empty response leaves
    that item byte-identical (falls back to the existing Google product_link).
  * Work only happens for an item with a non-empty `immersive_token` AND a truthy
    resolver. Mock/fixture/test data has no token, so this is a no-op offline even
    when enabled by default.

Bundled fix #2 (shoe thumbnails): for footwear, Google's primary thumbnail is often
a front/3-4 angle; the Immersive thumbnails usually include a side profile. We pick a
non-primary thumbnail for footwear. This is a fragile heuristic (accepted per board
#133) — the user lands on the real product page with all angles regardless. Note the
Immersive thumbnails are gstatic `encrypted-tbn` URLs (hotlink-protected), so they
render only via the base64-baking paths (stash/report download server-side), not via
direct-URL embeds.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

# A resolver maps an immersive_product_page_token to a normalized
# {"link": str, "thumbnails": list[str]} (or None when it can't resolve).
LinkResolver = Callable[[str], dict[str, Any] | None]

# Canonical footwear category slugs (board #133 #2 targets these for the thumb swap).
FOOTWEAR_CATEGORIES = {
    "sneakers",
    "streetwear_sneakers",
    "boots",
    "boots_dress_shoes",
    "dress_shoes",
    "shoes",
    "sandals",
    "loafers",
    "clogs",
}

# Title-keyword fallback for the footwear check (conversational shop often has no
# category slug — the spec.category is "" — so detect from the product title too).
# Deliberately EXCLUDES ambiguous terms that name both a shoe and a garment/fabric:
# "oxford" (oxford-cloth shirt), "derby", "chelsea" — real footwear still matches via
# "boot"/"chukka"/"loafer"/etc. (a chelsea/derby boot carries "boot"). Verified live:
# "oxford cloth button-down shirt" was wrongly getting a footwear thumbnail swap.
_FOOTWEAR_WORDS = (
    "boot",
    "sneaker",
    "shoe",
    "loafer",
    "sandal",
    "trainer",
    "chukka",
    "clog",
    "moccasin",
    "slipper",
)

_MAX_CONCURRENCY = 8


def _is_footwear(item: dict[str, Any]) -> bool:
    cat = (item.get("category") or "").strip().lower()
    if cat in FOOTWEAR_CATEGORIES:
        return True
    title = (item.get("title") or "").lower()
    return any(w in title for w in _FOOTWEAR_WORDS)


def default_link_resolver() -> LinkResolver | None:
    """SerpAPI-backed resolver, or None when there's no API key.

    A None resolver makes `resolve_retailer_links` a no-op — so an enabled-by-default
    enrichment degrades to current behavior in keyless environments (CI, dev without a
    key) with no special-casing at the call sites.
    """
    from services.mart.search_service import SearchService

    svc = SearchService()
    if not svc.api_key:
        return None
    return svc.resolve_immersive


async def resolve_retailer_links(
    items: list[dict[str, Any]],
    *,
    resolver: LinkResolver | None,
    max_concurrency: int = _MAX_CONCURRENCY,
) -> list[dict[str, Any]]:
    """Enrich final surfaced items in place with the real retailer URL (+ footwear thumb).

    `items` are display dicts that each carry an `immersive_token` and a `url` and/or
    `product_url` plus an `image_url` (and optionally `title`/`category` for the
    footwear heuristic). Each item is mutated in place and the list is returned.
    Resolutions run concurrently (off-thread; the resolver is sync `requests`).

    A resolved item gains `retailer_url` (the verification marker) and has its `url` /
    `product_url` repointed to the store link. Anything that fails or lacks a token is
    left exactly as it was (graceful fallback to the Google product_link).
    """
    if not resolver or not items:
        return items

    sem = asyncio.Semaphore(max(1, max_concurrency))

    async def _one(item: dict[str, Any]) -> None:
        token = (item.get("immersive_token") or "").strip()
        if not token:
            return
        async with sem:
            try:
                resolved = await asyncio.to_thread(resolver, token)
            except Exception as e:  # never let one bad item break the feed
                logger.warning("retailer-link resolve failed: %s", e)
                return
        if not resolved:
            return

        link = (resolved.get("link") or "").strip()
        if link:
            if "url" in item:
                item["url"] = link
            item["product_url"] = link
            item["retailer_url"] = link  # explicit marker so reports can show resolved-vs-fallback

        thumbs = [t for t in (resolved.get("thumbnails") or []) if isinstance(t, str) and t]
        # #2: footwear -> prefer a non-primary thumbnail (side profile usually 2nd/3rd).
        if _is_footwear(item) and len(thumbs) >= 2:
            item["image_url"] = thumbs[1]

    await asyncio.gather(*(_one(it) for it in items))
    return items
