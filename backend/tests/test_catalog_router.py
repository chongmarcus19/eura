"""Routing: the two fallback branches, and the exclusion hole they could hide."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval.router import (
    CATALOG,
    SERPAPI_PRECALL,
    resolve_shop_gids,
    route,
)


class _Graph:
    def __init__(self, brands):
        self.brands = brands


SUNSPEL = "gid://shopify/Shop/58821771316"
ARCTERYX = "gid://shopify/Shop/75560354106"


@pytest.fixture
def graph():
    return _Graph(
        {
            "sunspel": {"shopify_gid": SUNSPEL, "seller_class": "first_party"},
            "alex_mill": {"shopify_gid": "gid://shopify/Shop/2955521", "seller_class": "first_party"},
            # Brand-OPERATED RESALE: first-party by domain, secondhand by inventory.
            "arcteryx": {"shopify_gid": ARCTERYX, "seller_class": "excluded"},
            # Not yet migrated — the half-migrated graph state.
            "uniqlo": {},
        }
    )


# --- the exclusion hole ---------------------------------------------------------------------


def test_excluded_seller_class_is_not_routed_even_though_it_has_a_gid(graph):
    """A truthiness check on shopify_gid alone would route this — the gid is present. Arc'teryx
    and Levi's resolve only via brand-operated RESALE subdomains and are excluded pending a
    founder ruling, so the exclusion has to be enforced where the GID is read."""
    gids, resolved = resolve_shop_gids(["arcteryx"], graph)
    assert gids == []
    assert resolved == []


def test_excluded_brand_does_not_contaminate_a_mixed_steer(graph):
    gids, resolved = resolve_shop_gids(["sunspel", "arcteryx"], graph)
    assert gids == [SUNSPEL]
    assert resolved == ["sunspel"]


# --- add-only graph fields --------------------------------------------------------------------


def test_missing_fields_fall_back_to_serpapi_not_an_error(graph):
    """Absence is a valid state — a half-migrated graph must be routable, so rollback needs no
    data reversal."""
    decision = route(["uniqlo"], "tees", graph=graph)
    assert decision.engine == SERPAPI_PRECALL
    assert decision.reason == "no_catalog_brand"


def test_absent_graph_entirely_routes_to_serpapi(graph):
    decision = route(["never_heard_of_it"], "shirts", graph=graph)
    assert decision.engine == SERPAPI_PRECALL


# --- Branch A: pre-call, costs nothing ----------------------------------------------------------


def test_accessories_short_circuit_before_any_graph_read(graph, monkeypatch):
    """Measured: accessories failed 3 of 3 feed runs. Routed pre-call so no Catalog call is
    spent discovering it."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_ACCESSORIES_SERP", True)
    decision = route(["sunspel"], "accessories", graph=graph)
    assert decision.engine == SERPAPI_PRECALL
    assert decision.reason == "accessories_routed_to_serpapi"
    assert decision.shop_gids == []  # nothing resolved — the point is that it costs nothing


def test_accessories_flag_off_lets_catalog_serve_them(graph, monkeypatch):
    """Flippable, per the ruling — if brand-graph accessory coverage improves."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_ACCESSORIES_SERP", False)
    decision = route(["sunspel"], "accessories", graph=graph)
    assert decision.engine == CATALOG


# --- the happy path -------------------------------------------------------------------------------


def test_resolved_brand_routes_to_catalog_with_its_gids(graph):
    decision = route(["sunspel", "alex_mill"], "shirts", graph=graph)
    assert decision.engine == CATALOG
    assert decision.uses_catalog
    assert len(decision.shop_gids) == 2
    assert decision.resolved_brands == ["sunspel", "alex_mill"]


def test_gids_are_deduped(graph):
    graph.brands["sunspel_uk"] = {"shopify_gid": SUNSPEL, "seller_class": "first_party"}
    gids, _ = resolve_shop_gids(["sunspel", "sunspel_uk"], graph)
    assert gids == [SUNSPEL]


# --- catalog-only mode ------------------------------------------------------------------------------


def test_catalog_only_mode_reports_the_reason_rather_than_silently_returning_nothing(graph):
    """`catalog` mode has no fallback and is never a production value — it exists so the
    contract test can isolate an engine. It must still say WHY it served nothing, or an
    isolated run looks like a coverage failure."""
    decision = route(["uniqlo"], "tees", graph=graph, fallback_enabled=False)
    assert decision.engine == CATALOG
    assert decision.reason == "no_catalog_brand"


def test_no_brands_at_all_routes_to_serpapi(graph):
    assert route(None, "shirts", graph=graph).engine == SERPAPI_PRECALL
    assert route([], "shirts", graph=graph).engine == SERPAPI_PRECALL


def test_malformed_graph_does_not_break_retrieval():
    class _Broken:
        @property
        def brands(self):
            raise RuntimeError("graph on fire")

    assert resolve_shop_gids(["sunspel"], _Broken()) == ([], [])
