"""Unit tests for the Mart test harness — deterministic axes + engine plumbing.

Fully offline: a fake search_fn is injected so no SerpAPI call is made, and
with_taste=False / check_links=False keep the LLM and network out of the loop.
The taste axis (LLM) and link-resolution (network) are exercised separately,
manually, against the live baseline — not here.

Run:  cd backend && pytest tests/test_mart_harness.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness import brand_gate as bg
from services.mart.harness import grader, runner
from services.mart.harness.domains import (
    classify_domain,
    is_affiliate_link,
    is_known_dropship,
    is_value_brand,
    parse_price,
)
from services.mart.harness.engine import (
    ENGINE_CONFIGS,
    EngineConfig,
    Product,
    resolve_config,
    run_spec_through_engine,
)
from services.mart.harness.specs import (
    DEPTH_CATEGORIES,
    Expected,
    ProductSpec,
    count_by_category,
    get_spec_set,
    list_spec_sets,
)

# --- Fixtures: raw SerpAPI-shaped product dicts ---------------------------------


def _raw(pid, title, brand, price, source, url, currency="USD"):
    return {
        "product_id": pid,
        "title": title,
        "brand": brand,
        "price": price,
        "currency": currency,
        "image_url": "https://img/x.jpg",
        "product_url": url,
        "source": source,
        "rating": 4.5,
        "reviews": 100,
    }


DM_BLACK = _raw(
    "p1",
    "Dr. Martens 1460 Smooth Leather Boots Black",
    "Dr. Martens",
    "$170.00",
    "drmartens.com",
    "https://www.drmartens.com/1460-black",
)
DM_CHERRY = _raw(
    "p2",
    "Dr. Martens 1460 Cherry Red Boots",
    "Dr. Martens",
    "$170.00",
    "nordstrom.com",
    "https://www.nordstrom.com/dm-cherry",
)
JUNK = _raw(
    "p3", "1460 Style Black Boots Cheap", "Generic", "$29.00", "aliexpress.com", "https://www.aliexpress.com/item/123"
)
OVER_BUDGET = _raw(
    "p4", "Dr. Martens 1460 Black Limited", "Dr. Martens", "$320.00", "ssense.com", "https://www.ssense.com/dm"
)
AFFILIATE = _raw(
    "p5",
    "Dr. Martens 1460 Black",
    "Dr. Martens",
    "$165.00",
    "endclothing.com",
    "https://go.skimresources.com/?id=1&url=end.com/dm",
)


def _fake_search(results):
    def _fn(query, brands, max_results, start):
        return results[:max_results]

    return _fn


def _capturing_search(results):
    """Like _fake_search but records each (query, brands) call for assertions."""
    calls: list[dict] = []

    def _fn(query, brands, max_results, start):
        calls.append({"query": query, "brands": brands})
        return results[:max_results]

    _fn.calls = calls
    return _fn


# --- domains.py -----------------------------------------------------------------


def test_parse_price_symbols_and_commas():
    assert parse_price("$29.99") == (29.99, "USD")
    assert parse_price("£150") == (150.0, "GBP")
    assert parse_price("1,299.00") == (1299.0, None)
    assert parse_price(None) == (None, None)
    assert parse_price("call for price") == (None, None)


def test_classify_domain():
    assert classify_domain("aliexpress.com") == "junk"
    assert classify_domain("https://sub.aliexpress.com/x") == "junk"
    assert classify_domain("ebay.co.uk") == "marketplace"
    assert classify_domain("drmartens.com") == "ok"
    assert classify_domain("") == "ok"


def test_is_affiliate_link():
    assert is_affiliate_link("https://go.skimresources.com/?url=x")
    assert is_affiliate_link("https://shop.com/x?tag=eura-21")
    assert not is_affiliate_link("https://www.drmartens.com/1460-black")


# --- engine.py ------------------------------------------------------------------


def test_product_from_raw_normalizes():
    p = Product.from_raw(DM_BLACK)
    assert p.price_amount == 170.0
    assert p.price_currency == "USD"
    assert p.domain == "drmartens.com"
    assert p.title.startswith("Dr. Martens 1460")


def test_engine_runs_with_fake_search():
    spec = ProductSpec(spec_id="t", query="black dr martens")
    counters: dict[str, int] = {}
    products = run_spec_through_engine(spec, "raw_serpapi", _fake_search([DM_BLACK, JUNK]), counters=counters)
    assert len(products) == 2
    assert counters["search_calls"] == 1


def test_phase3_flags_are_guarded():
    # brand_gate is now implemented (W1.1); rerank / affiliate_wrap remain guarded.
    for flag in ("rerank", "affiliate_wrap"):
        cfg = EngineConfig(name="w1", **{flag: True})
        spec = ProductSpec(spec_id="t", query="x")
        with pytest.raises(NotImplementedError):
            run_spec_through_engine(spec, cfg, _fake_search([DM_BLACK]))


def test_resolve_config_rejects_unknown_fields():
    with pytest.raises(ValueError):
        resolve_config({"name": "bad", "nonsense": True})


# --- brand_gate: the selection ranker (uses the real brand graph, read-only) ----


def test_brand_gate_registered_and_resolves():
    assert "brand_gate" in ENGINE_CONFIGS
    cfg = resolve_config("brand_gate")
    assert cfg.brand_gate is True


def test_idf_demotes_universal_tag():
    from services.fashion.brand_graph import get_brand_graph

    idf = bg._idf_weights(get_brand_graph())
    # casual-default sits on ~22/30 brands; outdoor/athletic are rare -> heavier.
    assert idf["casual-default"] < idf["outdoor"]
    assert idf["casual-default"] < idf["minimalist"]


def test_resolve_budget_ceiling_order():
    explicit = ProductSpec(spec_id="b", query="q", category="suiting", constraints={"budget_max": 500})
    assert bg.resolve_budget_ceiling(explicit) == 500.0
    # No explicit budget -> learned spend wins over the authored band.
    cold = ProductSpec(spec_id="b", query="q", category="suiting")
    assert bg.resolve_budget_ceiling(cold, learned_spend=420) == 420.0
    # Nothing given -> authored cold-start band for the category.
    assert bg.resolve_budget_ceiling(cold) == 600.0


def test_brand_gate_bypasses_open_intent_identical():
    """Open intent must hit raw_serpapi: same query, brands=None, same results."""
    spec = ProductSpec(
        spec_id="open_af1",
        query="white leather Nike Air Force 1",
        intent="open",
        category="streetwear_sneakers",
        constraints={"color": "white", "budget_max": 130, "currency": "USD"},
        user_context={"taste_identity": "streetwear"},
    )
    raw_fn = _capturing_search([DM_BLACK, JUNK])
    gate_fn = _capturing_search([DM_BLACK, JUNK])
    raw = run_spec_through_engine(spec, "raw_serpapi", raw_fn, counters={})
    gate_counters: dict = {}
    gated = run_spec_through_engine(spec, "brand_gate", gate_fn, counters=gate_counters)
    assert [p.product_id for p in raw] == [p.product_id for p in gated]
    assert raw_fn.calls[0] == gate_fn.calls[0]  # identical query + brands=None
    assert gate_fn.calls[0]["brands"] is None
    assert gate_counters["brand_gate"]["bypassed"] is True


def test_brand_gate_selects_brands_for_covered_category():
    """Vouched knit (graph-covered) -> brand-biased single call, no requery."""
    spec = ProductSpec(
        spec_id="v_knit",
        query="a knit that fits my style",
        intent="vouched",
        category="old_money_knit",
        constraints={"budget_max": 250, "currency": "USD"},
        user_context={"taste_identity": "old-money, heritage"},
    )
    fn = _capturing_search([DM_BLACK])
    counters: dict = {}
    run_spec_through_engine(spec, "brand_gate", fn, counters=counters)
    gate = counters["brand_gate"]
    assert counters["search_calls"] == 1  # <=1 call on the bias path
    assert gate["bypassed"] is False
    assert gate["requery"] is False
    assert gate["selected"], "expected graph knitwear brands to be selected"
    assert fn.calls[0]["brands"] == gate["selected"]  # the bias reached the call


def test_brand_gate_requeries_uncovered_category_no_offcategory_brands():
    """Suiting has zero graph coverage -> open-web requery, never off-category brands."""
    spec = ProductSpec(
        spec_id="v_suit",
        query="first proper charcoal business suit",
        intent="vouched",
        category="suiting",
        constraints={"budget_max": 700, "currency": "USD"},
        user_context={"taste_identity": "old-money, classic"},
    )
    fn = _capturing_search([DM_BLACK])
    counters: dict = {}
    run_spec_through_engine(spec, "brand_gate", fn, counters=counters)
    gate = counters["brand_gate"]
    assert gate["requery"] is True
    assert gate["selected"] == []
    assert counters["search_calls"] == 1  # still <=1 call
    assert fn.calls[0]["brands"] is None  # NO off-category graph brands injected
    assert "suit" in fn.calls[0]["query"].lower()  # query tightened on the garment


def test_brand_gate_filtered_registered():
    assert "brand_gate_filtered" in ENGINE_CONFIGS
    cfg = resolve_config("brand_gate_filtered")
    assert cfg.brand_gate is True and cfg.constraint_filter is True


def test_constraint_filter_drops_over_budget():
    spec = ProductSpec(spec_id="cf", query="x", constraints={"budget_max": 150, "currency": "USD"})
    items = [
        _raw("a", "Item A", "BrA", "$100.00", "a.com", "https://a.com"),
        _raw("b", "Item B", "BrB", "$120.00", "b.com", "https://b.com"),
        _raw("c", "Item C", "BrC", "$140.00", "c.com", "https://c.com"),
        DM_BLACK,  # $170 — over budget
        OVER_BUDGET,  # $320 — over budget
    ]
    out = run_spec_through_engine(spec, {"name": "cf", "constraint_filter": True}, _fake_search(items))
    assert len(out) == 3  # the two over-budget items are dropped
    assert all(p.price_amount <= 150 for p in out)


def test_constraint_filter_floor_keeps_cheapest_when_all_over():
    spec = ProductSpec(spec_id="cf2", query="x", constraints={"budget_max": 50, "currency": "USD"})
    items = [
        _raw("a", "Item A", "BrA", "$100.00", "a.com", "https://a.com"),
        _raw("b", "Item B", "BrB", "$120.00", "b.com", "https://b.com"),
        DM_BLACK,  # $170
        OVER_BUDGET,  # $320
    ]
    counters: dict = {}
    out = run_spec_through_engine(
        spec, {"name": "cf", "constraint_filter": True}, _fake_search(items), counters=counters
    )
    # Nothing is in budget -> floor backfills the 3 cheapest rather than an empty feed.
    assert len(out) == 3
    assert max(p.price_amount for p in out) == 170.0  # the $320 is dropped, $100/120/170 kept
    assert counters["constraint_filter"]["dropped"] == 1


def test_constraint_filter_off_by_default_for_raw():
    spec = ProductSpec(spec_id="cf3", query="x", constraints={"budget_max": 150, "currency": "USD"})
    items = [_raw("a", "Item A", "BrA", "$100.00", "a.com", "https://a.com"), DM_BLACK, OVER_BUDGET]
    out = run_spec_through_engine(spec, "raw_serpapi", _fake_search(items))
    assert len(out) == 3  # raw_serpapi unchanged — over-budget items still present


def test_brand_gate_compare_runs_and_emits_legitimacy_delta():
    fn = _fake_search([DM_BLACK, JUNK, DM_CHERRY])
    cmp = asyncio.run(
        runner.compare_engines(
            "starter_v1", "raw_serpapi", "brand_gate", search_fn=fn, with_taste=False, check_links=False
        )
    )
    assert "legitimacy" in cmp["by_axis_delta"]
    assert cmp["config_b"]["brand_gate"] is True


# --- grader: retrieval ----------------------------------------------------------


def test_retrieval_hit_and_exclusion():
    spec = ProductSpec(
        spec_id="t",
        query="black dm 1460",
        expected=Expected(brand="dr_martens", must_include=["1460", "black"], must_exclude=["cherry"]),
    )
    products = [Product.from_raw(r) for r in (DM_CHERRY, DM_BLACK)]
    res = grader.grade_retrieval(products, spec)
    assert res.applicable and res.detail["hit"]
    # DM_BLACK is the match; DM_CHERRY is excluded -> first match at rank 2.
    assert res.detail["first_match_rank"] == 2
    assert res.score == 0.7


def test_retrieval_not_applicable_without_expected():
    spec = ProductSpec(spec_id="t", query="a nice knit")
    res = grader.grade_retrieval([Product.from_raw(DM_BLACK)], spec)
    assert not res.applicable and res.score is None


# --- grader: constraints --------------------------------------------------------


def test_constraints_color_budget_currency():
    spec = ProductSpec(
        spec_id="t", query="black dm", constraints={"color": "black", "budget_max": 200, "currency": "USD"}
    )
    products = [Product.from_raw(r) for r in (DM_BLACK, OVER_BUDGET, DM_CHERRY)]
    res = grader.grade_constraints(products, spec)
    # DM_BLACK: black+under budget = satisfy. OVER_BUDGET: over budget = fail.
    # DM_CHERRY: not black = fail.
    assert res.detail["satisfying"] == 1
    assert res.detail["verdict_tally"]["budget:fail"] == 1
    assert res.detail["verdict_tally"]["color:fail"] == 1


def test_constraints_currency_mismatch_is_unknown():
    spec = ProductSpec(spec_id="t", query="x", constraints={"budget_max": 100, "currency": "GBP"})
    res = grader.grade_constraints([Product.from_raw(DM_BLACK)], spec)  # price is USD
    assert res.detail["verdict_tally"]["budget:unknown"] == 1


# --- grader: junk ---------------------------------------------------------------


def test_junk_rate_and_histogram():
    products = [Product.from_raw(r) for r in (DM_BLACK, JUNK, DM_CHERRY)]
    res = grader.grade_junk(products)
    assert res.detail["junk_count"] == 1
    assert abs(res.detail["junk_rate"] - 1 / 3) < 1e-9
    assert abs(res.score - 2 / 3) < 1e-9
    assert "aliexpress.com" in res.detail["source_histogram"]


# --- grader: allowlist (uses the real brand graph, read-only) -------------------


def test_allowlist_unknown_brand_scores_low():
    fake = _raw("z", "Zzznotabrand Mystery Hoodie", "Zzznotabrand", "$20", "weird.shop", "https://weird.shop/x")
    res = grader.grade_allowlist([Product.from_raw(fake)])
    assert res.applicable
    assert res.detail["on_allowlist"] == 0
    assert res.score == 0.0


# --- grader: legitimacy (deterministic; independent of the taste judge) ---------


def test_is_known_dropship_matches_authored_blocklist():
    assert is_known_dropship("Pomuyoo")
    assert is_known_dropship("Suits Outlets")  # multi-word phrase
    assert is_known_dropship("", "cicinia", "")  # any field
    assert not is_known_dropship("Drake's", "drakes.com")
    assert not is_known_dropship("")
    # SHEIN is cheap-but-real, NOT a scam — it must not hit the hard blocklist.
    assert not is_known_dropship("SHEIN")


def test_value_brand_vs_scam_split():
    assert is_value_brand("SHEIN")
    assert is_value_brand("", "romwe", "")
    assert not is_value_brand("Pomuyoo")  # a scam is not "value"
    assert not is_value_brand("Drake's")  # a real brand is not fast-fashion
    # domains: SHEIN classifies value (not junk); aliexpress stays junk.
    assert classify_domain("shein.com") == "value"
    assert classify_domain("https://us.shein.com/x") == "value"
    assert classify_domain("aliexpress.com") == "junk"


def test_legitimacy_value_scores_between_scam_and_real():
    shein = _raw("v1", "Linen Button Up Shirt White", "SHEIN", "$12", "SHEIN", "https://shein.com/x")
    res = grader.grade_legitimacy([Product.from_raw(shein)])
    row = res.detail["per_product"][0]
    assert row["score"] == 0.4  # value: above junk (0.1)/scam (0.0), below vouched
    assert "value" in row["reason"]


def test_legitimacy_dropshipper_low_graph_brand_high():
    dropship = _raw("d1", "Mens Classic Wedding Suit 3 Piece", "Pomuyoo", "$129", "Pomuyoo", "https://pomuyoo.com/suit")
    graph_brand = _raw(
        "g1", "Uniqlo Supima Cotton Crew Neck T-Shirt", "Uniqlo", "$19.90", "Uniqlo", "https://www.uniqlo.com/tee"
    )
    res = grader.grade_legitimacy([Product.from_raw(r) for r in (dropship, graph_brand)])
    assert res.applicable
    per = {row["source"]: row["score"] for row in res.detail["per_product"]}
    assert per["Pomuyoo"] == 0.0  # dropshipper scores rock-bottom
    assert per["Uniqlo"] == 1.0  # vouched graph brand scores top
    assert res.score == 0.5  # mean of the two
    assert "Pomuyoo" in res.detail["flagged_dropship"]


def test_legitimacy_junk_marketplace_scores_low():
    res = grader.grade_legitimacy([Product.from_raw(JUNK)])  # aliexpress.com
    assert res.detail["per_product"][0]["score"] == 0.1


def test_legitimacy_appears_in_run_spec_output():
    spec = ProductSpec(spec_id="legit", query="x")
    res = asyncio.run(
        runner.run_spec(spec, "raw_serpapi", search_fn=_fake_search([DM_BLACK]), with_taste=False, check_links=False)
    )
    assert "legitimacy" in res["axes"]
    assert res["axes"]["legitimacy"]["applicable"]


# --- grader: links (offline) ----------------------------------------------------


def test_links_offline_presence_and_affiliate():
    products = [Product.from_raw(r) for r in (DM_BLACK, AFFILIATE)]
    res = grader.grade_links(products, check_links=False)
    assert res.detail["present_count"] == 2
    assert res.detail["affiliate_count"] == 1
    assert res.score == 1.0


# --- grader: aggregate ----------------------------------------------------------


def test_aggregate_weight_coverage_open():
    spec = ProductSpec(
        spec_id="t",
        query="black dm 1460",
        constraints={"color": "black", "budget_max": 200, "currency": "USD"},
        expected=Expected(must_include=["1460"]),
    )
    products = [Product.from_raw(DM_BLACK)]
    axes = [
        grader.grade_retrieval(products, spec),
        grader.grade_constraints(products, spec),
        grader.grade_junk(products),
        grader.grade_links(products),
    ]
    agg = grader.aggregate(axes, "open")
    assert agg["intent"] == "open"
    assert 0.0 <= agg["overall"] <= 1.0
    # taste not present -> weight coverage is retrieval+constraint+junk = 0.90.
    assert abs(agg["weight_coverage"] - 0.90) < 1e-9


# --- runner: end to end (offline, no taste) -------------------------------------


def test_run_spec_end_to_end_offline():
    spec = ProductSpec(
        spec_id="e2e",
        query="black dr martens 1460",
        constraints={"color": "black", "budget_max": 200, "currency": "USD"},
        expected=Expected(brand="dr_martens", must_include=["1460", "black"], must_exclude=["cherry"]),
    )
    res = asyncio.run(
        runner.run_spec(
            spec,
            "raw_serpapi",
            search_fn=_fake_search([DM_BLACK, JUNK, DM_CHERRY]),
            with_taste=False,
            check_links=False,
        )
    )
    assert res["spec_id"] == "e2e"
    assert res["n_results"] == 3
    assert res["axes"]["retrieval_correctness"]["detail"]["hit"]
    # with_taste=False -> the taste axis is not appended at all.
    assert "taste_alignment" not in res["axes"]
    # inspect_result round-trips the stored run.
    fetched = runner.inspect_result(res["result_id"])
    assert fetched["result_id"] == res["result_id"]


def test_run_spec_set_and_compare_offline():
    specs = get_spec_set("starter_v1")[:3]
    search = _fake_search([DM_BLACK, JUNK, DM_CHERRY])
    out = asyncio.run(
        runner.run_spec_set(
            "starter_v1", "raw_serpapi", search_fn=search, with_taste=False, check_links=False, specs=specs
        )
    )
    assert out["n_specs"] == 3
    assert out["total_search_calls"] == 3
    assert "junk_rate" in out["by_axis_mean"]

    cmp = asyncio.run(
        runner.compare_engines(
            "starter_v1", "raw_serpapi", "raw_serpapi", search_fn=search, with_taste=False, check_links=False
        )
    )
    # Same config both sides -> all deltas zero.
    assert cmp["mean_overall_delta"] == 0.0


def test_starter_set_loads():
    assert "starter_v1" in list_spec_sets()
    specs = get_spec_set("starter_v1")
    assert len(specs) >= 12
    assert all(s.intent in ("open", "vouched") for s in specs)


def test_depth_categories_have_three_specs_each():
    specs = get_spec_set("starter_v1")
    counts = count_by_category(specs)
    for cat in DEPTH_CATEGORIES:
        assert counts.get(cat, 0) >= 3, f"category {cat!r} has {counts.get(cat, 0)} specs, need >=3"
    # Depth cells should vary persona + budget + color, not re-measure one query.
    for cat in DEPTH_CATEGORIES:
        rows = [s for s in specs if s.category == cat]
        personas = {s.user_context.get("taste_identity", "") for s in rows}
        budgets = {s.constraints.get("budget_max") for s in rows}
        assert len(personas) >= 2, f"category {cat!r} reuses the same persona"
        assert len(budgets) >= 2, f"category {cat!r} reuses the same budget"
