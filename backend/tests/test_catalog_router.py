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


# --- the vocabulary the router is actually handed (BGX Step 0 §1) --------------------------------
#
# Every test above this line feeds SLUGS, which is why a name/slug mismatch could ship green for
# twelve consecutive validation drops. `engine._call_search` expands the gate's slug list to
# DISPLAY NAMES before the search call, so these are the strings the router really receives.


class _RealisticGraph:
    """A fake with `BrandGraph`'s resolution, not just its dict. Mirrors `get_brand`: direct slug,
    then normalized slug, then the alias index over full_name + authored aliases."""

    def __init__(self, brands):
        self.brands = brands
        self.aliases = {}
        for slug, rec in brands.items():
            for cand in [rec.get("full_name", ""), *(rec.get("aliases") or [])]:
                norm = str(cand).strip().lower().replace("-", " ").replace("_", " ")
                if norm:
                    self.aliases[norm] = slug

    def get_brand(self, slug):
        direct = self.brands.get(str(slug).strip().lower())
        if direct is not None:
            return direct
        norm = str(slug).strip().lower().replace("-", " ").replace("_", " ")
        return self.brands.get(self.aliases.get(norm, ""), None)


@pytest.fixture
def named_graph():
    return _RealisticGraph(
        {
            "taylor_stitch": {"shopify_gid": "gid://shopify/Shop/1", "full_name": "Taylor Stitch"},
            "bape": {"shopify_gid": "gid://shopify/Shop/2", "full_name": "A Bathing Ape", "aliases": ["bape"]},
            "arcteryx": {
                "shopify_gid": ARCTERYX,
                "full_name": "Arc'teryx",
                "seller_class": "excluded",
            },
        }
    )


def test_display_names_route_to_catalog(named_graph):
    """THE REGRESSION. `_search_brand_names` sends "Taylor Stitch", the graph is keyed
    `taylor_stitch`, and the old exact-dict lookup resolved nothing — so every need took Branch A
    with reason `no_catalog_brand` and tier 1 served zero."""
    decision = route(["Taylor Stitch", "A Bathing Ape"], "tees", graph=named_graph)
    assert decision.engine == CATALOG
    assert decision.reason == "catalog"
    assert len(decision.shop_gids) == 2


def test_exclusion_still_holds_when_the_brand_arrives_by_display_name(named_graph):
    """The seller_class hole must not reopen through the resolution path — an excluded brand is
    excluded however it is spelled."""
    gids, resolved = resolve_shop_gids(["Arc'teryx"], named_graph)
    assert gids == []
    assert resolved == []


def test_a_brands_only_graph_still_resolves(graph):
    """BACK-COMPAT, asserted rather than assumed. Five fakes in this suite expose `.brands` and no
    `get_brand`; without the getattr fallback they would resolve nothing and pass anyway."""
    assert not hasattr(graph, "get_brand")
    gids, resolved = resolve_shop_gids(["sunspel"], graph)
    assert gids == [SUNSPEL]
    assert resolved == ["sunspel"]


def test_end_to_end_the_real_graph_routes_what_the_engine_actually_sends():
    """The two modules together, against the live brand_graph.jsonl — the seam neither module's
    own tests cover. Asserted as "at least one routable" rather than on a named brand, so editing
    a GID in the curated file cannot make this flaky."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.harness.engine import _search_brand_names

    g = get_brand_graph()
    slugs = [s for s, r in g.brands.items() if str(r.get("shopify_gid") or "").strip()][:4]
    if not slugs:  # a graph with no migrated rows is a valid state — nothing to assert
        pytest.skip("no shopify_gid rows in the graph")

    sent = _search_brand_names(slugs)
    assert sent != slugs, "expected display names, not slugs — the premise of this test"
    decision = route(sent, "tees", graph=g)
    assert decision.engine == CATALOG
    assert decision.shop_gids
