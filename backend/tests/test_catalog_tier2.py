"""R4 Pass B — TIER 2, the ungated Catalog call.

Marcus's three-tier waterfall (board id 4/6). Tier 1 is the GID-gated call over vouched brands,
tier 3 is SerpAPI and exists only for brands that are not on Shopify at all. Between them there was
nothing, so a need the 28 GID brands could not fill went straight to the open web — which is why a
demoted brand vanished instead of being replaced by another on-lane merchant, and why feeds ran
short. Measured on the Marcus re-run: 24 distinct brands across a 10-drop arc, one of them on 14
cards against a max_per_brand of 2, and `brand_cap` in 7 of 10 drops' short-reasons.

Fully offline — the Catalog client and SerpAPI are both faked. No network, no keys.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as cfg
from services.mart.retrieval.catalog_retriever import CatalogRetriever


# The gated call's `shops` value comes from the REAL brand graph, so these tests assert the SHAPE of
# the call sequence (was a shop filter sent, or not) rather than a specific GID — a GID is curated
# data and pinning one here would make this suite fail on a graph update that is none of its
# business.
def _shape(shops_seen: list) -> list[str]:
    return ["gated" if s else "ungated" for s in shops_seen]


def _row(title: str, shop: str = "shop") -> dict:
    """A Catalog product in the shape `catalog_mapper.to_feed_dict` can represent."""
    return {
        "title": title,
        "variants": [
            {
                "price": {"amount": "120.00", "currencyCode": "USD"},
                "url": f"https://{shop}.myshopify.com/p",
                "seller": {"url": f"https://{shop}.myshopify.com"},
            }
        ],
    }


class _FakeClient:
    def __init__(self, gated: list, ungated: list, raise_on_ungated: bool = False):
        self.gated, self.ungated, self.raise_on_ungated = gated, ungated, raise_on_ungated
        self.shops_seen: list = []

    def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
        self.shops_seen.append(shops)
        if shops is None:
            if self.raise_on_ungated:
                from services.mart.retrieval.catalog_client import CatalogError

                raise CatalogError("boom")
            return self.ungated
        return self.gated


class _FakeSerp:
    def __init__(self):
        self.calls = 0

    def search(self, query, brands, max_results, start, max_price=None, need_category=None):
        self.calls += 1
        return [{"title": "serpapi row"}]


@pytest.fixture
def tier2_on(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_CATALOG_TIER2_UNGATED", True, raising=False)


def _retriever(gated, ungated, **kw):
    client = _FakeClient(gated, ungated, **kw)
    serp = _FakeSerp()
    return CatalogRetriever(client=client, serpapi=serp, graph=None), client, serp


def test_a_thin_gated_pool_broadens_instead_of_reaching_for_serpapi(tier2_on):
    """Branch B. The gated call returns one survivor; tier 2 fills the rest from the open Shopify
    catalogue and SerpAPI is never called."""
    r, client, serp = _retriever([_row("Pleated Wool Trouser A")], [_row(f"Pleated Wool Trouser {c}") for c in "BCDE"])
    out = r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    assert len(out) == 5 and serp.calls == 0
    assert _shape(client.shops_seen) == ["gated", "ungated"], "gated first, then broadened"
    assert out[0]["title"] == "Pleated Wool Trouser A", "vouched survivors still lead"


def test_branch_a_reaches_catalog_before_serpapi(tier2_on):
    """CD ruling: a need whose steered brands carry NO GID is the LARGER tier-2 opportunity — 19% of
    needs, and today they never touch Catalog at all. There is no brand constraint to lose."""
    r, client, serp = _retriever([], [_row(f"Pleated Wool Trouser {c}") for c in "ABCD"])
    out = r.search("mens pleated wool trousers", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert len(out) == 4 and serp.calls == 0
    assert _shape(client.shops_seen) == ["ungated"], "no gated call is spent — Branch A knows before calling"
    assert r.stats["tier2_served_branch_a"] == 1


def test_an_unmapped_category_takes_no_ungated_call(tier2_on):
    """THE SAFETY ARGUMENT. Gated, an unmapped category is safe by accident — the pool is bounded by
    a handful of merchants. Ungated and unmapped it is a bare query across 2M merchants with a title
    regex as the only precision control, so it falls to tier 3 instead."""
    r, client, serp = _retriever([_row("Loafer A")], [_row(f"Loafer {c}") for c in "BCDE"])
    r.search("mens loafers", ["alex_mill"], 10, 0, need_category="loafers")
    assert serp.calls == 1 and r.stats["tier2_skipped_unmapped"] == 1 and r.stats["tier2_calls"] == 0
    assert "ungated" not in _shape(client.shops_seen), "no ungated call was made at all"


def test_no_category_at_all_still_reaches_shopify(tier2_on):
    """THE OTHER HALF OF THE SAFETY ARGUMENT, and the opposite answer.

    The test above is about a NAMED category this codebase has no node for — there, the caller
    knows what it asked for and guessing a node could zero it, so SerpAPI is the safer instrument.
    A conversational query has no category at all ("balaclava", "cargos", "tops", "carhartt wip"),
    and skipping the call for those sent every one of them to the open web: measured 13.5s and 32s
    on the SerpAPI path, past the 25s ceiling that cancels the search and loses it. There is no
    node to guess wrong here, and the user's own words are the precision control. Live Catalog with
    no filter answers all four in 313-627ms with on-target product.
    """
    r, client, serp = _retriever([], [_row(f"Balaclava {c}") for c in "ABCD"])
    out = r.search("balaclava", None, 10, 0, need_category=None)
    assert len(out) == 4 and serp.calls == 0
    assert _shape(client.shops_seen) == ["ungated"]
    assert r.stats["tier2_untyped_calls"] == 1
    assert r.stats["tier2_skipped_unmapped"] == 0, "an absent category is not an unmapped one"


def test_an_empty_string_category_counts_as_no_category():
    """`infer_spec_category` returns "" rather than None when it cannot place a query, and that is
    the value the conversational path actually passes. The two must not diverge."""
    import utils.config as cfg

    prior = getattr(cfg, "EURA_CATALOG_TIER2_UNGATED", False)
    cfg.EURA_CATALOG_TIER2_UNGATED = True
    try:
        r, client, serp = _retriever([], [_row("Cargo Pant")])
        out = r.search("cargos", None, 10, 0, need_category="")
        assert out and serp.calls == 0 and r.stats["tier2_untyped_calls"] == 1
    finally:
        cfg.EURA_CATALOG_TIER2_UNGATED = prior


def test_the_same_product_from_both_tiers_ships_once(tier2_on):
    """An ungated search over 2M merchants legitimately re-finds what the gated call just returned.
    Deduped on NORMALISED TITLE, matching `map_products` and `harness.identity` — Catalog assigns
    distinct ids to colourway siblings carrying identical titles, so an id-based dedup is a measured
    no-op and would let exactly these through."""
    dupe = _row("Pleated Wool Trouser A")
    r, _client, _serp = _retriever([dupe], [dupe, _row("Pleated Wool Trouser B"), _row("Pleated Wool Trouser C")])
    out = r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    assert [o["title"] for o in out] == ["Pleated Wool Trouser A", "Pleated Wool Trouser B", "Pleated Wool Trouser C"]
    assert r.stats["tier2_deduped"] == 1


def test_still_thin_after_broadening_falls_through_to_serpapi(tier2_on):
    """Tier 3 stays underneath both. Broadening is not a guarantee."""
    r, _client, serp = _retriever([_row("Trouser A")], [_row("Trouser B")])
    out = r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    assert serp.calls == 1
    assert [o["title"] for o in out[:2]] == ["Trouser A", "Trouser B"], "both Catalog tiers kept, serp appended"
    assert r.stats["tier2_served_branch_b"] == 0, "it did not satisfy the need, so it is not counted as serving"


def test_a_tier2_transport_failure_cannot_empty_a_need(tier2_on):
    """Same discipline as the tier-1 call: a transport failure is not a coverage finding, and tier 3
    is still underneath it."""
    r, _client, serp = _retriever([_row("Trouser A")], [], raise_on_ungated=True)
    out = r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    assert r.stats["tier2_error"] == 1 and serp.calls == 1 and out


def test_the_flag_off_path_is_the_shipped_behaviour(monkeypatch):
    """Default OFF — it merges dark exactly as the hybrid retriever did, so the frozen A/B arms and
    every existing measurement stay byte-identical."""
    monkeypatch.setattr(cfg, "EURA_CATALOG_TIER2_UNGATED", False, raising=False)
    assert cfg.EURA_CATALOG_TIER2_UNGATED is False
    r, client, serp = _retriever([_row("Trouser A")], [_row(f"Trouser {c}") for c in "BCDE"])
    out = r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    assert serp.calls == 1 and "ungated" not in _shape(client.shops_seen)
    assert len(out) == 2  # the one gated survivor + the serpapi row, exactly as before


def test_a_tier2_served_need_is_not_counted_as_a_fallback(tier2_on):
    """`fallback_rate_pct` is the number the tier decision gets made against and is documented as
    never being allowed to drift below the truth. A tier-2 need is Catalog-served."""
    r, _client, _serp = _retriever([_row("Trouser A")], [_row(f"Trouser {c}") for c in "BCDE"])
    r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    s = r.stats_summary()
    assert s["fallback_rate_pct"] == 0.0
    assert s["served_by_catalog_tier1"] == 0 and s["served_by_catalog_tier2"] == 1
    assert s["catalog_api_calls"] == 2, "both the gated and the ungated call are real API calls"


def test_tier2_rows_carry_engine_provenance(tier2_on):
    """So the per-need funnel attributes them. Tier 2 is still Catalog."""
    r, _client, _serp = _retriever([], [_row("Trouser A"), _row("Trouser B"), _row("Trouser C")])
    out = r.search("mens pleated wool trousers", ["no_gid"], 10, 0, need_category="trousers")
    assert {o.get("engine") for o in out} == {"catalog"}


def test_an_unvouched_merchant_already_sorts_below_a_vouched_one():
    """T4. The demote CD ruled for already EXISTS — `_apply_taste_sourcing` sorts on
    `(-tier, not in_graph, retailer_rank, i)`, and an unknown Shopify merchant is not in the brand
    graph. Building a second demote would double-count it. Pinned here so the ruling is satisfied by
    something observable rather than by an argument."""
    from services.mart.harness.engine import Product, _apply_taste_sourcing, _safe_graph
    from services.mart.harness.specs import ProductSpec

    def _p(brand, title, src):
        return Product.from_raw({"title": title, "brand": brand, "price": "$100", "source": src})

    pool = [
        _p("Some Small Shop", "Pleated Wool Trouser", "somesmallshop.myshopify.com"),
        _p("Alex Mill", "Standard Pleated Pant", "alexmill.com"),
    ]
    spec = ProductSpec(
        spec_id="x",
        query="q",
        intent="vouched",
        category="trousers",
        constraints={"currency": "USD"},
        user_context={"gender": "men", "taste_identity": "refined casual"},
    )
    assert [p.brand for p in _apply_taste_sourcing(pool, spec, _safe_graph())] == ["Alex Mill", "Some Small Shop"]


def test_the_route_reason_is_counted_even_when_tier_2_rescues_the_need(tier2_on):
    """The reason describes the routing DECISION, not which engine ended up serving. A need with no
    Catalog-routable brand still HAD no routable brand when tier 2 rescues it.

    Counting it inside `_serp` (as it was) made `no_catalog_brand` read 0 the moment tier 2 started
    absorbing Branch A — a diagnostic quietly reporting the opposite of the truth. Caught by
    `test_mixed_branches_under_concurrency_are_each_counted`."""
    r, _client, serp = _retriever([], [_row(f"Trouser {c}") for c in "ABCD"])
    r.search("mens pleated wool trousers", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert r.stats["no_catalog_brand"] == 1, "the branch is still what it was"
    assert r.stats["tier2_served_branch_a"] == 1 and serp.calls == 0


def test_the_route_reason_is_counted_exactly_once(tier2_on):
    """The other direction: when tier 2 cannot serve and SerpAPI takes it, the reason must not be
    counted twice — once at the decision and again inside `_serp`."""
    r, _client, serp = _retriever([], [])  # tier 2 returns nothing
    r.search("mens loafers", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert r.stats["no_catalog_brand"] == 1 and serp.calls == 1


def test_catalog_only_isolation_still_gives_tier_2_its_chance(tier2_on):
    """`catalog` mode exists so compare_engines and the contract test can measure ONE engine's
    coverage. Tier 2 IS Catalog, so skipping it in isolation would have made every future A/B report
    tier-1 coverage under the label "Catalog" and understate the engine against SerpAPI."""
    client = _FakeClient([], [_row(f"Trouser {c}") for c in "ABCD"])
    r = CatalogRetriever(fallback_enabled=False, client=client, serpapi=_FakeSerp(), graph=None)
    out = r.search("mens pleated wool trousers", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert len(out) == 4, "isolation must measure what Catalog can actually serve, both tiers"
    assert r.stats["no_catalog_brand"] == 1, "the branch is still reported honestly"


def test_a_tier2_pool_the_guard_empties_falls_through_to_tier_3(tier2_on):
    """The substitution-risk path. Tier 2 returns products and the silhouette guard rejects every
    one — an honest empty, not a transport failure. It must read as "tier 2 could not serve" so
    tier 3 still gets its turn, rather than shipping the need short."""
    # A boots need answered entirely with sneakers: the guard is documented as strict on footwear
    # precisely because that substitution is the one measured under gating.
    r, _client, serp = _retriever([], [_row(f"Mens Running Sneaker {c}") for c in "ABCD"])
    out = r.search("mens suede chelsea boots", ["no_gid_brand"], 10, 0, need_category="boots")
    assert r.stats["tier2_products"] == 4 and r.stats["tier2_guard_drops"] == 4
    assert serp.calls == 1, "an empty guarded pool must not swallow the need"
    assert out, "tier 3 served it"


# ---------------------------------------------------------------------------------------------
# R5 Pass E (Marcus, board id 74) — the TIER STAMP.
#
# `resolve_brand` exempts Catalog rows from title-derived brand recovery on the premise that "the
# router only gates to vouched shop GIDs". Tier 2 removed that premise, and the exemption then
# handed a RETAILER back as the brand — which killed the whole card-dislike accumulation channel,
# because `_resolve_card` uses the entry's brand as the ledger key.
#
# The exemption is now keyed on `catalog_tier`. THESE TESTS OWN THE SEAM between the field and the
# fix: if the retriever ever stops stamping it, the exemption silently reverts to firing on every
# row and the channel dies again with nothing to catch it.
# ---------------------------------------------------------------------------------------------


def test_the_ungated_call_stamps_tier_2(tier2_on):
    """The row an ungated call produces must say so, or `resolve_brand` cannot tell it apart from a
    gated one and keeps the retailer as the brand."""
    r, _client, _serp = _retriever([], [_row("Pleated Wool Trouser A")])
    out = r.search("mens pleated wool trousers", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert out and all(row["catalog_tier"] == 2 for row in out)


def test_the_gated_call_stamps_tier_1(tier2_on):
    """And the gated call must stamp 1 rather than nothing — the exemption is still correct there
    (the seller IS the brand), and a missing stamp would work only by falling through to a default."""
    # Enough survivors that Branch B does NOT broaden — below EURA_CATALOG_MIN_SURVIVING the
    # gated pool is topped up from tier 2 and the assertion would be reading tier-2 rows.
    r, client, _serp = _retriever([_row(f"Pleated Wool Trouser {c}") for c in "ABCD"], [])
    out = r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    assert _shape(client.shops_seen) == ["gated"], "fixture must not broaden or it pins the wrong tier"
    assert out and all(row["catalog_tier"] == 1 for row in out)


def test_the_stamp_survives_into_the_brand_the_ledger_keys_on(tier2_on):
    """END TO END, and the reason the stamp exists at all: an ungated row whose seller is a RETAILER
    must resolve to the real brand, because that string becomes the score key on a card dislike."""
    from services.fashion.brand_graph import brand_slug
    from services.mart.harness.brands import resolve_brand

    row = _row("Carhartt Men's Canvas Mesh Back Patch Cap")
    row["variants"][0]["seller"] = {"name": "Work N Gear", "url": "https://worknwear.example/"}

    r, _client, _serp = _retriever([], [row])
    out = r.search("mens caps", ["no_gid_brand"], 10, 0, need_category="hats")
    if not out:  # `hats` has no taxonomy mapping in some graph states — the seam is category-gated
        pytest.skip("category not tier-2 mapped in this graph state")
    resolved = resolve_brand(out[0])
    assert resolved == "Carhartt", f"the retailer leaked through as the brand: {resolved!r}"
    assert brand_slug(resolved) == "carhartt", "and it must reach a real ledger key, not ''"


# --- BGX: the OPEN REQUERY as a widening call -------------------------------------------------
#
# `engine._call_search` fires an ungated re-pull when the gated pool comes back thinner than
# `requery_below`. Until BGX that call reached the retriever with `need_category=None`, because the
# engine called `search_fn` directly and positionally, so `taxonomy_ids_for(None)` was empty and
# `_tier2` bailed before it ever made a call — the widening pull could never touch ungated Shopify
# and jumped straight to the open web. That inverts the ratified waterfall (Catalog is primary AND
# backfill; SerpAPI is for brands not on Shopify at all).


def test_widening_reaches_ungated_shopify_instead_of_the_open_web(tier2_on):
    """The behaviour change. A widening pull on a MAPPED category makes the tier-2 call and
    SerpAPI is never reached — previously impossible, whatever the category."""
    r, client, serp = _retriever([], [_row(f"Pleated Wool Trouser {c}") for c in "ABC"])
    out = r.search("mens pleated wool trousers", None, 10, 0, need_category="trousers", widening=True)
    assert _shape(client.shops_seen) == ["ungated"], "no gated call: a widening pull carries no brands"
    assert serp.calls == 0
    assert len(out) == 3 and all(row["catalog_tier"] == 2 for row in out)
    assert r.stats["widening_calls"] == 1 and r.stats["widening_served_tier2"] == 1


def test_widening_on_an_unmapped_category_still_falls_to_serpapi(tier2_on):
    """Tier 3 stays underneath. `watches` has no taxonomy node, so tier 2 cannot serve it and the
    open web still does — which is the correct outcome, not a regression."""
    r, client, serp = _retriever([], [_row("Field Watch")])
    out = r.search("mens field watch", None, 10, 0, need_category="watches", widening=True)
    assert client.shops_seen == [], "an unmapped category must not spend a tier-2 call"
    assert serp.calls == 1 and out
    assert r.stats["widening_served_serpapi"] == 1


def test_widening_does_not_count_as_a_need_or_as_a_coverage_failure(tier2_on):
    """THE COUNTER HYGIENE, and the reason it matters: `needs` is the denominator of
    `fallback_rate_pct` and `no_catalog_brand` is the counter the tier-1 regression was read off.
    A widening pull arrives with brands=None DELIBERATELY — a brand steer that was never attempted
    is not one that failed — so neither may move, or the widening mechanism improves its own
    reported rate."""
    r, _client, _serp = _retriever([_row(f"Trouser {c}") for c in "ABCD"], [_row("Ungated Trouser")])
    r.search("mens pleated wool trousers", ["alex_mill"], 10, 0, need_category="trousers")
    baseline = r.stats_summary()

    r.search("mens pleated wool trousers", None, 10, 0, need_category="trousers", widening=True)
    after = r.stats_summary()

    assert after["needs"] == baseline["needs"] == 1
    # `.get` rather than `[...]`: `stats` is a Counter spread into the summary, so a counter that
    # never moved is ABSENT rather than zero. Absent is the passing state here.
    assert after.get("no_catalog_brand", 0) == 0
    assert after["fallback_rate_pct"] == baseline["fallback_rate_pct"]
    assert after["served_by_catalog_tier1"] == baseline["served_by_catalog_tier1"]
    assert after["served_by_catalog_tier2"] == baseline["served_by_catalog_tier2"]


def test_widenings_unmapped_skip_is_namespaced_away_from_the_why_block(tier2_on):
    """`tier2_skipped_unmapped` feeds `_catalog_delta`'s `why`, which is read as per-NEED fallback
    attribution. A widening pull that found no mapping must not land in it — that is how Richard's
    single watches need would have read as two blocked needs."""
    r, _client, _serp = _retriever([], [])
    r.search("mens field watch", None, 10, 0, need_category="watches", widening=True)
    assert r.stats["widening_tier2_skipped_unmapped"] == 1
    assert r.stats["tier2_skipped_unmapped"] == 0


def test_widening_costs_are_still_counted_as_spend(tier2_on):
    """The volume counters stay SHARED on purpose. A tier-2 call costs the same whoever asked for
    it, so `catalog_api_calls` must not understate the bill just because the caller was a requery."""
    r, _client, _serp = _retriever([], [_row("Trouser A")])
    r.search("mens pleated wool trousers", None, 10, 0, need_category="trousers", widening=True)
    assert r.stats_summary()["catalog_api_calls"] == 1


# ---------------------------------------------------------------------------
# Branch A2 — tier 2 answered, but not about the brand they NAMED.
# ---------------------------------------------------------------------------


def test_a_named_brand_with_only_resellers_supplements_from_the_open_web(tier2_on):
    """Prod: "Can you find me some Uniqlo pants" returned Uniqlo pants from seven unrelated
    storefronts. Tier 2's justification on Branch A is that there is "no brand constraint to
    lose" — true for a generated need, false when the user named one. And the thinness check
    cannot catch it: ungated Shopify is never thin."""
    resellers = [{**_row(f"Uniqlo Pant {i}"), "seller_domain": f"reseller-{i}.myshopify.com"} for i in range(4)]
    r, client, serp = _retriever([], resellers)
    out = r.search("uniqlo pants", ["no_gid_brand"], 10, 0, need_category="trousers")

    assert serp.calls == 1, "the open web is consulted exactly once"
    assert len(out) > len(resellers), "the open-web rows are ADDED"
    assert r.stats["branch_a_no_first_party"] == 1


def test_the_resellers_are_kept_not_replaced(tier2_on):
    """Uniqlo pants from a third party beat no Uniqlo pants — the open web supplements."""
    resellers = [{**_row(f"Uniqlo Pant {i}"), "seller_domain": f"reseller-{i}.myshopify.com"} for i in range(4)]
    r, client, serp = _retriever([], resellers)
    out = r.search("uniqlo pants", ["no_gid_brand"], 10, 0, need_category="trousers")
    titles = {row.get("title") for row in out}
    assert all(f"Uniqlo Pant {i}" in titles for i in range(4)), "every reseller row survives"


def test_a_brand_shopify_actually_carries_spends_no_serpapi_call(tier2_on):
    """The volume guarantee. Cutting SerpAPI calls is why the mart moved to Shopify, so a brand
    Shopify serves first-party must never buy one."""
    # `trousers` because it is taxonomy-MAPPED — an unmapped category skips tier 2 entirely and
    # would test the wrong branch.
    first_party = [_row(f"Taylor Stitch Trouser {i}", shop="taylor-stitch") for i in range(4)]
    r, client, serp = _retriever([], first_party)
    out = r.search("taylor stitch trousers", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert serp.calls == 0
    assert len(out) == 4


def test_an_unnamed_need_is_unchanged(tier2_on):
    """Most needs name no brand. They must behave exactly as they did before Branch A2."""
    rows = [_row(f"Pleated Wool Trouser {c}") for c in "ABCD"]
    r, client, serp = _retriever([], rows)
    out = r.search("mens pleated wool trousers", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert serp.calls == 0 and len(out) == 4


# ---------------------------------------------------------------------------
# Soft deadline on the open-web leg (chat path) — commerce probe 2026-09-15.
# ---------------------------------------------------------------------------


class _SlowSerp(_FakeSerp):
    def __init__(self, delay: float):
        super().__init__()
        self.delay = delay

    def search(self, query, brands, max_results, start, max_price=None, need_category=None):
        import time as _t

        _t.sleep(self.delay)
        return super().search(query, brands, max_results, start, max_price, need_category)


def _deadline_retriever(ungated, serp, deadline=0.2):
    return CatalogRetriever(
        fallback_enabled=True,
        client=_FakeClient([], ungated),
        serpapi=serp,
        graph=None,
        openweb_soft_deadline=deadline,
    )


def _resellers():
    return [{**_row(f"Uniqlo Pant {i}"), "seller_domain": f"reseller-{i}.myshopify.com"} for i in range(4)]


def test_a_late_open_web_leg_ships_the_catalog_rows_it_already_has(tier2_on):
    """Prod text door: twelve reseller rows in hand, SerpAPI 11s x 2, "Couldn't pull anything clean"."""
    r = _deadline_retriever(_resellers(), _SlowSerp(1.0), deadline=0.1)
    out = r.search("uniqlo pants", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert [row["title"] for row in out] == [f"Uniqlo Pant {i}" for i in range(4)]
    assert r.stats["serp_soft_deadline"] == 1


def test_an_open_web_leg_inside_the_deadline_still_merges(tier2_on):
    r = _deadline_retriever(_resellers(), _SlowSerp(0.0), deadline=2.0)
    out = r.search("uniqlo pants", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert len(out) == 5 and r.stats["serp_soft_deadline"] == 0


def test_a_saturated_pool_skips_the_open_web_instead_of_timing_out_in_the_queue(tier2_on, monkeypatch):
    import threading

    from services.mart.retrieval import catalog_retriever as cr

    gate = threading.Event()
    monkeypatch.setattr(cr, "_OPENWEB_QUEUE_MAX_WAIT_S", 0.05)
    blockers = [cr._OPENWEB_POOL.submit(gate.wait, 2.0) for _ in range(cr._OPENWEB_POOL._max_workers)]
    try:
        r = _deadline_retriever(_resellers(), _SlowSerp(0.0), deadline=1.0)
        out = r.search("uniqlo pants", ["no_gid_brand"], 10, 0, need_category="trousers")
        assert len(out) == 4 and r.stats["serp_skipped_pool_full"] == 1
    finally:
        gate.set()
        for b in blockers:
            b.result()


def test_without_a_deadline_the_open_web_leg_is_synchronous(tier2_on):
    """Feed, harness and fixtures build the retriever with no deadline: byte-identical behaviour."""
    r = CatalogRetriever(
        fallback_enabled=True, client=_FakeClient([], _resellers()), serpapi=_SlowSerp(0.3), graph=None
    )
    out = r.search("uniqlo pants", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert len(out) == 5 and r.stats["serp_soft_deadline"] == 0


def test_generic_accessories_race_an_untyped_catalog_call(tier2_on):
    r = _deadline_retriever([_row("Brown Leather Belt")], _SlowSerp(1.0), deadline=0.1)
    out = r.search("mens brown leather belt", None, 10, 0, need_category="accessories")
    assert [row["title"] for row in out] == ["Brown Leather Belt"]
    assert r.stats["accessories_catalog_served"] == 1


def test_accessories_prefer_serpapi_when_it_is_in_time(tier2_on):
    r = _deadline_retriever([_row("Brown Leather Belt")], _SlowSerp(0.0), deadline=2.0)
    out = r.search("mens brown leather belt", None, 10, 0, need_category="accessories")
    assert out == [{"title": "serpapi row"}] and r.stats["accessories_serp_served"] == 1


class _RaisingSerp(_FakeSerp):
    def search(self, *a, **kw):
        raise RuntimeError("serpapi 500")


def test_an_open_web_leg_that_raises_still_serves_the_catalog_rows(tier2_on):
    """The soft-deadline worker swallows a SerpAPI exception into the rows already in hand; it must
    not surface as an empty need or propagate out of the retriever."""
    r = _deadline_retriever(_resellers(), _RaisingSerp(), deadline=1.0)
    out = r.search("uniqlo pants", ["no_gid_brand"], 10, 0, need_category="trousers")
    assert [row["title"] for row in out] == [f"Uniqlo Pant {i}" for i in range(4)]


def test_accessories_with_nothing_from_either_lane_return_empty_not_an_error(tier2_on):
    class _EmptySerp(_FakeSerp):
        def search(self, *a, **kw):
            return []

    r = _deadline_retriever([], _EmptySerp(), deadline=0.1)
    assert r.search("mens canvas tote bag", None, 10, 0, need_category="accessories") == []
