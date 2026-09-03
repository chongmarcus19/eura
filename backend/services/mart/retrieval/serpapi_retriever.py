"""The SerpAPI engine, wrapped in the Retriever interface.

This file does NOT change SerpAPI behaviour and does NOT edit `services/mart/search_service.py`.
It CALLS the existing `engine.default_search_fn`. That is deliberate: the rollback requirement
is that the SerpAPI path stays intact, wired and tested until Marcus explicitly closes it, and
the cleanest form of "intact" is not touching the file at all.

The only additions to the emitted dict are the three contract fields (`engine`, `seller_domain`,
`need_category`) — everything else passes through byte-identical, so a caller that ignores those
keys sees exactly today's behaviour.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from services.mart.retrieval.base import ENGINE_SERPAPI


def _host(url: str) -> str:
    """The registrable-ish host of a product URL, or empty.

    On live SerpAPI this is USUALLY the Google Shopping redirect host rather than the merchant
    — `classify_source` exists precisely because the real host is hidden. So this field is
    best-effort on this engine and authoritative on Catalog. Downstream must not assume it is
    the merchant on SerpAPI rows; `source` remains the merchant signal there.
    """
    try:
        netloc = urlparse((url or "").strip()).netloc.lower()
    except ValueError:
        return ""
    return netloc[4:] if netloc.startswith("www.") else netloc


class SerpApiRetriever:
    """Wraps `engine.default_search_fn`. Signature-compatible with today's `SearchFn`."""

    name = ENGINE_SERPAPI

    def __init__(self, timeout: float | None = None, max_retries: int | None = None):
        from services.mart.harness.engine import default_search_fn

        self._search_fn = default_search_fn(timeout=timeout, max_retries=max_retries)

    def search(
        self,
        query: str,
        brands: list[str] | None,
        max_results: int,
        start: int,
        max_price: float | None = None,
        *,
        need_category: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._search_fn(query, brands, max_results, start, max_price=max_price)
        for row in rows:
            # Stamped, not computed — SerpAPI has no notion of the need. `need_category` is
            # carried so a mixed-engine pool (Branch B) is uniformly shaped; it is NOT used to
            # override SerpAPI's own category resolution, which already works on its titles.
            row.setdefault("engine", ENGINE_SERPAPI)
            row.setdefault("seller_domain", _host(row.get("product_url", "")))
            row.setdefault("need_category", need_category)
            # Explicitly None rather than absent. `Product.from_raw` already reads
            # `raw.get("retailer_url")`, so behaviour is unchanged — but the contract test
            # compares KEY SETS, and a key that exists on one engine and not the other is
            # precisely the drift it exists to catch. It caught this one.
            row.setdefault("retailer_url", None)
            # R5 Pass E (board id 74) — always None here, and present for the same reason
            # `retailer_url` is: the contract test compares KEY SETS, and a field on one engine
            # only is the drift it exists to catch. SerpAPI has no Catalog tier by construction.
            row.setdefault("catalog_tier", None)
            image_url = str(row.get("image_url") or "").strip()
            row.setdefault("image_urls", [image_url] if image_url else [])
        return rows
