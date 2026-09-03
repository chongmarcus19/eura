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

        # Keep the card's selected primary first, followed by every distinct alternate angle.
        # This is additive: callers that only know `image_url` remain unchanged, while the app
        # detail sheet can render the full gallery.
        image_urls: list[str] = []
        for url in [item.get("image_url"), *(item.get("image_urls") or []), *thumbs]:
            clean = str(url or "").strip()
            if clean and clean not in image_urls:
                image_urls.append(clean)
        item["image_urls"] = image_urls

    await asyncio.gather(*(_one(it) for it in items))
    return items


# ---------------------------------------------------------------------------
# WHAT ACTUALLY HAPPENED TO THE LINKS (prod 2026-09-01)
# ---------------------------------------------------------------------------
# The old counter said `resolved=0 of 5 — the rest keep their Google link` on every
# search in a 41-minute session, and BOTH halves of that sentence were misleading.
#
# `resolved=0` is the expected reading for a Catalog/Shopify row: `catalog_mapper.py`
# and `shopify/normalize.py` set `immersive_token=""` on purpose ("brand-direct URL is
# already final — retailer-link enrichment no-ops"), and `resolve_retailer_links`
# returns on a blank token before it does anything. Those rows were never resolvable,
# and they never had a Google link to keep. So a log line that reads as a 100% failure
# rate was, for that lane, reporting success.
#
# The number that MATTERS is neither of those. `retailer_url` exists because it is a
# "prerequisite for affiliate rewriting: Skimlinks/Sovrn match on merchant URLs, not
# Google redirects" (module docstring above). A card sitting on a google.com redirect
# is an unmonetizable conversion whatever the resolver did, and a brand-direct catalog
# URL is monetizable without the resolver ever running. So the split below reports the
# lane, the four resolution outcomes, and — separately — how many finished links are
# actually wrappable, which is the only one that answers "can we get paid for this tap".
#
# Instrument-before-optimize: this ships on its own, ahead of any link work, precisely
# because the old line could not distinguish a defect from a healthy no-op.

# Hosts that are an interstitial rather than a merchant. A link on one of these cannot
# be affiliate-matched — the affiliate network sees Google, not the store.
_NON_MERCHANT_HOSTS: tuple[str, ...] = (
    "google.com",
    "google.co",
    "googleadservices.com",
    "shopping.google",
)


def is_affiliate_wrappable(url: str | None) -> bool:
    """Would an affiliate network match this URL to a merchant?

    True for a real store URL (brand-direct or resolved retailer), False for a Google
    interstitial, a relative path, or nothing at all. Deliberately a host test rather
    than a network-membership test: whether Skimlinks/Sovrn carries a given merchant is
    their data, not ours, but "this is a Google redirect" is knowable here and is the
    failure mode the log was hiding.
    """
    if not url or not isinstance(url, str):
        return False
    low = url.strip().lower()
    if not low.startswith(("http://", "https://")):
        return False
    try:
        host = low.split("//", 1)[1].split("/", 1)[0].split("@")[-1].split(":")[0]
    except (IndexError, AttributeError):
        return False
    return not any(host == h or host.endswith("." + h) or h in host for h in _NON_MERCHANT_HOSTS)


def classify_link_outcome(card: dict[str, Any]) -> str:
    """One card's link story: already_direct | resolved | unresolvable | failed.

    - already_direct — no immersive token, so the lane handed us a final merchant URL
      (Catalog/Shopify). Nothing to resolve; not a failure.
    - resolved       — had a token and the resolver set `retailer_url`.
    - unresolvable   — had a token, no `retailer_url`, and no resolver was available
      (missing SERPAPI_KEY makes `default_link_resolver()` return None and the whole
      pass a silent no-op — the single most likely cause of a global zero).
    - failed         — had a token, a resolver ran, and it still came back empty.

    `_link_resolver_available` is stamped by `log_link_outcomes`' caller context rather
    than probed here, so this stays a pure function over the card.
    """
    if card.get("retailer_url"):
        return "resolved"
    if not (card.get("immersive_token") or "").strip():
        return "already_direct"
    return "failed" if card.get("_link_resolver_ran") else "unresolvable"


def log_link_outcomes(cards: list[dict[str, Any]], *, resolver_available: bool | None = None) -> dict[str, int]:
    """Log the four-way outcome split plus affiliate wrappability. Never raises.

    Returns the counts so a caller (or a test) can assert on them rather than parsing
    the log line back out.
    """
    counts = {"already_direct": 0, "resolved": 0, "unresolvable": 0, "failed": 0}
    lanes: dict[str, int] = {}
    wrappable = 0
    try:
        for c in cards:
            if resolver_available is not None:
                c["_link_resolver_ran"] = resolver_available
            counts[classify_link_outcome(c)] += 1
            lane = (c.get("engine") or "unknown") if isinstance(c, dict) else "unknown"
            lanes[lane] = lanes.get(lane, 0) + 1
            if is_affiliate_wrappable(c.get("product_url") or c.get("url")):
                wrappable += 1
        logger.info(
            "[SHOP] link_outcomes total=%d | already_direct=%d resolved=%d unresolvable=%d failed=%d "
            "| wrappable=%d of %d | lanes=%s",
            len(cards),
            counts["already_direct"],
            counts["resolved"],
            counts["unresolvable"],
            counts["failed"],
            wrappable,
            len(cards),
            ",".join(f"{k}:{v}" for k, v in sorted(lanes.items())) or "-",
        )
    except Exception:  # noqa: BLE001 — instrumentation must never cost a card
        logger.debug("[SHOP] link_outcomes accounting skipped", exc_info=True)
    finally:
        for c in cards:
            if isinstance(c, dict):
                c.pop("_link_resolver_ran", None)
    return counts
