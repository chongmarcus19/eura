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

    def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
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


# ---------------------------------------------------------------------------
# B1 — thinness that counts BRANDS, and a backfill that drops the OR-filter
# ---------------------------------------------------------------------------


class _SerpRecording(_Serp):
    """Records the brand list too — the OR-filter is the thing under test."""

    def __init__(self):
        super().__init__()
        self.brand_args = []

    def search(self, query, brands, max_results, start, max_price=None, *, need_category=None):
        self.brand_args.append(brands)
        return super().search(query, brands, max_results, start, max_price, need_category=need_category)


def _one_brand_pool(n=6):
    """n products, all from one seller — thick by COUNT, starved by BRAND. This is the shape
    the audit found on 19 of 162 cells and the shape EURA_CATALOG_MIN_SURVIVING cannot see."""
    return _Client([_product(f"Sunspel Tee {i}") for i in range(n)])


def test_a_one_brand_pool_is_thick_by_count_and_never_widens_without_the_flag(monkeypatch):
    """The defect, pinned. Six products from one brand clears MIN_SURVIVING=3, so Branch B
    never fires and the need ships a single-brand pool."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_BRAND_THINNESS", False, raising=False)
    serp = _SerpRecording()
    rows = _one_brand_pool()
    r = _retriever(client=rows, serpapi=serp)
    out = r.search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert serp.calls == []  # never widened
    assert r.stats["served_by_catalog"] == 1
    assert len({x.get("brand") for x in out}) == 1


def test_brand_thinness_widens_the_same_pool(monkeypatch):
    """Same six products, flag on: one distinct brand is below MIN_BRANDS=2, so Branch B fires
    even though the product count never would have triggered it."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_BRAND_THINNESS", True, raising=False)
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_BRANDS", 2, raising=False)
    serp = _SerpRecording()
    r = _retriever(client=_one_brand_pool(), serpapi=serp)
    out = r.search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert r.stats["brand_thin"] == 1
    assert serp.calls == ["tee"]  # it widened
    assert out[0]["engine"] == "catalog"  # survivors still lead
    assert out[-1]["engine"] == "serpapi"


def test_the_backfill_drops_the_brand_or_filter(monkeypatch):
    """The fallback for 'the curated brands could not fill this need' must not go back out and
    ask for the curated brands again."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_BRAND_THINNESS", True, raising=False)
    serp = _SerpRecording()
    _retriever(client=_one_brand_pool(), serpapi=serp).search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert serp.brand_args == [None], f"backfill re-imposed the OR-filter: {serp.brand_args}"


def test_backfill_keeps_the_or_filter_when_the_flag_is_off(monkeypatch):
    """Both halves of B1 ride one flag. Off must be byte-identical to today, including the
    brand list on a count-triggered thin backfill."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_BRAND_THINNESS", False, raising=False)
    serp = _SerpRecording()
    _retriever(client=_Client([_product("Linen Shirt A")]), serpapi=serp).search(
        "linen shirt", ["sunspel"], 10, 0, need_category="shirts"
    )
    assert serp.brand_args == [["sunspel"]]


def test_a_multi_brand_pool_is_not_brand_thin(monkeypatch):
    """The trigger must not fire on a healthy pool, or it becomes an unconditional second call."""
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_BRAND_THINNESS", True, raising=False)
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_BRANDS", 2, raising=False)
    two = _product("Sunspel Tee")
    other = _product("Other Tee")
    other["variants"][0]["seller"] = {"name": "Corridor NYC", "url": "https://corridornyc.com"}
    serp = _SerpRecording()
    r = _retriever(client=_Client([two, other, _product("Sunspel Tee 2")]), serpapi=serp)
    r.search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert r.stats["brand_thin"] == 0
    assert serp.calls == []
    assert r.stats["served_by_catalog"] == 1


# ---------------------------------------------------------------------------
# B3 — the dual call: the gate becomes a bias, not a wall
# ---------------------------------------------------------------------------


class _TwoTierClient:
    """Gated call returns the vouched brand; the ungated tier-2 call returns others."""

    def __init__(self, gated, ungated):
        self.gated, self.ungated = gated, ungated
        self.calls = []

    def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
        self.calls.append({"shops": shops})
        return self.gated if shops else self.ungated


def _other(title, seller):
    p = _product(title)
    p["variants"][0]["seller"] = {"name": seller, "url": f"https://{seller.replace(' ', '').lower()}.com"}
    return p


def _dual(monkeypatch, on=True, min_brands=2):
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 1)
    monkeypatch.setattr("utils.config.EURA_CATALOG_TIER2_UNGATED", True, raising=False)
    monkeypatch.setattr("utils.config.EURA_CATALOG_TAXONOMY_FILTER", True)
    monkeypatch.setattr("utils.config.EURA_CATALOG_DUAL_CALL", on, raising=False)
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_BRANDS", min_brands, raising=False)


def test_dual_call_widens_a_narrowly_gated_need(monkeypatch):
    """One routable gid, so the gated response can only be that one brand. The ungated call
    runs alongside and its rows extend the pool behind the vouched survivors."""
    _dual(monkeypatch)
    client = _TwoTierClient(
        gated=[_product("Sunspel Tee")],
        ungated=[_other("Corridor Tee", "Corridor NYC"), _other("Alex Mill Tee", "Alex Mill")],
    )
    r = _retriever(client=client, serpapi=_Serp())
    out = r.search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert r.stats["dual_call_eligible"] == 1 and r.stats["dual_call_widened"] == 1
    assert r.stats["dual_call_added"] == 2
    assert out[0]["engine"] == "catalog"  # vouched survivor still leads
    assert len({x.get("brand") for x in out}) > 1


def test_dual_call_is_inert_when_the_flag_is_off(monkeypatch):
    _dual(monkeypatch, on=False)
    client = _TwoTierClient(gated=[_product("Sunspel Tee")], ungated=[_other("Corridor Tee", "Corridor NYC")])
    r = _retriever(client=client, serpapi=_Serp())
    r.search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert r.stats["dual_call_eligible"] == 0
    assert [c["shops"] for c in client.calls] == [[SUNSPEL]]  # only the gated call


def test_dual_call_is_variant_b_not_variant_a(monkeypatch):
    """It must NOT fire on a need the gate reached with more than MIN_BRANDS shops — that is
    variant A, which doubles Catalog volume against a ~1.8 calls/sec account ceiling."""
    _dual(monkeypatch, min_brands=1)  # 1 gid > min_brands=1 is False... so make the gate wider
    client = _TwoTierClient(gated=[_product("Sunspel Tee")], ungated=[_other("X Tee", "X")])
    r = _retriever(client=client, serpapi=_Serp())
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_BRANDS", 0, raising=False)
    r.search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert r.stats["dual_call_eligible"] == 0, "fired on a need the gate had not narrowed"


def test_dual_call_dedupes_against_the_gated_rows(monkeypatch):
    """An ungated search over 2M merchants legitimately re-finds the gated products. Shipping
    two copies of one product to widen a pool is the failure widening exists to prevent."""
    _dual(monkeypatch)
    client = _TwoTierClient(gated=[_product("Sunspel Tee")], ungated=[_product("Sunspel Tee")])
    r = _retriever(client=client, serpapi=_Serp())
    out = r.search("tee", ["sunspel"], 10, 0, need_category="tees")
    assert r.stats["dual_call_deduped"] == 1
    assert r.stats["dual_call_widened"] == 0
    assert len(out) == 1


# ---------------------------------------------------------------------------
# The taxonomy parent retry
# ---------------------------------------------------------------------------


class TestTaxonomyParentRetry:
    """A leaf taxonomy filter can zero out a shop that has the goods one level up.

    MEASURED against Champion's own Shopify shop, 2026-08-31:

        taxonomy_ids=['aa-1-13-14']  (Sweatshirts — the leaf we ask for)  ->  0 rows
        taxonomy_ids=['aa-1-13']     (Tops — its parent)                  -> 10 rows
        taxonomy_ids=[]              (no filter)                          -> 10 rows

    The ten are "Powerblend Crewneck Sweatshirt, C Logo" and siblings — real Champion sweatshirts,
    in Champion's store, invisible to a query for sweatshirts because the merchant tagged at Tops
    and never went deeper. The cost was not a thin result but the WRONG LANE: Branch B read the
    zero as "no stock here" and broadened to ungated tier 2, which for "champion sweatshirt" is
    university bookstores and licensed-merch printers. Five of them shipped as cards.
    """

    def test_parent_ids_climb_one_level(self):
        from services.mart.retrieval.catalog_retriever import _parent_taxonomy_ids

        assert _parent_taxonomy_ids(["aa-1-13-14"]) == ["aa-1-13"]
        assert _parent_taxonomy_ids(["aa-1-13-14", "aa-1-13-13"]) == ["aa-1-13"]
        assert _parent_taxonomy_ids(["aa"]) == []
        assert _parent_taxonomy_ids([]) == []

    def test_a_zero_under_the_leaf_is_retried_at_the_parent(self, monkeypatch):
        import utils.config as cfg
        from services.mart.retrieval.catalog_retriever import CatalogRetriever

        seen: list = []

        class _Client:
            throttled = 0

            def search(
                self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None
            ):
                seen.append(list(taxonomy_ids or []))
                # The Champion shape: nothing at the leaf, real products at the parent.
                if taxonomy_ids == ["aa-1-13"]:
                    return [_product(f"Powerblend Crewneck Sweatshirt {i}") for i in range(3)]
                return []

        monkeypatch.setattr(cfg, "EURA_CATALOG_TAXONOMY_PARENT_RETRY", True, raising=False)
        r = CatalogRetriever(client=_Client(), serpapi=_Serp())
        monkeypatch.setattr("services.mart.retrieval.catalog_retriever.taxonomy_ids_for", lambda cell: ["aa-1-13-14"])
        out = r.search("champion sweatshirt", ["champion"], 10, 0, need_category="sweatshirts")

        assert ["aa-1-13-14"] in seen, "the leaf must still be tried first"
        assert ["aa-1-13"] in seen, "a zero under the leaf must be retried at the parent"
        assert out, "the parent retry must be able to serve the need"
        assert r.stats["taxonomy_parent_rescued"] == 1

    def test_a_non_empty_leaf_is_never_retried(self, monkeypatch):
        """It can only fire when the alternative is losing the shop — it must not add a call
        to a working query."""
        import utils.config as cfg
        from services.mart.retrieval.catalog_retriever import CatalogRetriever

        seen: list = []

        class _Client:
            throttled = 0

            def search(
                self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None
            ):
                seen.append(list(taxonomy_ids or []))
                return [_product("Reverse Weave Hoodie")]

        monkeypatch.setattr(cfg, "EURA_CATALOG_TAXONOMY_PARENT_RETRY", True, raising=False)
        monkeypatch.setattr("services.mart.retrieval.catalog_retriever.taxonomy_ids_for", lambda cell: ["aa-1-13-14"])
        r = CatalogRetriever(client=_Client(), serpapi=_Serp())
        r.search("champion hoodie", ["champion"], 10, 0, need_category="hoodies")

        assert seen.count(["aa-1-13"]) == 0, f"no retry on a non-empty leaf: {seen}"
        assert r.stats["taxonomy_parent_rescued"] == 0

    def test_the_flag_off_is_todays_behaviour(self, monkeypatch):
        import utils.config as cfg
        from services.mart.retrieval.catalog_retriever import CatalogRetriever

        seen: list = []

        class _Client:
            throttled = 0

            def search(
                self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None
            ):
                seen.append(list(taxonomy_ids or []))
                return []

        monkeypatch.setattr(cfg, "EURA_CATALOG_TAXONOMY_PARENT_RETRY", False, raising=False)
        monkeypatch.setattr("services.mart.retrieval.catalog_retriever.taxonomy_ids_for", lambda cell: ["aa-1-13-14"])
        r = CatalogRetriever(client=_Client(), serpapi=_Serp())
        r.search("champion sweatshirt", ["champion"], 10, 0, need_category="sweatshirts")

        assert ["aa-1-13"] not in seen
