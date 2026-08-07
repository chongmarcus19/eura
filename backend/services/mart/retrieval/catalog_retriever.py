"""The Catalog engine: route -> call -> map -> guard -> decide whether to fall back.

INSTRUMENTED ON PURPOSE. The economic case for this whole change rests on a MODELLED fallback
rate of 14-57% from three feeds across two personas, which was explicitly labelled a model
rather than a measurement. Shipping that model without counters would mean never confirming
it. `stats` is what a validation round reads to replace the model with a number.

BRANCH B KEEPS ITS SURVIVORS. When the guarded pool is too thin, SerpAPI backfills — but the
Catalog rows are KEPT rather than discarded. They passed the taxonomy filter and the guard;
there were simply too few. Throwing away measured-good product to hit a count is strictly
worse, and the `engine` field on every row means the mixed pool stays attributable.
NOTE: this rule was proposed during implementation and is pending ratification. It changes
what "fallback" means per need, so any trigger measured per-need should read `engine`.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from services.mart.retrieval.base import ENGINE_CATALOG
from services.mart.retrieval.catalog_client import CatalogClient, CatalogError
from services.mart.retrieval.catalog_mapper import map_products
from services.mart.retrieval.guard import apply_guard
from services.mart.retrieval.router import CATALOG, SERPAPI_PRECALL, SERPAPI_THIN, route
from services.mart.retrieval.taxonomy import taxonomy_ids_for

logger = logging.getLogger(__name__)


class CatalogRetriever:
    """Catalog-primary retrieval with an optional SerpAPI fallback.

    `fallback_enabled` distinguishes the two flag values: `hybrid` (the shipping mode) falls
    back, `catalog` (test isolation only) does not.
    """

    name = ENGINE_CATALOG

    def __init__(
        self,
        *,
        fallback_enabled: bool = True,
        client: Any = None,
        serpapi: Any = None,
        graph: Any = None,
    ):
        self.fallback_enabled = fallback_enabled
        self._client = client
        self._serpapi = serpapi
        self._graph = graph
        self.stats: Counter[str] = Counter()

    # --- lazily built collaborators, so an offline import costs nothing --------------------
    @property
    def client(self):
        if self._client is None:
            self._client = CatalogClient()
        return self._client

    @property
    def serpapi(self):
        if self._serpapi is None:
            from services.mart.retrieval.serpapi_retriever import SerpApiRetriever

            self._serpapi = SerpApiRetriever()
        return self._serpapi

    def _serp(self, query, brands, max_results, start, max_price, need_category, reason):
        self.stats[reason] += 1
        if not self.fallback_enabled:
            return []
        return self.serpapi.search(query, brands, max_results, start, max_price=max_price, need_category=need_category)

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
        import utils.config as cfg

        self.stats["needs"] += 1

        # --- Branch A: pre-call. Costs nothing. -------------------------------------------
        decision = route(brands, need_category, graph=self._graph, fallback_enabled=self.fallback_enabled)
        if decision.engine == SERPAPI_PRECALL:
            logger.info("retrieval_route engine=serpapi branch=A reason=%s need=%r", decision.reason, need_category)
            return self._serp(query, brands, max_results, start, max_price, need_category, decision.reason)

        if decision.engine == CATALOG and not decision.shop_gids:
            # catalog-only mode with nothing routable. Report rather than pretend.
            self.stats["no_catalog_brand"] += 1
            return []

        # --- the Catalog call --------------------------------------------------------------
        taxonomy_ids = taxonomy_ids_for(need_category) if getattr(cfg, "EURA_CATALOG_TAXONOMY_FILTER", True) else []
        if need_category and not taxonomy_ids:
            self.stats["taxonomy_unmapped"] += 1

        try:
            raw = self.client.search(query, shops=decision.shop_gids, taxonomy_ids=taxonomy_ids, limit=max_results)
            self.stats["catalog_calls"] += 1
        except CatalogError as exc:
            # A transport failure is NOT a coverage finding. Fall back and count it separately
            # so a broken key never reads as "Catalog has no products". The counter is bumped
            # by `_serp` via the reason string — incrementing it here as well would double-count,
            # and a counter that lies is worse than no counter when it is the number the
            # economic case gets confirmed against.
            logger.warning("catalog_call_failed need=%r error=%s", need_category, exc)
            return self._serp(query, brands, max_results, start, max_price, need_category, "catalog_error")

        rows = map_products(raw, need_category=need_category)
        self.stats["catalog_products"] += len(rows)

        kept, flagged = apply_guard(rows, need_category)
        self.stats["guard_drops"] += len(flagged)
        if flagged:
            self.stats[f"guard_drops:{need_category}"] += len(flagged)

        # --- Branch B: post-call. Costs both. ---------------------------------------------
        minimum = int(getattr(cfg, "EURA_CATALOG_MIN_SURVIVING", 3))
        if len(kept) < minimum and self.fallback_enabled:
            logger.info(
                "retrieval_route engine=hybrid branch=B reason=thin need=%r kept=%d min=%d",
                need_category,
                len(kept),
                minimum,
            )
            backfill = self._serp(query, brands, max_results, start, max_price, need_category, SERPAPI_THIN)
            # Survivors FIRST: they are brand-direct, carry a live checkout URL, and passed
            # both filters. The backfill extends the pool rather than replacing it.
            return kept + backfill

        self.stats["served_by_catalog"] += 1
        return kept

    def stats_summary(self) -> dict[str, Any]:
        """Flat counters for a validation round. `fallback_rate` is the number that replaces
        the modelled 14-57% band with a measurement."""
        needs = self.stats["needs"] or 1
        # Derived as the COMPLEMENT of served_by_catalog rather than by summing named reasons.
        # Summing reasons undercounts the moment a new reason string is added — the first
        # version summed three and missed `no_catalog_brand` and `catalog_error`, reporting
        # 20% on a run where 4 of 5 needs fell back. This is the number the $75-tier decision
        # gets made against, so it must not be able to drift below the truth.
        fell_back = needs - self.stats["served_by_catalog"]
        return {
            **dict(self.stats),
            "fallback_rate_pct": round(100.0 * fell_back / needs, 1),
            "catalog_api_calls": self.stats["catalog_calls"],
            "throttled_429": getattr(self._client, "throttled", 0) if self._client else 0,
        }
