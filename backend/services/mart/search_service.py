"""
Mira Mart - Search Service (SerpAPI Integration)

Uses SerpAPI Google Shopping to fetch real product results.
Designed to be easily replaceable with other search providers.
"""

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

# Load environment variables from .env file
try:
    from dotenv import find_dotenv, load_dotenv

    # Try to find .env automatically (searches up directory tree)
    dotenv_path = find_dotenv(usecwd=True)

    # Fallback to common locations if not found
    if not dotenv_path:
        possible_paths = [
            Path(__file__).parent.parent.parent / ".env",  # /akanbiwa/Mira/.env
            Path(__file__).parent.parent.parent / "backend" / ".env",  # /Mira/backend/.env
        ]
        for path in possible_paths:
            if path.exists():
                dotenv_path = str(path)
                break

    if dotenv_path:
        load_dotenv(dotenv_path)
        logger.info(f"Loaded .env from {dotenv_path}")
    else:
        logger.warning("No .env file found")

except ImportError:
    # python-dotenv not installed, will use system environment
    logger.warning("python-dotenv not installed, using system environment variables")
    pass


# Connection setup budget, separate from the read budget (see `_get_with_retries`).
_CONNECT_TIMEOUT_S = 3.05

# SerpAPI CACHES a false "no results" for an hour (measured 2026-09-15: the repeat answered in 0.1s
# with the original 3.27s processing time and the same error). A retry of that query would replay
# the cached failure, so a query whose last answer was a false empty is re-sent with `no_cache`.
# A TIMED-OUT search is not recorded: SerpAPI finishes it after we give up, so its cache is useful.
_FALSE_EMPTY_TTL_S = 3600.0
_FALSE_EMPTY_AT: dict[tuple, float] = {}
_FALSE_EMPTY_LOCK = threading.Lock()


def _params_key(params: dict[str, Any]) -> tuple:
    return tuple(sorted((k, str(v)) for k, v in params.items() if k not in ("api_key", "no_cache")))


class SearchService:
    """Product search using SerpAPI"""

    def __init__(self, api_key: str | None = None, timeout: float | None = None, max_retries: int | None = None):
        """
        Initialize search service.

        Args:
            api_key: SerpAPI key (defaults to SERPAPI_KEY env var)
            timeout: per-request timeout in seconds (defaults to SERPAPI_TIMEOUT
                env var, else 15s). The old 3s default silently timed out the
                majority of real Google Shopping queries (which take ~2-6s);
                brand-filtered queries (the closet-gap feed + brand_gate) are
                heavier still. Mart is a REST/visual feed off the voice path, so
                a longer timeout is safe.
            max_retries: extra attempts on a transient timeout/connection error
                (defaults to SERPAPI_MAX_RETRIES env var, else 2). A single slow
                response otherwise returns an empty feed; one retry usually
                succeeds. Total attempts = max_retries + 1.
        """
        self.api_key = api_key or os.getenv("SERPAPI_KEY")
        if not self.api_key:
            logger.warning("No SerpAPI key provided - search will fail")

        if timeout is None:
            try:
                timeout = float(os.getenv("SERPAPI_TIMEOUT", "15"))
            except ValueError:
                timeout = 15.0
        self.timeout = timeout
        if max_retries is None:
            try:
                max_retries = int(os.getenv("SERPAPI_MAX_RETRIES", "2"))
            except ValueError:
                max_retries = 2
        self.max_retries = max(0, max_retries)
        self.base_url = "https://serpapi.com/search"

    def search_products(
        self,
        query: str,
        brands: list[str] | None = None,
        max_results: int = 10,
        start: int = 0,
        max_price: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        Search for products using Google Shopping.

        Args:
            query: Search query (e.g., "white t-shirt")
            brands: Preferred brands to prioritize
            max_results: Maximum number of results to return
            max_price: optional budget cap. When set, the search is constrained to
                items at/under it AT THE SOURCE (Google returns only in-budget
                results) via the `google_shopping` engine, which honors `max_price`;
                the legacy `tbm=shop` endpoint ignores it. Grounds budget in live
                prices rather than the (unvetted) brand-graph price_range.

        Returns:
            List of product dictionaries with:
                - product_id
                - title
                - brand
                - price
                - currency
                - image_url
                - product_url
                - source
        """
        if not self.api_key:
            # Return mock data if no API key
            logger.warning("No API key - returning mock results")
            return self._get_mock_results(query, start)

        # Build search query with brand preferences
        search_query = query
        if brands:
            brand_filter = " OR ".join([f'"{brand}"' for brand in brands])
            search_query = f"{query} ({brand_filter})"

        params: dict[str, Any] = {
            "q": search_query,
            "api_key": self.api_key,
            "num": max_results,
        }
        if max_price is not None and max_price > 0:
            # google_shopping engine honors max_price; legacy tbm=shop ignores it.
            # SerpAPI requires an INTEGER ("must be an integer greater than 0") — a
            # float like 120.0 returns 400, so coerce (ceilings arrive as floats).
            params["engine"] = "google_shopping"
            params["max_price"] = int(max_price)
        else:
            params["tbm"] = "shop"  # Google Shopping (legacy endpoint, unchanged default)
        if start > 0:
            params["start"] = start

        started = time.monotonic()
        data = self._get_with_retries(params, query)
        if data is None:
            return []
        products = self._parse_results(data, max_results)

        # Google Shopping's `max_price` engine intermittently answers a perfectly ordinary query
        # with HTTP 200 + `error: "Google hasn't returned any results for this query."` — the
        # same query returns 40 rows a minute later. Treated as a real empty, that emptied a
        # Mart need, and the drop shipped 3-6 cards instead of 8 with nothing to refill the slot.
        # Recover ONCE through the legacy endpoint (which ignores max_price) and apply the budget
        # locally. Only when the empty answer came back fast: a slow zero-result search is a
        # genuinely empty query, and a second wait would blow the caller's budget.
        if not products and "max_price" in params:
            elapsed = time.monotonic() - started
            logger.info(
                f"shop_search_budget_empty engine=google_shopping query={query!r} "
                f"serpapi_error={data.get('error')!r} elapsed_s={elapsed:.1f}"
            )
            if elapsed < self.timeout / 2:
                fallback = {k: v for k, v in params.items() if k not in ("engine", "max_price")}
                fallback["tbm"] = "shop"
                # The fallback spends only what is left of this call's read budget, so the two
                # requests together never wait longer than one slow request would have.
                fallback_data = self._get_with_retries(
                    fallback, query, max_retries=0, read_timeout=self.timeout - elapsed
                )
                if fallback_data is not None:
                    products = self._parse_results(fallback_data, max_results, max_price=float(params["max_price"]))
                    logger.info(f"shop_search_budget_fallback query={query!r} recovered={len(products)}")

        # Telemetry (board #27): tag a genuine-empty feed distinctly from the
        # timeout/error-empty path, so a "0 products" shop turn is
        # attributable downstream (Railway-greppable marker `shop_search_empty`).
        # Both return [], so without this they look identical to every caller.
        if products:
            logger.info(f"Found {len(products)} products for query: {query}")
        else:
            logger.warning(f"shop_search_empty reason=no_results query={query!r} serpapi_error={data.get('error')!r}")
        return products

    def _parse_results(
        self, data: dict[str, Any], max_results: int, *, max_price: float | None = None
    ) -> list[dict[str, Any]]:
        """Parse `shopping_results`; with `max_price`, keep only rows priced at or under it."""
        products = []
        for result in data.get("shopping_results", []):
            if len(products) >= max_results:
                break
            if max_price is not None:
                price = self._price_value(result)
                if price is None or price > max_price:
                    continue
            product = self._parse_product(result)
            if product:
                products.append(product)
        return products

    @staticmethod
    def _price_value(result: dict[str, Any]) -> float | None:
        raw = result.get("extracted_price")
        if isinstance(raw, (int, float)):
            return float(raw)
        digits = "".join(ch for ch in str(result.get("price") or "").replace(",", "") if ch.isdigit() or ch == ".")
        try:
            return float(digits) if digits else None
        except ValueError:
            return None

    def _get_with_retries(
        self,
        params: dict[str, Any],
        query: str,
        *,
        max_retries: int | None = None,
        read_timeout: float | None = None,
    ) -> dict[str, Any] | None:
        """One SerpAPI GET with transient-error retries. None when every attempt failed."""
        retries = self.max_retries if max_retries is None else max_retries
        # Connect and read budgets are separate: a dead connection fails in seconds instead of
        # holding the whole read budget, while a slow-but-working search keeps its full wait.
        read = self.timeout if read_timeout is None else read_timeout
        timeout = (min(read, _CONNECT_TIMEOUT_S), read)
        key = _params_key(params)
        with _FALSE_EMPTY_LOCK:
            last_false_empty = _FALSE_EMPTY_AT.get(key)
        if last_false_empty is not None and time.monotonic() - last_false_empty < _FALSE_EMPTY_TTL_S:
            params = {**params, "no_cache": "true"}
            logger.info(f"serpapi_no_cache query={query!r}: last answer was a cached false empty")
        # Retry on transient timeout/connection errors: a single slow Google
        # Shopping response otherwise returns an empty feed for that query, and
        # heavier brand-filtered queries time out disproportionately. One retry
        # usually succeeds (SerpAPI caches a search that finished after we gave up).
        for attempt in range(retries + 1):
            try:
                response = requests.get(self.base_url, params=params, timeout=timeout)
                response.raise_for_status()
                data = response.json()
                with _FALSE_EMPTY_LOCK:
                    if data.get("error") and not data.get("shopping_results"):
                        now = time.monotonic()
                        if len(_FALSE_EMPTY_AT) > 2000:  # bounded: drop what the TTL already expired
                            for stale in [k for k, t in _FALSE_EMPTY_AT.items() if now - t >= _FALSE_EMPTY_TTL_S]:
                                del _FALSE_EMPTY_AT[stale]
                        _FALSE_EMPTY_AT[key] = now
                    else:
                        _FALSE_EMPTY_AT.pop(key, None)
                return data
            except requests.exceptions.RequestException as e:
                # Do NOT fall back to mock data here: with a real API key, returning
                # placeholder products to a live user is worse than an empty result
                # (they'd see fake "Premium Quality" items linking to brand homepages).
                # Mock is reserved for the no-API-key dev path above.
                if attempt < retries:
                    time.sleep(0.6 * (attempt + 1))  # 0.6s, 1.2s, ...
                    continue
                # Telemetry (board #27): the timeout/error-empty path. Same marker as the
                # genuine-empty case but reason=request_error, so a timed-out feed is
                # distinguishable from a no-results feed in the logs without changing the
                # [] return contract the engine/recommend.py depend on.
                logger.error(
                    f"shop_search_empty reason=request_error query={query!r} "
                    f"attempts={attempt + 1} timeout={self.timeout}s error={type(e).__name__}: {e}"
                )
                return None
        return None  # unreachable; satisfies the type checker

    @staticmethod
    def _pick_best_store(stores: list[dict[str, Any]]) -> str:
        """The store link to send the user to, chosen by SOURCE TIER rather than by position.

        SerpAPI orders `stores` with "Best price" first, so taking `stores[0]` — which is what this
        did — systematically routes to the cheapest merchant, which is frequently the least
        trustworthy one. Evidence from drops already on disk: `evejewelrycreations.com`,
        `footballerzkicks.com`, `newtonjames.com`, and one that resolved to `winniemodo.com`, a
        storefront already on the `KNOWN_DROPSHIP` blocklist.

        Ranked by the SAME `classify_source`/`_retailer_rank` the feed already uses, so "good
        merchant" means one thing across the product. Position is the tie-break, which makes this a
        no-op for the single-store responses that are the common case. Costs nothing: the full
        `stores` list is already in the response.
        """
        from services.mart.harness.domains import domain_of, is_known_dropship
        from services.mart.harness.engine import _MAX_RETAILER_RANK, _retailer_rank

        # Below every `_retailer_rank` tier, whatever that scale currently tops out at. It was a
        # bare `9` — correct today, and a silent trap the moment anyone widens the rank scale,
        # because "below junk" was expressed as a literal whose meaning lived in another module.
        # Derived from the scale rather than restated as a number so the two cannot drift.
        _RANK_SCAM = _MAX_RETAILER_RANK + 1

        best: tuple[int, int, str] | None = None
        for i, store in enumerate(stores):
            link = (store.get("link") or "").strip()
            if not link:
                continue
            name = store.get("name") or ""
            # `name` is the merchant display name; `link` carries the real host. Both are fed to
            # the classifier, exactly as the feed does for a product row.
            rank = _retailer_rank({"source": name, "product_url": link, "brand": "", "title": ""})
            # KNOWN_DROPSHIP is a SEPARATE hard override from the tier ladder (see
            # engine._is_scam) — `classify_source` returns "ok" for a scam storefront, so ranking
            # on tier alone would let one WIN. It was the literal first store in a Dev drop already
            # on disk (`winniemodo.com`). Ranked below junk rather than skipped outright, so a
            # response whose only store is a scam still yields a link instead of silently
            # returning the Google interstitial.
            if is_known_dropship(name, domain_of(link)):
                rank = _RANK_SCAM
            if best is None or (rank, i) < (best[0], best[1]):
                best = (rank, i, link)
        return best[2] if best else ""

    def resolve_immersive(self, token: str) -> dict[str, Any] | None:
        """Resolve an immersive_product_page_token to the real retailer link + thumbnails.

        Calls SerpAPI's Immersive Product API (board #133). Returns a normalized
        ``{"link": <best store URL>, "thumbnails": [<image URLs>], "stores": [...]}``
        or ``None`` when there's no key/token or the call fails. `link` is the first
        store that has one (SerpAPI orders stores with "Best price" first). This is the
        one-call-per-surfaced-item enrichment used by services/mart/retailer_links.py.
        """
        if not self.api_key or not token:
            return None

        params = {
            "engine": "google_immersive_product",
            "page_token": token,
            "api_key": self.api_key,
        }
        for attempt in range(self.max_retries + 1):
            try:
                response = requests.get(self.base_url, params=params, timeout=self.timeout)
                response.raise_for_status()
                data = response.json()
                pr = data.get("product_results") or {}
                stores = pr.get("stores") or []
                # R3 Pass B (Step 17), baked in R4 Pass C. Best-store selection is unconditional —
                # the flag shipped ON by config default, so this is the behaviour prod has run since
                # Step 17. The original first-store-with-a-link branch is deleted.
                link = self._pick_best_store(stores)
                thumbnails = self._image_urls(pr.get("thumbnails"))
                if not link and not thumbnails:
                    return None
                return {"link": link, "thumbnails": thumbnails, "stores": stores}
            except requests.exceptions.RequestException as e:
                if attempt < self.max_retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                logger.warning(f"Immersive Product API failed (timeout={self.timeout}s): {e}")
                return None
        return None  # unreachable; satisfies the type checker

    def _parse_product(self, result: dict) -> dict[str, Any] | None:
        """Parse a single SerpAPI shopping result"""
        try:
            # Extract brand from title or source
            title = result.get("title", "")
            source = result.get("source", "")

            # Try to extract brand from known patterns
            brand = self._extract_brand(title, source)

            # Use Google Shopping link - it has a "Visit site" button that goes to the actual product
            product_url = result.get("product_link", "")

            image_urls: list[str] = []
            for value in (
                result.get("thumbnail"),
                result.get("thumbnails"),
                result.get("serpapi_thumbnails"),
            ):
                for candidate in self._image_urls(value):
                    if candidate not in image_urls:
                        image_urls.append(candidate)
            image_url = image_urls[0] if image_urls else ""
            return {
                "product_id": result.get("product_id", ""),
                "title": title,
                "brand": brand,
                "price": result.get("price", ""),
                "currency": "USD",  # SerpAPI typically returns USD
                "image_url": image_url,
                "image_urls": image_urls,
                "product_url": product_url,  # Google Shopping link with "Visit site" option
                "source": source,
                "rating": result.get("rating"),
                "reviews": result.get("reviews"),
                # Structured attribute chips Google Shopping returns (e.g. ["Black",
                # "Cotton", "Machine wash"]) — board #163. Color often lives HERE when the
                # title omits it, so the look resolver scores palette on extensions, not
                # just the (frequently color-less) title. Absent on the mock path.
                "extensions": result.get("extensions") or [],
                # Token for the Immersive Product API (board #133): resolves the real
                # retailer URL (stores[].link) + alternate thumbnails. Captured here so a
                # gated post-select pass can enrich the final items; absent on the mock
                # path (no token -> enrichment is a no-op). See services/mart/retailer_links.py.
                "immersive_token": result.get("immersive_product_page_token", ""),
            }
        except Exception as e:
            logger.error(f"Error parsing product: {e}")
            return None

    @staticmethod
    def _image_urls(value: Any) -> list[str]:
        """Normalize SerpAPI's inconsistent image fields.

        Depending on the engine/result, thumbnails arrive as a URL, a list of URLs,
        or objects containing ``url``/``link``/``thumbnail``. Treating a string as
        an iterable used to turn one URL into individual characters.
        """
        values = value if isinstance(value, list) else [value]
        urls: list[str] = []
        for item in values:
            candidate: Any = item
            if isinstance(item, dict):
                candidate = item.get("url") or item.get("link") or item.get("thumbnail")
            if isinstance(candidate, str):
                clean = candidate.strip()
                if clean.startswith(("http://", "https://")) and clean not in urls:
                    urls.append(clean)
        return urls

    def _extract_brand(self, title: str, source: str) -> str:
        """Extract brand name from title or source"""
        # Common brand names to look for
        known_brands = [
            "Nike",
            "Adidas",
            "Uniqlo",
            "Levi's",
            "Calvin Klein",
            "H&M",
            "Zara",
            "Gap",
            "Old Navy",
            "Banana Republic",
            "J.Crew",
            "Macy's",
            "Nordstrom",
            "Champion",
            "Converse",
            "Vans",
            "Puma",
            "Reebok",
            "Under Armour",
            "The North Face",
        ]

        # Check title first
        title_lower = title.lower()
        for brand in known_brands:
            if brand.lower() in title_lower:
                return brand

        # Fallback to source
        return source or "Unknown"

    def _get_mock_results(self, query: str, start: int = 0) -> list[dict[str, Any]]:
        """Return mock results when API is unavailable"""
        logger.info(f"Returning mock results for: {query} (start={start})")

        # Generate some mock products based on query
        # Include start offset in IDs to keep them unique across pages
        mock_products = [
            {
                "product_id": f"mock-{start}-1",
                "title": f"{query.title()} - Premium Quality",
                "brand": "Nike",
                "price": "$29.99",
                "currency": "USD",
                "image_url": "https://via.placeholder.com/300x400/000000/FFFFFF?text=Product+1",
                "product_url": "https://www.nike.com",
                "source": "nike.com",
                "rating": 4.5,
                "reviews": 120,
            },
            {
                "product_id": f"mock-{start}-2",
                "title": f"{query.title()} - Classic Fit",
                "brand": "Uniqlo",
                "price": "$19.99",
                "currency": "USD",
                "image_url": "https://via.placeholder.com/300x400/FF0000/FFFFFF?text=Product+2",
                "product_url": "https://www.uniqlo.com",
                "source": "uniqlo.com",
                "rating": 4.3,
                "reviews": 85,
            },
            {
                "product_id": f"mock-{start}-3",
                "title": f"{query.title()} - Modern Style",
                "brand": "Calvin Klein",
                "price": "$39.99",
                "currency": "USD",
                "image_url": "https://via.placeholder.com/300x400/0000FF/FFFFFF?text=Product+3",
                "product_url": "https://www.calvinklein.com",
                "source": "calvinklein.com",
                "rating": 4.7,
                "reviews": 200,
            },
        ]

        return mock_products


# Convenience function
def search_gap_products(gap, max_results: int = 10) -> list[dict[str, Any]]:
    """
    Search for products matching a gap definition.

    Args:
        gap: GapDefinition object
        max_results: Maximum results to return

    Returns:
        List of product dictionaries
    """
    service = SearchService()
    return service.search_products(query=gap.get_search_query(), brands=gap.brands, max_results=max_results)
