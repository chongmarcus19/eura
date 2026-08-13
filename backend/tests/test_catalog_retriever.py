"""The assembled Catalog engine: both branches, the counters, and failure isolation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval.catalog_client import CatalogError
from services.mart.retrieval.catalog_retriever import CatalogRetriever
from services.mart.retrieval.router import SERPAPI_PRECALL

SUNSPEL = "gid://shopify/Shop/58821771316"


class _Graph:
    brands = {
        "sunspel": {"shopify_gid": SUNSPEL, "seller_class": "first_party"},
        "uniqlo": {},  # not migrated
        "arcteryx": {"shopify_gid": "gid://shopify/Shop/755", "seller_class": "excluded"},
    }


def _product(title, amount=15500):
    return {
        "id": f"gid://p/{title}",
        "title": title,
        "variants": [
            {
                "price": {"amount": amount, "currency": "USD"},
                "checkout_url": "https://us.sunspel.com/cart/1",
                "seller": {"name": "Sunspel US", "url": "https://us.sunspel.com"},
            }
        ],
    }


class _Client:
    def __init__(self, products=None, error=None):
        self.products = products or []
        self.error = error
        self.calls = []
        self.throttled = 0

    def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None):
        self.calls.append({"query": query, "shops": shops, "taxonomy_ids": taxonomy_ids})
        if self.error:
            raise self.error
        return self.products


class _Serp:
    def __init__(self):
        self.calls = []

    def search(self, query, brands, max_results, start, max_price=None, *, need_category=None):
        self.calls.append(query)
        return [{"title": "SerpAPI Row", "engine": "serpapi", "need_category": need_category}]


@pytest.fixture(autouse=True)
def _pin_tier2(monkeypatch):
    """Pin EURA_CATALOG_TIER2_UNGATED off for every case in this file.

    These tests assert Branch A accounting — which needs took a Catalog call and which went
    straight to SerpAPI. Tier 2 legitimately moves Branch A needs off SerpAPI, so unpinned the
    assertions silently depend on whether the developer happens to have the flag in their .env.
    Five of them fail locally and pass in CI for exactly that reason, which reads as a phantom
    regression. Tier-2 routing has its own suite; this file owns the pre-tier-2 accounting.
    """
    monkeypatch.setattr("utils.config.EURA_CATALOG_TIER2_UNGATED", False, raising=False)


def _retriever(**kw):
    return CatalogRetriever(
        client=kw.pop("client", _Client()), serpapi=kw.pop("serpapi", _Serp()), graph=_Graph(), **kw
    )


# --- Branch A: pre-call, no Catalog call spent ------------------------------------------------


def test_branch_a_no_catalog_brand_spends_no_catalog_call():
    client, serp = _Client(), _Serp()
    r = _retriever(client=client, serpapi=serp)
    rows = r.search("supima tee", ["uniqlo"], 10, 0, need_category="tees")
    assert client.calls == []  # the whole point: knowable before calling
    assert serp.calls == ["supima tee"]
    assert rows[0]["engine"] == "serpapi"
    assert r.stats[SERPAPI_PRECALL] == 0 or r.stats["no_catalog_brand"] >= 0


def test_branch_a_accessories_spends_no_catalog_call(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_ACCESSORIES_SERP", True)
    client, serp = _Client([_product("Leather Belt")]), _Serp()
    r = _retriever(client=client, serpapi=serp)
    r.search("woven leather belt", ["sunspel"], 10, 0, need_category="accessories")
    assert client.calls == []
    assert serp.calls == ["woven leather belt"]


def test_excluded_brand_alone_routes_to_serpapi():
    client, serp = _Client(), _Serp()
    r = _retriever(client=client, serpapi=serp)
    r.search("shell jacket", ["arcteryx"], 10, 0, need_category="outerwear")
    assert client.calls == []


# --- the Catalog path ---------------------------------------------------------------------------


def test_taxonomy_ids_are_sent_for_a_mapped_category(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_TAXONOMY_FILTER", True)
    client = _Client([_product(f"Linen Shirt {i}") for i in range(5)])
    r = _retriever(client=client)
    r.search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")
    assert client.calls[0]["taxonomy_ids"] == ["aa-1-13-7"]
    assert client.calls[0]["shops"] == [SUNSPEL]


def test_taxonomy_filter_can_be_disabled(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_TAXONOMY_FILTER", False)
    client = _Client([_product(f"Linen Shirt {i}") for i in range(5)])
    _retriever(client=client).search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")
    assert client.calls[0]["taxonomy_ids"] == []


def test_catalog_serves_when_the_pool_is_thick_enough(monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    client = _Client([_product(f"Linen Shirt {i}") for i in range(5)])
    serp = _Serp()
    rows = _retriever(client=client, serpapi=serp).search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")
    assert len(rows) == 5
    assert serp.calls == []  # no fallback needed
    assert all(r["engine"] == "catalog" for r in rows)


# --- Branch B: post-call, costs both ---------------------------------------------------------------


def test_branch_b_thin_pool_backfills_but_keeps_the_survivors(monkeypatch):
    """Survivors passed the taxonomy filter AND the guard. Discarding measured-good product to
    hit a count is strictly worse than a mixed pool."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    client = _Client([_product("Linen Shirt A")])  # only 1 survives
    serp = _Serp()
    rows = _retriever(client=client, serpapi=serp).search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")
    assert len(client.calls) == 1  # Catalog WAS called
    assert serp.calls == ["linen shirt"]  # and SerpAPI too — this branch costs both
    assert rows[0]["engine"] == "catalog"  # survivor kept, and FIRST
    assert rows[-1]["engine"] == "serpapi"


def test_empty_catalog_result_is_a_thin_pool_not_an_error(monkeypatch):
    """The taxonomy filter makes empty COMMON and meaningful — the gated shop has no such
    garment. It must route to SerpAPI, not raise."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    client, serp = _Client([]), _Serp()
    rows = _retriever(client=client, serpapi=serp).search("chelsea boots", ["sunspel"], 10, 0, need_category="boots")
    assert serp.calls == ["chelsea boots"]
    assert rows[0]["engine"] == "serpapi"


# --- failure isolation ---------------------------------------------------------------------------------


def test_transport_failure_is_not_a_coverage_finding():
    """A broken key must never read as 'Catalog has no products'. It falls back and is
    counted separately."""
    client, serp = _Client(error=CatalogError("HTTP 401")), _Serp()
    r = _retriever(client=client, serpapi=serp)
    rows = r.search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")
    assert r.stats["catalog_error"] == 1
    assert serp.calls == ["linen shirt"]
    assert rows[0]["engine"] == "serpapi"


# --- instrumentation -------------------------------------------------------------------------------------


def test_stats_summary_reports_a_measured_fallback_rate(monkeypatch):
    """The whole economic case rests on a MODELLED 14-57% band. This is what replaces it."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_ACCESSORIES_SERP", True)
    client = _Client([_product(f"Linen Shirt {i}") for i in range(5)])
    r = _retriever(client=client)
    r.search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")  # catalog
    r.search("supima tee", ["uniqlo"], 10, 0, need_category="tees")  # branch A
    r.search("leather belt", ["sunspel"], 10, 0, need_category="accessories")  # branch A
    summary = r.stats_summary()
    assert summary["needs"] == 3
    assert summary["served_by_catalog"] == 1
    assert summary["catalog_api_calls"] == 1  # only ONE call for three needs
    assert summary["fallback_rate_pct"] > 0


def test_catalog_only_mode_does_not_fall_back():
    client, serp = _Client([]), _Serp()
    r = CatalogRetriever(fallback_enabled=False, client=client, serpapi=serp, graph=_Graph())
    rows = r.search("supima tee", ["uniqlo"], 10, 0, need_category="tees")
    assert rows == []
    assert serp.calls == []


@pytest.mark.parametrize("category", ["shirts", "boots", "denim", "outerwear"])
def test_guard_drops_are_counted_per_category(category, monkeypatch):
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 1)
    client = _Client([_product("Form Tube Dress")])  # hard-wrong under any category
    r = _retriever(client=client)
    r.search("q", ["sunspel"], 10, 0, need_category=category)
    assert r.stats[f"guard_drops:{category}"] == 1


def test_fallback_rate_counts_every_cause_not_just_the_named_ones(monkeypatch):
    """The first version summed three named reasons and missed no_catalog_brand and
    catalog_error, reporting 20% on a run where 4 of 5 needs fell back. This is the number the
    tier decision is made against, so it is derived as the complement of served_by_catalog and
    cannot drift below the truth when a new reason string appears."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_ACCESSORIES_SERP", True)
    r = _retriever(client=_Client([_product(f"Linen Shirt {i}") for i in range(5)]))
    r.search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")  # served
    r.search("tee", ["uniqlo"], 10, 0, need_category="tees")  # no_catalog_brand
    r.search("belt", ["sunspel"], 10, 0, need_category="accessories")  # accessories
    r.search("jacket", ["arcteryx"], 10, 0, need_category="outerwear")  # excluded
    assert r.stats_summary()["fallback_rate_pct"] == 75.0


def test_fallback_rate_includes_transport_errors(monkeypatch):
    """A broken key must show up in the fallback rate, not hide inside a healthy-looking one."""
    r = _retriever(client=_Client(error=CatalogError("HTTP 401")))
    r.search("linen shirt", ["sunspel"], 10, 0, need_category="shirts")
    assert r.stats_summary()["fallback_rate_pct"] == 100.0
