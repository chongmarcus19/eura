"""Which engine serves a need, and why.

TWO CAUSES OF FALLBACK, ROUTED DIFFERENTLY. This is the core design conclusion from the
measurement work and the reason the router exists at all.

  BRANCH A — PRE-CALL, COSTS NOTHING (19% of needs measured)
      The need steers to no brand with a Catalog shop GID, or it is an accessory need.
      Both are knowable from the graph BEFORE any call, so the router short-circuits to
      SerpAPI and spends no Catalog call discovering it.

  BRANCH B — POST-CALL, COSTS BOTH (14% of needs measured)
      Catalog answered but the surviving pool is too thin. Only knowable after the call.

Collapsing these into one "fallback rate" would spend a Catalog call on every Branch A need
for nothing. The split is worth real money at feed-build volume.

SHOP GID RESOLUTION IS SHARED. `resolve_shop_gids` is the single function the pre-call check
AND the actual call both read. If the precheck used one rule and the gate another, a brand
could pass the check and then not be gated — which is silent, and exactly the drift the
contract test cannot see because it only compares output shape.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

SERPAPI_PRECALL = "serpapi_precall"  # Branch A — no Catalog call spent
SERPAPI_THIN = "serpapi_thin"  # Branch B — Catalog called, pool too thin
CATALOG = "catalog"  # Catalog served the need

# Brand-graph field names. ADD-ONLY: absence of any of these falls back to current behaviour,
# so a half-migrated graph is a valid state and rollback needs no data reversal.
FIELD_SHOP_GID = "shopify_gid"
FIELD_SELLER_CLASS = "seller_class"
FIELD_RETRIEVABLE_VIA = "retrievable_via"

SELLER_CLASS_EXCLUDED = "excluded"


@dataclass
class RouteDecision:
    """What the router decided and why. `reason` is what the counters aggregate — the whole
    economic case rests on a modelled fallback rate, and a model that ships without
    instrumentation cannot be confirmed."""

    engine: str
    reason: str
    shop_gids: list[str] = field(default_factory=list)
    resolved_brands: list[str] = field(default_factory=list)

    @property
    def uses_catalog(self) -> bool:
        return self.engine == CATALOG


def _graph_row(brand: str, graph: Any) -> dict[str, Any]:
    """The graph record for a brand, resolved the way the REST of the system resolves one.

    THIS IS THE TIER-1 REGRESSION FIX (BGX Step 0 §1). The body used to be a bare
    `graph.brands.get(brand)` — an exact, case-sensitive lookup against the slug key. That was
    correct until `engine._call_search` started expanding the gate's slug list to DISPLAY NAMES
    before the search call (R5 Pass F symptom 3, #553, which was itself right: `"carhartt_wip"`
    was reaching a user-clickable Google URL, board id 44). From that commit the router has been
    handed "Taylor Stitch" and looking up `taylor_stitch`, so `resolve_shop_gids` returned nothing
    for EVERY need and every drop routed Branch A with reason `no_catalog_brand`.

    MEASURED off the stored reports: tier 1 served 1-6 of 7 needs on every run through
    2026-08-10 16:40, and exactly 0 on all twelve runs after, across every persona. Branch B has
    been unreachable in the same window — it requires a non-empty gid list, which required slugs.

    `BrandGraph.get_brand` is the resolver the whole system already shares (direct slug ->
    normalized slug -> alias index over full_name + authored aliases), so preferring it means the
    router stops caring which vocabulary its caller speaks. The `getattr` check is NOT defensive
    padding: five hand-rolled test fakes expose `.brands` and nothing else
    (test_catalog_router, test_catalog_retriever, test_retrieval_concurrency, and two in
    test_mart_r5_pass_c), and calling a method they lack would fall into the `except` below and
    return {} — the tests would go GREEN while resolving nothing, which is the same silent shape
    as the bug itself.
    """
    try:
        if graph is None:
            return {}
        getter = getattr(graph, "get_brand", None)
        if callable(getter):
            return getter(brand) or {}
        return graph.brands.get(brand) or {}
    except Exception:  # a malformed graph must never break retrieval
        return {}


def resolve_shop_gids(brands: list[str] | None, graph: Any = None) -> tuple[list[str], list[str]]:
    """(shop_gids, resolved_brand_slugs) for the brands that are Catalog-routable.

    A brand is routable only when it carries a shop GID AND is not seller_class=excluded.
    Checking the GID alone would route an excluded brand anyway, because the field is
    truthy — that is the hole this function closes. `resale.arcteryx.com` and
    `secondhand.levi.com` are brand-OPERATED RESALE: first-party by domain, secondhand by
    inventory, and excluded pending a founder ruling.

    Absence of the fields is NOT an error. It means the graph is not yet migrated, which
    routes the need to SerpAPI — today's behaviour.
    """
    if not brands:
        return [], []
    if graph is None:
        graph = _safe_graph()

    gids: list[str] = []
    resolved: list[str] = []
    for brand in brands:
        row = _graph_row(brand, graph)
        gid = str(row.get(FIELD_SHOP_GID) or "").strip()
        if not gid:
            continue
        if str(row.get(FIELD_SELLER_CLASS) or "").strip().lower() == SELLER_CLASS_EXCLUDED:
            logger.debug("catalog_route_excluded brand=%r reason=seller_class_excluded", brand)
            continue
        if gid not in gids:
            gids.append(gid)
            resolved.append(brand)
    return gids, resolved


def _safe_graph() -> Any:
    try:
        from services.fashion.brand_graph import get_brand_graph

        return get_brand_graph()
    except Exception:  # graph optional; absence routes everything to SerpAPI
        return None


def route(
    brands: list[str] | None,
    need_category: str | None,
    *,
    graph: Any = None,
    fallback_enabled: bool = True,
) -> RouteDecision:
    """Branch A only. Branch B is decided after the call, by the retriever, once it can see
    how many products survived."""
    import utils.config as cfg

    # Accessories: measured to fail 3 of 3 feed runs, same shape every time. Accessory
    # inventory is thin at DTC menswear brands, so a belt query returns whatever the shop
    # stocks heavily — trousers and suit jackets. Checked BEFORE GID resolution so it costs
    # nothing at all, not even a graph read.
    is_accessory = bool(need_category) and need_category.strip().lower() == "accessories"
    if is_accessory and getattr(cfg, "EURA_CATALOG_ACCESSORIES_SERP", True) and fallback_enabled:
        return RouteDecision(engine=SERPAPI_PRECALL, reason="accessories_routed_to_serpapi")

    gids, resolved = resolve_shop_gids(brands, graph)
    if not gids:
        # Knowable without spending anything. In `catalog` mode (no fallback) this still
        # reports the reason, so an isolated-engine run shows WHY it returned nothing rather
        # than looking like a coverage failure.
        return RouteDecision(
            engine=SERPAPI_PRECALL if fallback_enabled else CATALOG,
            reason="no_catalog_brand",
        )

    return RouteDecision(engine=CATALOG, reason="catalog", shop_gids=gids, resolved_brands=resolved)
