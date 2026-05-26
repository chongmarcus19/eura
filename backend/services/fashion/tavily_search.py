"""
Tavily search utility for fashion knowledge enrichment.
Returns clean article content optimized for LLM extraction.

Originally built for the search-approach comparison harness (Approach C:
Tavily + Gemini extraction). Now also the search layer for live coaching
enrichment (services/fashion/web_enrichment.py) — fired in parallel with
intent classification, never on the blocking voice path.

Domain config is the empirically-validated strategy from
tests/knowledge_layer/TAVILY_FILTER_COMPARISON.md:
  - celebrity → exclude-only (quality publications rank organically; an
    allowlist would miss niche editorial like the AnOther Dev Hynes interview).
  - brand / trend → include_domains allowlist required (unfiltered drifts to
    brand-owned sites, social, SEO farms, and false-positive name matches).
"""

import logging
import os
import time
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

# Shopping/social/SEO junk excluded on EVERY query type. The comparison flagged
# instagram/linkedin/redbubble appearing in unfiltered results as non-editorial.
EXCLUDE_DOMAINS_ALL: list[str] = [
    "pinterest.com",
    "amazon.com",
    "ebay.com",
    "etsy.com",
    "aliexpress.com",
    "shein.com",
    "temu.com",
    "instagram.com",
    "linkedin.com",
    "tiktok.com",
    "redbubble.com",
    "facebook.com",
]

# Quality fashion editorial. Used as an include_domains allowlist for brand and
# trend queries only (a hard gate — anything off this list is invisible). Treat
# as a living document: expand when new quality sources are discovered.
EDITORIAL_INCLUDE_DOMAINS: list[str] = [
    "gq.com",
    "esquire.com",
    "highsnobiety.com",
    "hypebeast.com",
    "wmagazine.com",
    "vogue.com",
    "complex.com",
    "grailed.com",
    "nssmag.com",
    "ssense.com",
    "mrporter.com",
    "putthison.com",
    "dieworkwear.com",
    "permanentstyle.com",
    "wwd.com",
    "businessoffashion.com",
    "anothermag.com",
]

# Network-level safety net so the HTTP request can't hang forever. This is NOT a
# latency expectation — typical search is 0.3-5s, warm-cache <0.1s. The caller's
# asyncio.wait_for budget is the authoritative bound; this just prevents a hang.
DEFAULT_TAVILY_TIMEOUT_SEC: float = 5.0


class TavilyFashionSearch:
    """Wraps Tavily search with fashion-specific defaults."""

    def __init__(self, api_key: str | None = None):
        try:
            from tavily import TavilyClient
        except ImportError as e:
            raise ImportError("tavily-python not installed. Run: pip install tavily-python") from e

        self.api_key = api_key or os.getenv("TAVILY_API_KEY")
        if not self.api_key:
            raise ValueError("TAVILY_API_KEY not found in environment")

        self.client = TavilyClient(api_key=self.api_key)

    def search_celebrity_style(
        self, name: str, max_results: int = 5, timeout: float | None = None, search_depth: str = "advanced"
    ) -> dict:
        """Search for celebrity style analysis articles.

        Exclude-only (no include_domains): quality publications rank organically
        for celebrity queries, and an allowlist would miss niche editorial.
        """
        return self._search(
            query=f"{name} style fashion how they dress",
            max_results=max_results,
            timeout=timeout,
            search_depth=search_depth,
        )

    def search_brand(
        self, brand_name: str, max_results: int = 5, timeout: float | None = None, search_depth: str = "advanced"
    ) -> dict:
        """Search for brand positioning and assessment articles.

        Allowlist required: unfiltered brand queries return brand-owned sites,
        social posts, data aggregators, and name-collision false positives.
        """
        return self._search(
            query=f"{brand_name} brand review positioning worth it",
            max_results=max_results,
            include_domains=EDITORIAL_INCLUDE_DOMAINS,
            timeout=timeout,
            search_depth=search_depth,
        )

    def search_trend(
        self, trend_name: str, max_results: int = 5, timeout: float | None = None, search_depth: str = "advanced"
    ) -> dict:
        """Search for trend lifecycle and status articles.

        Allowlist required: unfiltered trend queries return SEO farms,
        encyclopedic pages, and B2B manufacturer blogs; the sharp editorial
        takes only surface filtered.
        """
        # Current year keeps the freshness anchor from going stale (was hardcoded 2026).
        year = datetime.now(timezone.utc).year
        return self._search(
            query=f"{trend_name} trend {year} still relevant dead alive",
            max_results=max_results,
            include_domains=EDITORIAL_INCLUDE_DOMAINS,
            timeout=timeout,
            search_depth=search_depth,
        )

    def search_general(
        self, query: str, max_results: int = 5, timeout: float | None = None, search_depth: str = "advanced"
    ) -> dict:
        """General fashion search (exclude-only)."""
        return self._search(query=query, max_results=max_results, timeout=timeout, search_depth=search_depth)

    def _search(
        self,
        query: str,
        max_results: int = 5,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        timeout: float | None = None,
        search_depth: str = "advanced",
    ) -> dict:
        """
        Core search method. Returns structured results with timing.

        search_depth defaults to "advanced" (richer extraction); "basic" is
        faster and bills 1 credit instead of 2. include_raw_content=True to get
        full article text for LLM extraction.
        """
        excludes = (exclude_domains or []) + EXCLUDE_DOMAINS_ALL
        timeout = timeout if timeout is not None else DEFAULT_TAVILY_TIMEOUT_SEC

        start = time.time()
        try:
            response = self.client.search(
                query=query,
                search_depth=search_depth,
                max_results=max_results,
                include_raw_content=True,  # Get full article text
                include_domains=include_domains,
                exclude_domains=excludes,
                timeout=timeout,
            )
            latency = time.time() - start

            return {
                "success": True,
                "query": query,
                "search_depth": search_depth,
                "latency_seconds": round(latency, 2),
                "results": [
                    {
                        "title": r.get("title", ""),
                        "url": r.get("url", ""),
                        "content": r.get("content", ""),  # Tavily-extracted summary
                        "raw_content": r.get("raw_content", ""),  # Full article text
                        "score": r.get("score", 0),
                    }
                    for r in response.get("results", [])
                ],
                "answer": response.get("answer"),  # Tavily's AI-generated answer if available
            }
        except Exception as e:
            latency = time.time() - start
            logger.error(f"Tavily search failed: {e}")
            return {
                "success": False,
                "query": query,
                "search_depth": search_depth,
                "latency_seconds": round(latency, 2),
                "error": str(e),
                "results": [],
            }

    def get_article_content(
        self,
        results: dict,
        max_articles: int = 3,
        truncate_chars: int = 2000,
        use_content_field: bool = False,
    ) -> str:
        """
        Combine top article content into a single text block for LLM extraction.

        use_content_field=False (default): prefer raw_content (full article),
        truncated to ~truncate_chars. use_content_field=True: prefer Tavily's
        pre-extracted `content` summary (typically shorter and denser). Either
        way, falls back to the other field when the preferred one is empty.
        """
        articles = []
        for r in results.get("results", [])[:max_articles]:
            if use_content_field:
                text = r.get("content") or r.get("raw_content", "")
            else:
                text = r.get("raw_content") or r.get("content", "")
            if not text:
                continue

            # Truncate to keep total context reasonable
            if len(text) > truncate_chars:
                text = text[:truncate_chars] + "..."

            articles.append(f"SOURCE: {r.get('url', 'unknown')}\n{text}")

        return "\n\n---\n\n".join(articles)
