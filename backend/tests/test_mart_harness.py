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
    def _fn(query, brands, max_results, start, max_price=None):
        return results[:max_results]

    return _fn


def _capturing_search(results):
    """Like _fake_search but records each (query, brands) call for assertions."""
    calls: list[dict] = []

    def _fn(query, brands, max_results, start, max_price=None):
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
    # CD #240: resale split into two tiers by domain.
    assert classify_domain("ebay.co.uk") == "junk_resale"
    assert classify_domain("poshmark.com") == "junk_resale"
    assert classify_domain("https://www.grailed.com/listings/x") == "curated_resale"
    assert classify_domain("therealreal.com") == "curated_resale"
    # amazon/etsy/walmart stay 'marketplace' (mixed, often brand-direct — not dropped).
    assert classify_domain("amazon.com") == "marketplace"
    assert classify_domain("etsy.com") == "marketplace"
    assert classify_domain("drmartens.com") == "unclassified"
    assert classify_domain("") == "unclassified"


def test_classify_source_matches_display_names():
    # The #237 bug: SerpAPI gives a merchant DISPLAY NAME + a Google-redirect URL, so a
    # domain-only check misses everything. classify_source matches the name too (CD #240).
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_source("eBay - discount-gifts", redirect) == "junk_resale"
    assert classify_source("Poshmark", redirect) == "junk_resale"
    assert classify_source("Grailed", redirect) == "curated_resale"
    assert classify_source("The RealReal", redirect) == "curated_resale"
    assert classify_source("Amazon.com - Seller", redirect) == "marketplace"
    # R4 Pass A (7b): Nordstrom moved ok -> mass on Marcus's ruling (full-line department store,
    # for consistency with Bloomingdale's). Huckberry takes over as the clean-retailer control.
    assert classify_source("Nordstrom", redirect) == "mass"
    assert classify_source("Huckberry", redirect) == "unclassified"
    # a real host in source still classifies via the domain path.
    assert classify_source("poshmark.com", "") == "junk_resale"


def test_pass_a_source_classification():
    # CD Pass A additions. snkrdunk (authenticated JP sneaker/streetwear resale) joins StockX/GOAT.
    from services.mart.harness.domains import classify_source, is_known_dropship

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_source("snkrdunk", redirect) == "curated_resale"
    assert classify_source("SNKRDUNK", redirect, "", "Bape 1st Camo Cap") == "curated_resale"
    assert classify_domain("snkrdunk.com") == "curated_resale"
    # Winniemodo (grey-market) is a hard-blocklist scam now — dropped, not merely demoted.
    assert is_known_dropship("Winniemodo")
    # Shared low-credibility tier (promoted from recommend.py): SHEIN + the shop-path set.
    assert classify_source("Shein", redirect) == "low_credibility"
    assert classify_source("MensUSA - Formal Wear", redirect) == "low_credibility"
    assert classify_source("Fashion Nova", redirect) == "low_credibility"
    # whole-word / phrase matching: "wish" must NOT match "Wishlist Boutique".
    assert classify_source("Wishlist Boutique", redirect) == "unclassified"


def test_r2_pass_a_resale_platforms_drop():
    # R2 Pass A: three platforms shipped into R1 validation feeds as "ok". All -> junk_resale
    # (hard-dropped), not curated_resale (demoted-but-kept), so they actually leave the feed.
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_source("Whatnot", redirect) == "junk_resale"
    assert classify_source("loopi", redirect) == "junk_resale"
    assert classify_source("Reversible", redirect) == "junk_resale"
    # Domain belt (fires only when SerpAPI exposes a real host); parent-suffix walk included.
    assert classify_domain("whatnot.com") == "junk_resale"
    assert classify_domain("reversible.com") == "junk_resale"
    assert classify_domain("loopi.com") == "junk_resale"
    assert classify_domain("shop.loopi.com") == "junk_resale"
    # ...but a segment-lookalike must NOT match (suffix walk, never substring).
    assert classify_domain("myloopi.com") == "unclassified"


def test_r2_pass_a_reversible_never_matches_a_product_title():
    """THE guard for the whole _SOURCE_ONLY_JUNK_RESALE design.

    "reversible" is a common garment descriptor. In JUNK_RESALE_NAMES it would whole-word match
    these real R1 products (name matching runs over source, brand AND title) and hard-drop them
    from the feed. It must only ever match on the SOURCE field.
    """
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_source("Huckberry", redirect, "Flint and Tinder", "Reversible Bomber Jacket") == "unclassified"
    assert classify_source("Todd Snyder", redirect, "Todd Snyder", "Reversible Leather Belt") == "unclassified"
    assert classify_source("Uniqlo", redirect, "Uniqlo", "Reversible Down Vest") == "unclassified"


def test_r2_pass_a_source_only_match_is_case_and_suffix_tolerant():
    # Unlike the GOAT override, the junk source-only set normalizes: SerpAPI's casing and its
    # " - <seller>" suffix must not let a Reversible listing through.
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    for src in ("reversible", "Reversible", "REVERSIBLE", " Reversible ", "Reversible - discount-gifts"):
        assert classify_source(src, redirect) == "junk_resale", src
    # Never a substring: a merchant that merely contains the token stays ok.
    assert classify_source("Reversible Threads Co", redirect) == "unclassified"


def test_r2_pass_a_scan_tiers_from_cd():
    """The three extra platforms the R1 scan surfaced, tiered by CD (board id=5).

    Each NAME entry is chosen from the field shape the R1 reports actually render, because the
    domain belt rarely fires in production (Google redirect). marrkt renders brand="Marrkt";
    arvadasurplus renders brand="Arvada Army Navy Surplus" — so the token is "arvada", NOT the
    phrase "arvada surplus", which is not contiguous and would miss.
    """
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_source("Marrkt", redirect) == "curated_resale"  # curated pre-owned: demoted, kept
    assert classify_source("Google Shopping", redirect, "Marrkt", "Stone Island Overshirt") == "curated_resale"
    assert classify_domain("marrkt.com") == "curated_resale"

    assert classify_source("Arvada Army Navy Surplus", redirect) == "junk_resale"
    assert classify_source("Messina Hembry Stock", redirect, "Puma", "Puma Track Jacket") == "junk_resale"
    assert classify_domain("messinahembry.com") == "junk_resale"
    assert classify_domain("arvadasurplus.com") == "junk_resale"


def test_r2_pass_a_scan_tiers_do_not_misfire():
    # "messina" alone is an Italian city and a plausible brand -> it is a PHRASE entry, not a token.
    # "army surplus" is not an entry at all; only the town name "arvada" is.
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    # Huckberry, not Nordstrom: Nordstrom is `mass` since R4 Pass A (7b), and this test is about
    # the "messina" token NOT firing, so the control has to stay a clean-tier retailer.
    assert classify_source("Huckberry", redirect, "Messina Denim Co", "Messina Slim Jean") == "unclassified"
    assert classify_source("Todd Snyder", redirect, "Todd Snyder", "Army Surplus Field Jacket") == "unclassified"
    assert classify_source("REI", redirect, "Marmot", "Marmot Precip Jacket") == "unclassified"


def test_r2_pass_a_source_only_tolerates_missing_source():
    # The new source-only check runs FIRST in classify_source, so it must survive the
    # None/blank sources the shop + look paths pass when SerpAPI omits the merchant.
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_source(None, redirect) == "unclassified"
    assert classify_source("", "") == "unclassified"
    assert classify_source("   ", redirect) == "unclassified"
    # ...and a None source must not mask a resale product_url.
    assert classify_source(None, "https://poshmark.com/x") == "junk_resale"


def test_r2_pass_a_aggregators_demote_without_a_brand_collision():
    # lyst + simon are aggregators -> marketplace (demoted, never dropped).
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_domain("lyst.com") == "marketplace"
    assert classify_source("Lyst", redirect) == "marketplace"
    assert classify_domain("shop.simon.com") == "marketplace"
    # "simon" is domain-ONLY: a name-set entry would whole-word match the brand Simon Miller.
    assert classify_source("Huckberry", redirect, "Simon Miller", "Simon Miller Trousers") == "unclassified"


def test_r2_pass_a_leaves_goat_alone():
    # The curated source-only override is untouched, and junk-first ordering can't shadow it.
    from services.mart.harness.domains import classify_source

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    assert classify_source("GOAT", redirect) == "curated_resale"
    assert classify_source("Huckberry", redirect, "", "Goat Suede Chelsea Boot") == "unclassified"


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


def test_gate_mode_for_assignment_and_default():
    """floor lost to steer + is currently unassigned: broad categories steer, only the
    genuinely-thin cells are none, default steer. The floor MECHANISM is still tested
    below via an explicit override."""
    from services.fashion.brand_graph_schema import gate_mode_for

    assert gate_mode_for("sneakers") == "steer"
    assert gate_mode_for("knitwear") == "steer"
    assert gate_mode_for("polos") == "none"
    assert gate_mode_for("totally_unknown") == "steer"  # default steer
    assert gate_mode_for(None) == "steer"


def test_brand_gate_steer_selects_brands_for_covered_category():
    """A STEER category with coverage (sneakers) -> brand-biased single call, no requery."""
    spec = ProductSpec(
        spec_id="v_sneak",
        query="a clean everyday sneaker",
        intent="vouched",
        category="streetwear_sneakers",
        constraints={"budget_max": 150, "currency": "USD"},
        user_context={"taste_identity": "streetwear, minimalist"},
    )
    fn = _capturing_search([DM_BLACK])
    counters: dict = {}
    run_spec_through_engine(spec, "brand_gate", fn, counters=counters)
    gate = counters["brand_gate"]
    assert counters["search_calls"] == 1  # <=1 call on the bias path
    assert gate["gate_mode"] == "steer"
    assert gate["bypassed"] is False
    assert gate["requery"] is False
    assert gate["selected"], "expected graph sneaker brands to be selected"
    # R5 Pass F (symptom 3): the gate still selects SLUGS and the search is now sent the brands'
    # NAMES, because `"carhartt_wip"` is a token no merchant uses and it was reaching a
    # user-clickable URL. The property this line pins — the bias reached the call — is unchanged;
    # membership and order are preserved and only the spelling differs.
    from services.mart.harness.engine import _search_brand_names

    assert fn.calls[0]["brands"] == _search_brand_names(gate["selected"])  # the bias reached the call


def test_gate_empty_requeries_open_web():
    """brand_gate_filtered: a steered (vouched, covered) query whose brand-biased call
    comes back EMPTY must requery the open web rather than starve the slot. Fires only on
    an empty gated result, so a non-empty result is untouched."""
    open_items = [
        _raw("o1", "White Leather Sneakers", "Nike", "$90.00", "nike.com", "https://nike.com/x"),
        _raw("o2", "Minimal White Sneaker", "Adidas", "$110.00", "adidas.com", "https://adidas.com/y"),
        _raw("o3", "Clean Court Sneaker", "Reebok", "$80.00", "reebok.com", "https://reebok.com/z"),
    ]

    def _branching_search(query, brands, max_results, start, max_price=None):
        # brand-biased call (gate steered) returns empty; the open requery (brands=None) hits
        return [] if brands else open_items[:max_results]

    spec = ProductSpec(
        spec_id="v_empty_sneak",
        query="a clean everyday sneaker",
        intent="vouched",
        category="streetwear_sneakers",
        constraints={"budget_max": 150, "currency": "USD"},
        user_context={"taste_identity": "streetwear, minimalist"},
    )
    counters: dict = {}
    out = run_spec_through_engine(spec, "brand_gate_filtered", _branching_search, counters=counters)
    assert counters["brand_gate"]["selected"], "test needs the gate to actually steer"
    assert counters["search_calls"] == 2  # gated (empty) + open-web requery
    assert counters["gate_open_fallback"]["requeried"] is True
    assert len(out) == 3 and all("sneaker" in p.title.lower() for p in out)  # open items recovered


def test_gate_nonempty_does_not_requery():
    """The fallback must NOT fire when the gate returns items — it can only ADD on empty,
    so any non-empty (incl. the locked frozen) result stays a single call, untouched."""
    spec = ProductSpec(
        spec_id="v_sneak_ok",
        query="a clean everyday sneaker",
        intent="vouched",
        category="streetwear_sneakers",
        constraints={"budget_max": 150, "currency": "USD"},
        user_context={"taste_identity": "streetwear, minimalist"},
    )
    ok = [_raw("s1", "White Leather Sneaker", "Nike", "$90.00", "nike.com", "https://nike.com/s")]
    counters: dict = {}
    run_spec_through_engine(spec, "brand_gate_filtered", _fake_search(ok), counters=counters)
    assert counters["search_calls"] == 1
    assert "gate_open_fallback" not in counters


def _thin_spec():
    return ProductSpec(
        spec_id="v_thin_sneak",
        query="a clean everyday sneaker",
        intent="vouched",
        category="streetwear_sneakers",
        constraints={"budget_max": 150, "currency": "USD"},
        user_context={"taste_identity": "streetwear, minimalist"},
    )


def _thin_branching_search():
    """Gated (brand-biased) call returns 2 in-budget items; the open requery returns 3."""
    branded = [
        _raw("b1", "White Leather Sneaker", "Nike", "$90.00", "nike.com", "https://nike.com/b1"),
        _raw("b2", "Minimal Court Sneaker", "Adidas", "$110.00", "adidas.com", "https://adidas.com/b2"),
    ]
    open_items = [
        _raw("o1", "Clean White Sneaker", "Reebok", "$80.00", "reebok.com", "https://reebok.com/o1"),
        _raw("o2", "Everyday Leather Sneaker", "Vans", "$75.00", "vans.com", "https://vans.com/o2"),
        _raw("o3", "Court Sneaker Low", "Puma", "$95.00", "puma.com", "https://puma.com/o3"),
    ]

    def _fn(query, brands, max_results, start, max_price=None):
        return (branded if brands else open_items)[:max_results]

    return _fn


def test_gate_thin_requeries_when_requery_below_3():
    """board commerce P2/P6: with requery_below=3 (the voice path), a 1-2 item branded
    result backfills off the open web rather than narrating 2 picks. Reason=thin_result
    distinguishes it from the empty-only fallback."""
    counters: dict = {}
    out = run_spec_through_engine(
        _thin_spec(), "brand_gate_filtered", _thin_branching_search(), counters=counters, requery_below=3
    )
    assert counters["search_calls"] == 2  # gated (2 items, thin) + open-web requery
    assert counters["gate_open_fallback"]["reason"] == "thin_result"
    assert counters["gate_open_fallback"]["vouched_count"] == 2
    # The open backfill EXTENDS the thin branded result (commerce probe 2026-09-15): the two vouched
    # rows lead and the three open-web rows follow. It used to replace them.
    titles = [p.title for p in out]
    assert len(out) == 5
    assert titles[:2] == ["White Leather Sneaker", "Minimal Court Sneaker"]


def test_gate_thin_does_not_requery_at_default_threshold():
    """Frozen-fixture safety: the engine default (requery_below=1) must NOT requery a
    2-item result — only an empty one. Feed/eval/fixtures pass no requery_below, so a
    thin-but-nonempty gated result stays a single call, byte-identical to before."""
    counters: dict = {}
    out = run_spec_through_engine(_thin_spec(), "brand_gate_filtered", _thin_branching_search(), counters=counters)
    assert counters["search_calls"] == 1
    assert "gate_open_fallback" not in counters
    assert len(out) == 2  # the 2 branded items kept, no open backfill


def test_brand_gate_floor_no_bias_but_applies_budget_floor(monkeypatch):
    """floor mode: no allowlist bias (open-web breadth kept), but the budget/color
    floor still runs -- even on the plain brand_gate config. floor is unassigned by
    default now, so force suiting->floor to exercise the mechanism."""
    from services.fashion import brand_graph_schema as schema

    monkeypatch.setitem(schema.CATEGORY_GATE_MODE, "suits", "floor")
    spec = ProductSpec(
        spec_id="v_suit",
        query="first proper charcoal business suit",
        intent="vouched",
        category="suiting",
        constraints={"budget_max": 150, "currency": "USD"},
        user_context={"taste_identity": "old-money, classic"},
    )
    items = [
        _raw("a", "Charcoal suit A", "BrA", "$100.00", "a.com", "https://a.com"),
        _raw("b", "Charcoal suit B", "BrB", "$120.00", "b.com", "https://b.com"),
        _raw("c", "Charcoal suit C", "BrC", "$140.00", "c.com", "https://c.com"),
        DM_BLACK,  # $170 — over budget
        OVER_BUDGET,  # $320 — over budget
    ]
    fn = _capturing_search(items)
    counters: dict = {}
    out = run_spec_through_engine(spec, "brand_gate", fn, counters=counters)
    gate = counters["brand_gate"]
    assert gate["gate_mode"] == "floor"
    assert gate["bypassed"] is False
    assert fn.calls[0]["brands"] is None  # no allowlist bias — open-web breadth kept
    assert counters["constraint_filter"]["dropped"] == 2  # floor ran w/o _filtered config
    assert all(p.price_amount <= 150 for p in out)


def test_brand_gate_none_mode_bypasses_identical_to_raw(monkeypatch):
    """A NONE category behaves like open intent: no bias, no floor, identical to raw."""
    from services.fashion import brand_graph_schema as schema

    monkeypatch.setitem(schema.CATEGORY_GATE_MODE, "denim", "none")
    spec = ProductSpec(
        spec_id="v_denim",
        query="raw denim jeans",
        intent="vouched",
        category="denim",
        constraints={"budget_max": 130, "currency": "USD"},
        user_context={"taste_identity": "heritage"},
    )
    fn = _capturing_search([DM_BLACK, OVER_BUDGET])
    counters: dict = {}
    out = run_spec_through_engine(spec, "brand_gate", fn, counters=counters)
    gate = counters["brand_gate"]
    assert gate["gate_mode"] == "none"
    assert gate["bypassed"] is True
    assert fn.calls[0]["brands"] is None
    assert "constraint_filter" not in counters  # none => no floor, untouched feed
    assert len(out) == 2


def test_brand_gate_steer_uncovered_requeries_no_offcategory_brands(monkeypatch):
    """A STEER category with no graph coverage -> open-web requery, never off-category
    brands. Forced via an empty graph + a steer override so the path stays tested."""
    import types

    from services.fashion import brand_graph_schema as schema

    monkeypatch.setitem(schema.CATEGORY_GATE_MODE, "suits", "steer")
    spec = ProductSpec(
        spec_id="v_suit2",
        query="first proper charcoal business suit",
        intent="vouched",
        category="suiting",
        constraints={"budget_max": 700, "currency": "USD"},
        user_context={"taste_identity": "old-money, classic"},
    )
    empty_graph = types.SimpleNamespace(brands={})
    query, brands, debug = bg.plan_brand_gate_query(spec, graph=empty_graph)
    assert debug["gate_mode"] == "steer"
    assert debug["requery"] is True
    assert brands is None  # NO off-category graph brands injected
    assert "suit" in query.lower()  # query tightened on the garment


def test_budget_ceiling_independent_of_taste():
    """taste != budget (structural): changing the user's taste must NOT move the
    resolved budget ceiling. Locks the separation in the gate's budget resolver."""
    base = dict(spec_id="b", query="a knit", category="old_money_knit", constraints={})
    prep = ProductSpec(**base, user_context={"taste_identity": "old-money, prep"})
    street = ProductSpec(**base, user_context={"taste_identity": "streetwear, creative"})
    assert bg.resolve_budget_ceiling(prep) == bg.resolve_budget_ceiling(street)


def test_select_brands_budget_filters_by_price_not_taste():
    """taste != budget (structural): the budget filter gates on PRICE only. A
    perfect-taste brand over the ceiling is dropped; an in-budget brand survives even
    with weak taste fit — so aspirational taste can never price the user out."""
    import types

    graph = types.SimpleNamespace(
        brands={
            "lux_perfect": {
                "brand": "lux_perfect",
                "best_categories": ["knitwear"],
                "taste_directions": ["prep", "classic"],  # perfect fit for the user
                "price_min": 800,
                "price_max": 2000,
            },
            "cheap_meh": {
                "brand": "cheap_meh",
                "best_categories": ["knitwear"],
                # BOARD 102: was `["streetwear"]` — labelled "poor fit" and actually ZERO fit, a
                # discrepancy the fit floor made load-bearing. `classic` overlaps the user's
                # {classic, prep} lane weakly, which is what "weak taste" was always meant to be.
                "taste_directions": ["classic", "streetwear"],  # weak fit: one lane tag of two
                "price_min": 40,
                "price_max": 120,
            },
        }
    )
    spec = ProductSpec(
        spec_id="b",
        query="a knit",
        intent="vouched",
        category="old_money_knit",
        constraints={"budget_max": 200, "currency": "USD"},
        user_context={"taste_identity": "old-money, prep"},
    )
    selected, _dbg = bg.select_brands(spec, graph)
    assert "lux_perfect" not in selected  # perfect taste but over $200 -> dropped on PRICE
    assert "cheap_meh" in selected  # weak taste but in budget -> survives

    # BOARD 102, pinned here so this test cannot be read as blessing a zero-fit seat: a brand with
    # NO lane overlap at all does not survive on being in budget. Budget filters by price; the fit
    # floor filters by taste; neither stands in for the other.
    graph.brands["cheap_meh"]["taste_directions"] = ["streetwear"]
    floored, fdbg = bg.select_brands(spec, graph)
    assert floored == [] and "fit floor" in fdbg.get("reason", "")


def test_select_brands_belt_picks_on_taste_over_sock_brands_real_graph():
    """R2-P3 regression on the REAL graph: before the category edit, a belt ask matched
    only brands that happened to list `socks`, so an old-money user got Nike/Target
    Goodfellow. The edit gave on-taste brands (Ralph Lauren, J.Crew) real accessory
    coverage. Pin the contract so future data drift that strips those tokens fails here,
    not silently in production."""
    from services.fashion.brand_graph import get_brand_graph

    spec = ProductSpec(
        spec_id="belt",
        query="leather belt",
        intent="vouched",
        category="accessories",
        user_context={"taste_identity": "old money classic prep ivy tailored"},
    )
    selected, _dbg = bg.select_brands(spec, get_brand_graph())
    assert "ralph_lauren" in selected  # on-taste accessory seller now reachable
    assert "jcrew" in selected
    # the off-taste value brands that only qualified via `socks` must no longer lead
    assert "nike" not in selected
    assert "target_goodfellow" not in selected


def _owned_graph():
    import types

    return types.SimpleNamespace(
        brands={
            "apc": {"brand": "apc", "best_categories": ["knitwear", "denim"], "price_min": 100, "price_max": 400},
            "sunspel": {"brand": "sunspel", "best_categories": ["knitwear", "tees"], "price_min": 50, "price_max": 500},
            "uniqlo": {"brand": "uniqlo", "best_categories": ["knitwear", "basics"], "price_min": 10, "price_max": 60},
        }
    )


def test_infer_spend_from_owned_uses_category_median():
    """Spend inferred from owned brands = median price_max of the owned brands that
    cover the category (median resists a single splurge)."""
    spec = ProductSpec(
        spec_id="o",
        query="a knit",
        category="old_money_knit",
        constraints={},
        user_context={"owned_brands": ["Sunspel", "Uniqlo", "apc"]},
    )
    # knitwear price_max = [400, 500, 60] -> sorted [60, 400, 500] -> median 400
    assert bg.infer_spend_from_owned(spec, _owned_graph(), "knitwear") == 400.0
    # No owned brands -> no signal.
    bare = ProductSpec(spec_id="o2", query="a knit", category="old_money_knit", constraints={}, user_context={})
    assert bg.infer_spend_from_owned(bare, _owned_graph(), "knitwear") is None


def test_budget_ceiling_inference_order():
    """Ceiling order: explicit budget > learned_spend > inferred-from-owned > band."""
    owned_ctx = {"owned_brands": ["Sunspel", "Uniqlo", "apc"]}
    g = _owned_graph()
    # Inferred (400) beats the cold-start band (old_money_knit band = 200).
    infer = ProductSpec(spec_id="c", query="q", category="old_money_knit", constraints={}, user_context=owned_ctx)
    assert bg.resolve_budget_ceiling(infer, graph=g) == 400.0
    # Explicit budget wins over inference.
    explicit = ProductSpec(
        spec_id="c", query="q", category="old_money_knit", constraints={"budget_max": 150}, user_context=owned_ctx
    )
    assert bg.resolve_budget_ceiling(explicit, graph=g) == 150.0
    # No owned signal -> authored cold-start band.
    cold = ProductSpec(spec_id="c", query="q", category="old_money_knit", constraints={}, user_context={})
    assert bg.resolve_budget_ceiling(cold, graph=g) == 200.0


def test_owned_brands_move_budget_never_taste():
    """taste != budget at the INFERENCE boundary (CD): owning premium brands moves the
    budget ceiling but must NEVER nudge taste. Own A.P.C./Sunspel with streetwear
    taste -> higher budget, unchanged taste tags."""
    g = _owned_graph()
    no_owned = ProductSpec(
        spec_id="x", query="q", category="old_money_knit", constraints={}, user_context={"taste_identity": "streetwear"}
    )
    owns_premium = ProductSpec(
        spec_id="x",
        query="q",
        category="old_money_knit",
        constraints={},
        user_context={"taste_identity": "streetwear", "owned_brands": ["apc", "sunspel"]},
    )
    # Owned brands never leak into taste — the parsed taste tags are identical.
    assert bg._parse_taste(no_owned.user_context["taste_identity"]) == bg._parse_taste(
        owns_premium.user_context["taste_identity"]
    )
    # But the budget ceiling DID move (premium owned -> above the cold-start band).
    assert bg.resolve_budget_ceiling(owns_premium, graph=g) > bg.resolve_budget_ceiling(no_owned, graph=g)


# --- legitimacy filter (W1.1c — the floor's scam/junk guard) --------------------

_SCAM = _raw("scam", "Charcoal Suit Cheap", "Cicinia", "$90.00", "cicinia.com", "https://cicinia.com/suit")


def test_legitimacy_filter_drops_scam_and_junk_keeps_real():
    spec = ProductSpec(spec_id="lf", query="x", constraints={})
    items = [
        _raw("a", "Real A", "BrA", "$100.00", "a.com", "https://a.com"),
        _raw("b", "Real B", "BrB", "$110.00", "b.com", "https://b.com"),
        _raw("c", "Real C", "BrC", "$120.00", "c.com", "https://c.com"),
        JUNK,  # aliexpress — junk marketplace
        _SCAM,  # Cicinia — authored known scam
    ]
    counters: dict = {}
    out = run_spec_through_engine(
        spec, {"name": "lf", "legitimacy_filter": True}, _fake_search(items), counters=counters
    )
    assert not any("cicinia" in p.source.lower() for p in out)  # scam gone
    assert not any("aliexpress" in (p.domain + p.source).lower() for p in out)  # junk gone
    assert len(out) == 3 and counters["legitimacy_filter"]["dropped"] == 2


def test_legitimacy_filter_never_surfaces_scam_even_when_thin():
    """Known scams are never surfaced; junk may backfill a thin feed, scams cannot."""
    spec = ProductSpec(spec_id="lf2", query="x", constraints={})
    items = [_raw("a", "Real A", "BrA", "$50.00", "a.com", "https://a.com"), JUNK, _SCAM]
    out = run_spec_through_engine(spec, {"name": "lf", "legitimacy_filter": True}, _fake_search(items))
    assert not any("cicinia" in p.source.lower() for p in out)  # scam NEVER backfilled
    assert any("aliexpress" in p.domain.lower() for p in out)  # junk backfilled to avoid empty


def test_floor_applies_legitimacy_filter_on_plain_brand_gate(monkeypatch):
    """gate_mode=floor runs the legitimacy floor even on the plain brand_gate config.
    floor is unassigned by default; force suiting->floor to exercise the mechanism."""
    from services.fashion import brand_graph_schema as schema

    monkeypatch.setitem(schema.CATEGORY_GATE_MODE, "suits", "floor")
    spec = ProductSpec(
        spec_id="vs",
        query="charcoal business suit",
        intent="vouched",
        category="suiting",  # forced to floor above
        constraints={},
        user_context={"taste_identity": "classic"},
    )
    items = [
        _raw("a", "Suit A", "BrA", "$200.00", "a.com", "https://a.com"),
        _raw("b", "Suit B", "BrB", "$210.00", "b.com", "https://b.com"),
        _raw("c", "Suit C", "BrC", "$220.00", "c.com", "https://c.com"),
        JUNK,
        _SCAM,
    ]
    counters: dict = {}
    out = run_spec_through_engine(spec, "brand_gate", _fake_search(items), counters=counters)
    assert counters["brand_gate"]["gate_mode"] == "floor"
    assert "legitimacy_filter" in counters  # floor triggered it without the _filtered config
    assert not any("cicinia" in p.source.lower() for p in out)
    assert not any("aliexpress" in p.domain.lower() for p in out)


def test_brand_gate_filtered_registered():
    # SHIP config (board #103): gate + constraint filter + knowledge_rules folded in.
    assert "brand_gate_filtered" in ENGINE_CONFIGS
    cfg = resolve_config("brand_gate_filtered")
    assert cfg.brand_gate is True and cfg.constraint_filter is True
    assert cfg.knowledge_rules is True


def test_brand_gate_filtered_norules_is_rollback_baseline():
    # Rollback / frozen-baseline config: same as ship but with the fit rules OFF.
    assert "brand_gate_filtered_norules" in ENGINE_CONFIGS
    cfg = resolve_config("brand_gate_filtered_norules")
    assert cfg.brand_gate is True and cfg.constraint_filter is True
    assert cfg.knowledge_rules is False
    # the retired separate rules config is gone (folded into ship)
    assert "brand_gate_filtered_rules" not in ENGINE_CONFIGS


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
    # Nothing is in budget -> the floor still backfills rather than returning an empty feed, but
    # R4 Pass B caps the backfill at _BACKFILL_CEILING_MULTIPLE (2.0) x the ceiling.
    #
    # This test previously asserted 3 kept with a $170 max, from when the backfill was UNCAPPED.
    # That is the behaviour the hybrid validation caught serving a $1,195 Drake's blazer against a
    # $300 cold-start ceiling: cheapest-of-the-violations is only a RELATIVE rule, so with nothing
    # in budget and nothing near it, the cheapest violation can still be four times the ceiling.
    # Against budget_max=50 the cap is $100, so only the $100 item is close enough to offer and
    # the need ships short instead — which is the point of the cap.
    assert len(out) == 1
    assert out[0].price_amount == 100.0
    assert max(p.price_amount for p in out) <= 50 * 2.0  # never beyond the capped stretch
    # Was 1 when the uncapped backfill readmitted three of the four. The cap readmits only the
    # one within stretch, so the stage now genuinely drops three.
    assert counters["constraint_filter"]["dropped"] == 3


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
    # CD Pass A: SHEIN moved OUT of value -> low_credibility (a stylist won't vouch it); romwe stays value.
    assert not is_value_brand("SHEIN")
    assert is_value_brand("", "romwe", "")
    assert not is_value_brand("Pomuyoo")  # a scam is not "value"
    assert not is_value_brand("Drake's")  # a real brand is not fast-fashion
    # domains: SHEIN now classifies low_credibility (not value); romwe stays value; aliexpress junk.
    assert classify_domain("shein.com") == "low_credibility"
    assert classify_domain("https://us.shein.com/x") == "low_credibility"
    assert classify_domain("romwe.com") == "value"
    assert classify_domain("aliexpress.com") == "junk"


def test_legitimacy_value_scores_between_scam_and_real():
    romwe = _raw("v1", "Linen Button Up Shirt White", "ROMWE", "$12", "ROMWE", "https://romwe.com/x")
    res = grader.grade_legitimacy([Product.from_raw(romwe)])
    row = res.detail["per_product"][0]
    assert row["score"] == 0.4  # value: above junk (0.1)/scam (0.0), below vouched
    assert "value" in row["reason"]


def test_legitimacy_low_credibility_scores_below_value():
    # CD Pass A: SHEIN is low_credibility, checked BEFORE the graph so its graph record can't vouch
    # it to 1.0. Real goods (not scam 0.0), but below value (0.4) — a stylist won't recommend it.
    shein = _raw("lc1", "Linen Button Up Shirt White", "SHEIN", "$12", "SHEIN", "https://shein.com/x")
    res = grader.grade_legitimacy([Product.from_raw(shein)])
    row = res.detail["per_product"][0]
    assert row["score"] == 0.3
    assert "low-credibility" in row["reason"]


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


def test_vouched_overall_weights_quality_not_membership():
    """De-circularized grader: the vouched overall weights legitimacy (source QUALITY),
    NOT allowlist_compliance (graph MEMBERSHIP). A zero allowlist score must not drag a
    high-quality result down — membership is reported but unweighted."""
    v = grader._WEIGHTS["vouched"]
    assert "allowlist_compliance" not in v  # membership demoted to diagnostic
    assert v.get("legitimacy") == 0.30 and abs(sum(v.values()) - 1.0) < 1e-9
    axes = [
        grader.AxisResult("taste_alignment", applicable=True, score=0.8, detail={}),
        grader.AxisResult("legitimacy", applicable=True, score=0.9, detail={}),
        grader.AxisResult("constraint_satisfaction", applicable=True, score=1.0, detail={}),
        grader.AxisResult("junk_rate", applicable=True, score=1.0, detail={}),
        grader.AxisResult("allowlist_compliance", applicable=True, score=0.0, detail={}),  # off-graph
    ]
    agg = grader.aggregate(axes, "vouched")
    # 0.4*0.8 + 0.3*0.9 + 0.2*1.0 + 0.1*1.0 = 0.89 — allowlist=0 is ignored.
    assert abs(agg["overall"] - 0.89) < 1e-9
    assert "allowlist_compliance" not in agg["weighted_axes"]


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


def test_core_v1_registered_and_gate_mappable():
    """core_v1 is the persona-varied set; every category must map to the gate so the
    gate actually engages (else it can't steer and the comparison is meaningless)."""
    from services.mart.harness.specs import count_by_category, get_spec_set

    specs = get_spec_set("core_v1")
    assert len(specs) == 36
    assert all(s.intent == "vouched" for s in specs)
    unmapped = sorted({s.category for s in specs if s.category not in bg._CATEGORY_TO_GRAPH})
    assert not unmapped, f"core_v1 categories not gate-mappable: {unmapped}"
    # core men-launch categories each present with >=4 specs (per-category floor needs depth)
    counts = count_by_category(specs)
    for core in ("sneakers", "boots", "denim", "knitwear", "outerwear", "tees", "shirts"):
        assert counts.get(core, 0) >= 4, f"{core} undersampled: {counts.get(core, 0)}"


# --- brand-match (W1.1d): enforce steered brands + floor-fallback ---------------


def test_brand_match_keeps_only_selected_brands():
    """The filter keeps results that resolve to a selected brand and drops the leak."""
    import types

    from services.mart.harness import engine as E

    graph = types.SimpleNamespace(
        brands={"good_brand": {"brand": "good_brand", "full_name": "GoodBrand", "aliases": []}}
    )
    good = Product.from_raw(_raw("a", "GoodBrand Wool Sweater", "GoodBrand", "$50", "goodbrand.com", "https://x"))
    leak = Product.from_raw(_raw("b", "OtherCo Sweater", "OtherCo", "$50", "otherco.com", "https://y"))
    matched, rate = E._brand_match([good, leak], ["good_brand"], graph)
    assert [p.product_id for p in matched] == ["a"] and rate == 0.5


def test_brand_match_floor_fallback_requeries_open_web():
    """When the steered brands don't come back (attribution < 0.6), the cell is thin:
    requery the open web (spec.query, no brands) instead of showing wrong-brand items."""
    spec = ProductSpec(
        spec_id="v",
        query="everyday sneakers",
        intent="vouched",
        category="streetwear_sneakers",
        constraints={},
        user_context={"taste_identity": "streetwear"},
    )
    leaked = _raw("x", "Random Brand Shoe", "RandomCo", "$50", "randomco.com", "https://x")
    openweb = _raw("ow", "Open Web Sneaker", "SomeShop", "$50", "someshop.com", "https://ow")

    def fake(query, brands, max_results, start, max_price=None):
        return [leaked] * 5 if brands else [openweb] * 5

    counters: dict = {}
    out = run_spec_through_engine(spec, "brand_gate_matched", fake, counters=counters)
    assert counters["brand_match"]["floor_fallback"] is True  # all leaked -> floored
    assert counters["search_calls"] == 2  # brand-biased call + open-web requery
    assert out and all(p.product_id == "ow" for p in out)  # served the open-web requery


def test_garment_gate_hard_floors_overall():
    """Wrong-garment/audience products are zeroed: aggregate multiplies the overall by
    the garment-correct rate (a hard floor, not a weighted axis)."""
    axes = [
        grader.AxisResult("taste_alignment", applicable=True, score=0.8, detail={"garment_correct_rate": 0.5}),
        grader.AxisResult("legitimacy", applicable=True, score=0.9, detail={}),
        grader.AxisResult("constraint_satisfaction", applicable=True, score=1.0, detail={}),
        grader.AxisResult("junk_rate", applicable=True, score=1.0, detail={}),
    ]
    agg = grader.aggregate(axes, "vouched")
    # base overall = .4*.8 + .3*.9 + .2*1 + .1*1 = .89 ; gated *0.5 = .445
    assert abs(agg["overall"] - 0.445) < 1e-9 and agg["garment_gate"] == 0.5
    # all wrong-garment -> overall is floored to 0
    axes2 = [
        grader.AxisResult("taste_alignment", applicable=True, score=0.8, detail={"garment_correct_rate": 0.0}),
        grader.AxisResult("legitimacy", applicable=True, score=0.9, detail={}),
    ]
    assert grader.aggregate(axes2, "vouched")["overall"] == 0.0


# --- gender: per-account query construction + wrong-gender guard ----------------


def test_gender_query_prepends_account_gender():
    from services.mart.harness import engine as E

    assert E._gender_query("everyday jeans", "men") == "mens everyday jeans"
    assert E._gender_query("everyday jeans", "women") == "womens everyday jeans"
    assert E._gender_query("mens slim jeans", "men") == "mens slim jeans"  # already gendered
    assert E._gender_query("men's chinos", "men") == "men's chinos"
    assert E._gender_query("everyday jeans", None) == "everyday jeans"  # no account gender


def test_gender_filter_drops_wrong_gender():
    from services.mart.harness import engine as E

    mens = [
        Product.from_raw(_raw(str(i), t, "B", "$50", "s.com", "https://x"))
        for i, t in enumerate(["Mens Wool Sweater", "Banana Republic Men's Crew", "Lands End Cardigan"])
    ]
    women = [
        Product.from_raw(_raw("w" + str(i), t, "B", "$50", "s.com", "https://x"))
        for i, t in enumerate(["Women's Fuzzy Sweater", "Ladies Cardigan", "Girls Knit Top"])
    ]
    kept = E._apply_gender_filter(mens + women, "men")
    assert all("women" not in p.title.lower() and "ladies" not in p.title.lower() for p in kept)
    assert len(kept) == 3  # the 3 men's kept, 3 women's dropped (>= min_results)
    # 'men' guard must NOT match the 'men' inside 'women'
    assert E._WRONG_GENDER["men"].search("Womens Sweater") and not E._WRONG_GENDER["women"].search("Womens Sweater")


# --- fluid: per-query cross-gender override --------------------------------------


def test_resolve_query_gender_defaults_to_account():
    from services.mart.harness.engine import resolve_query_gender as R

    # no cross-gender cue -> account gender (the default prior), both directions
    assert R("a warm sweater for fall", "women") == "women"
    assert R("good everyday jeans", "men") == "men"
    assert R("a sweater", None) is None  # no account gender -> unchanged


def test_resolve_query_gender_explicit_cue_overrides():
    from services.mart.harness.engine import resolve_query_gender as R

    # a woman explicitly asking for a men's piece (the fluid case) -> men's results
    assert R("an oversized men's crewneck", "women") == "men"
    assert R("mens chore jacket", "women") == "men"
    # a man explicitly asking for a women's piece -> women's results
    assert R("women's slim trousers", "men") == "women"
    # naming your own gender is a no-op (not a cross-gender flip)
    assert R("women's dress", "women") == "women"


def test_resolve_query_gender_boyfriend_does_not_flip():
    from services.mart.harness.engine import resolve_query_gender as R

    # 'boyfriend' is a women's CUT, not a men's request: 'boy'/'men' must not match
    assert R("boyfriend jeans", "women") == "women"
    assert R("a leather belt", "men") == "men"


def test_cross_gender_override_drives_search_and_audience():
    """The override must flow through BOTH the engine search and the grader audience,
    or the gate would zero the cross-gender item the engine correctly returned."""
    from services.mart.harness.engine import _apply_gender_filter, _gender_query, resolve_query_gender
    from services.mart.harness.grader import build_taste_prompt
    from services.mart.harness.specs import ProductSpec

    spec = ProductSpec(
        "x", "an oversized men's crewneck", user_context={"taste_identity": "minimal", "gender": "women"}
    )
    eff = resolve_query_gender(spec.query, spec.user_context["gender"])
    assert eff == "men"
    # search is not womens-prepended (the query already names men's)
    assert _gender_query(spec.query, eff) == spec.query
    # the wrong-gender guard now keeps men's, drops women's
    from services.mart.harness.engine import Product

    prods = [Product.from_raw({"title": t}) for t in ["Men's Wool Crewneck", "Women's Cardigan"]]
    kept = _apply_gender_filter(prods, eff, min_results=1)
    assert [p.title for p in kept] == ["Men's Wool Crewneck"]
    # the garment-gate audience tracks the searched gender (men's), not the account (women)
    assert "this is a MEN'S adult shopper" in build_taste_prompt([], spec)


def test_no_cue_keeps_men_grader_prompt_byte_identical():
    """The locked +0.06-0.10 result rests on the men's prompt; resolving with no cue
    must leave it byte-identical (frozen taste fixtures stay valid)."""
    from services.mart.harness.grader import build_taste_prompt
    from services.mart.harness.specs import ProductSpec

    explicit_men = build_taste_prompt(
        [], ProductSpec("m", "a warm sweater", user_context={"taste_identity": "x", "gender": "men"})
    )
    no_gender = build_taste_prompt([], ProductSpec("m", "a warm sweater", user_context={"taste_identity": "x"}))
    assert explicit_men == no_gender
    assert "this is a MEN'S adult shopper" in explicit_men


# --- CD #207 P0-A/P0-C: taste-aware sourcing (graph-first reorder + demote + drop) ---


class _FakeGraph:
    def __init__(self, brands):
        self.brands = brands


_SOURCING_GRAPH = _FakeGraph(
    {
        "filson": {"brand": "filson", "full_name": "Filson", "taste_directions": ["workwear", "outdoor"]},
        "noah": {"brand": "noah", "full_name": "Noah", "taste_directions": ["streetwear"]},
    }
)


def _prod(title, brand, source="shop.com"):
    return Product.from_raw(_raw(title, title, brand, "$120.00", source, f"https://{source}/{title}"))


def _spec_with_signals(**signals):
    return ProductSpec(
        spec_id="s", query="q", category="outerwear", user_context={"mart_signals": signals} if signals else {}
    )


def test_sourcing_puts_graph_brands_first():
    from services.mart.harness.engine import _apply_taste_sourcing

    products = [_prod("Wedding Weaves Jacket", "Wedding Weaves"), _prod("Filson Mackinaw", "Filson")]
    out = _apply_taste_sourcing(products, _spec_with_signals(), _SOURCING_GRAPH)
    assert out[0].brand == "Filson"  # graph brand leads; open-web backfills


def test_sourcing_demotes_away_taste_not_dropped():
    from services.mart.harness.engine import _apply_taste_sourcing

    # both in-graph; away=streetwear demotes Noah BELOW Filson but keeps it (a dial-down).
    products = [_prod("Noah Tee", "Noah"), _prod("Filson Mackinaw", "Filson")]
    out = _apply_taste_sourcing(products, _spec_with_signals(away=["streetwear"]), _SOURCING_GRAPH)
    assert [p.brand for p in out] == ["Filson", "Noah"]
    assert any(p.brand == "Noah" for p in out)  # demoted, NOT removed (CD #207 D2)


def test_sourcing_boosts_toward_taste():
    from services.mart.harness.engine import _apply_taste_sourcing

    products = [_prod("Noah Tee", "Noah"), _prod("Filson Mackinaw", "Filson")]
    out = _apply_taste_sourcing(products, _spec_with_signals(toward=["workwear"]), _SOURCING_GRAPH)
    assert out[0].brand == "Filson"  # toward=workwear boosts the workwear brand


def test_sourcing_hard_drops_explicit_rejection():
    from services.mart.harness.engine import _apply_taste_sourcing

    products = [_prod("Noah Tee", "Noah"), _prod("Filson Mackinaw", "Filson")]
    out = _apply_taste_sourcing(products, _spec_with_signals(drop=["Noah"]), _SOURCING_GRAPH)
    assert [p.brand for p in out] == ["Filson"]  # rejected brand removed entirely


def test_sourcing_title_keyword_fallback_for_non_graph_brand():
    from services.mart.harness.engine import _apply_taste_sourcing

    # neither brand in graph; away=streetwear demotes the one whose TITLE says streetwear.
    products = [_prod("Streetwear Hype Hoodie", "RandomCo"), _prod("Waxed Field Jacket", "OtherCo")]
    out = _apply_taste_sourcing(products, _spec_with_signals(away=["streetwear"]), None)
    assert out[0].brand == "OtherCo"  # the streetwear-titled item demoted


def test_sourcing_drop_ships_short_rather_than_readmitting():
    # CONTRACT REVERSED by Marcus M1 (R3 Pass B). This asserted "would-be-empty -> keep the
    # original (a thin slot beats nothing)", which meant a rejection was honoured right up until it
    # was the only thing between the user and an empty slot — and then discarded. The need now
    # ships SHORT: no pick beats a junk pick, matching allow_backfill=False on look roles. The
    # underfill cost is accepted deliberately and constrains Pass C Problem 12, not the reverse.
    from services.mart.harness.engine import _apply_taste_sourcing

    counters: dict = {}
    products = [_prod("Noah Tee", "Noah")]
    out = _apply_taste_sourcing(products, _spec_with_signals(drop=["Noah"]), _SOURCING_GRAPH, counters=counters)
    assert out == []
    assert counters["taste_sourcing"]["floor_fired"] is True  # the event is recorded, not silent


def test_sourced_config_registered_and_describes_flag():
    cfg = resolve_config("brand_gate_filtered_sourced")
    assert cfg.graph_prefer is True
    assert cfg.brand_gate and cfg.constraint_filter and cfg.knowledge_rules and cfg.budget_substitution
    assert "graph_prefer" in EngineConfig(name="x").describe()


def test_graph_prefer_end_to_end_reorders_and_counts(monkeypatch):
    import services.mart.harness.engine as eng

    monkeypatch.setattr(eng, "_safe_graph", lambda: _SOURCING_GRAPH)
    spec = ProductSpec(
        spec_id="e",
        query="field jacket",
        intent="open",
        category="outerwear",
        user_context={"mart_signals": {"away": ["streetwear"]}},
    )
    search = _fake_search([_prod_raw("Noah Tee", "Noah"), _prod_raw("Filson Mackinaw", "Filson")])
    counters: dict = {}
    out = run_spec_through_engine(spec, "brand_gate_filtered_sourced", search, counters=counters)
    assert out[0].brand == "Filson"
    assert counters["graph_prefer"]["reordered"] is True


def _prod_raw(title, brand, source="shop.com"):
    return _raw(title, title, brand, "$120.00", source, f"https://{source}/{title}")


# --- CD #210/#212: retailer/source-quality demotion (resale + outlet) ---


def test_sourcing_demotes_resale_marketplace():
    from services.mart.harness.engine import _apply_taste_sourcing

    products = [
        _prod("Filson Mackinaw", "Filson", source="poshmark.com"),
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),
    ]
    out = _apply_taste_sourcing(products, _spec_with_signals(), _SOURCING_GRAPH)
    assert out[0].source == "filson.com"  # brand-direct beats the reseller listing


def test_sourcing_demotes_outlet_factory_line():
    from services.mart.harness.engine import _apply_taste_sourcing

    products = [
        _prod("Chinos", "BananaRepublic", source="Banana Republic Factory"),
        _prod("Chinos Slim", "BananaRepublic", source="bananarepublic.com"),
    ]
    out = _apply_taste_sourcing(products, _spec_with_signals(), None)
    assert "factory" not in (out[0].source or "").lower()  # mainline leads, factory line demoted


def test_sourcing_taste_outranks_retailer():
    from services.mart.harness.engine import _apply_taste_sourcing

    # an ON-TASTE item from a reseller still beats an OFF-TASTE item from a clean store:
    # retailer quality is a tie-break BELOW taste, not above it.
    products = [_prod("Filson Jacket", "Filson", source="poshmark.com"), _prod("Noah Tee", "Noah", source="noah.com")]
    out = _apply_taste_sourcing(products, _spec_with_signals(toward=["workwear"], away=["streetwear"]), _SOURCING_GRAPH)
    assert out[0].brand == "Filson"


# --- CD #240: two-tier source-quality (junk-resale DROP, curated-resale DEMOTE) ---


def test_source_quality_drops_junk_resale_when_cleaner_exists():
    from services.mart.harness.engine import _apply_source_quality

    products = [
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="poshmark.com"),  # junk resale — dropped
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="toddsnyder.com"),
        _prod("Filson Cruiser", "Filson", source="filson.com"),
        _prod("Noah Tee", "Noah", source="noah.com"),
    ]
    out = _apply_source_quality(products, min_results=3)
    sources = [p.source for p in out]
    assert "poshmark.com" not in sources  # junk resale dropped: 3 clean items remain
    assert len(out) == 3


def test_source_quality_keeps_curated_resale_but_demotes_it():
    # CD #240: Grailed / The RealReal are authenticated — KEPT (never dropped), just ranked
    # below a clean authorized retailer of the same item. The taste!=budget case (#18).
    from services.mart.harness.engine import _apply_source_quality

    products = [
        _prod("Aime Leon Dore Rugby", "ALD", source="grailed.com"),  # curated — kept, demoted
        _prod("Aime Leon Dore Rugby", "ALD", source="aimeleondore.com"),  # clean — leads
        _prod("Drake's Oxford", "Drake's", source="drakes.com"),
    ]
    out = _apply_source_quality(products, min_results=3)
    sources = [p.source for p in out]
    assert "grailed.com" in sources  # curated resale NOT dropped
    assert sources[-1] == "grailed.com"  # but ranked below the clean retailers
    assert len(out) == 3


def test_source_quality_drops_display_name_junk_resale():
    # The #237 bug: SerpAPI source is a display name ("eBay - discount-gifts") and the URL is
    # a Google redirect, so domain-only detection missed it. Name-matching catches it now.
    from services.mart.harness.engine import _apply_source_quality

    redirect = "https://www.google.com/search?ibp=oshop&q=x"
    pool = [
        {"source": "eBay - discount-gifts", "product_url": redirect, "title": "Timberland Watch"},
        {"source": "Fossil", "product_url": redirect, "title": "Fossil Bennett Watch"},
        {"source": "Timex", "product_url": redirect, "title": "Timex Easy Reader"},
        {"source": "Macy's", "product_url": redirect, "title": "Timex Southview"},
    ]
    out = _apply_source_quality(pool, min_results=3)
    assert not any("ebay" in (p["source"] or "").lower() for p in out)  # display-name eBay dropped
    assert len(out) == 3


def test_source_quality_floor_backfills_when_junk_resale_is_only_source():
    from services.mart.harness.engine import _apply_source_quality

    # every result is junk resale -> the floor keeps enough so the slot is never emptied.
    products = [
        _prod("Kapital Ring Coat", "Kapital", source="poshmark.com"),
        _prod("Kapital Boro", "Kapital", source="mercari.com"),
    ]
    out = _apply_source_quality(products, min_results=3)
    assert len(out) == 2  # nothing cleaner exists -> both kept rather than an empty feed


def test_source_quality_demotes_factory_below_mainline():
    from services.mart.harness.engine import _apply_source_quality

    products = [
        _prod("Chinos", "BananaRepublic", source="Banana Republic Factory"),
        _prod("Chinos Slim", "BananaRepublic", source="bananarepublic.com"),
    ]
    out = _apply_source_quality(products, min_results=1)
    assert "factory" not in (out[0].source or "").lower()  # mainline leads, factory demoted


def test_source_quality_flag_only_on_sourced_config():
    # Frozen A/B configs stay source_quality=False (byte-identical); only the mart feed opts in.
    from services.mart.harness.engine import ENGINE_CONFIGS

    assert ENGINE_CONFIGS["brand_gate_filtered_sourced"].source_quality is True
    for name in ("raw_serpapi", "brand_gate_filtered", "brand_gate_filtered_budget"):
        assert ENGINE_CONFIGS[name].source_quality is False


def test_legitimacy_junk_resale_below_marketplace_and_overrides_graph():
    from services.mart.harness.grader import _LEGIT_MARKETPLACE, _LEGIT_RESALE, grade_legitimacy

    assert _LEGIT_RESALE < _LEGIT_MARKETPLACE
    # a graph-worthy brand via a JUNK resale source scores the junk tier: provenance overrides
    # the vouch (an unauthenticated eBay listing could be counterfeit — CD #240 precedence C).
    res = grade_legitimacy([_prod("Filson Mackinaw", "Filson", source="poshmark.com")])
    assert res.score == _LEGIT_RESALE


def test_legitimacy_curated_resale_tier():
    from services.mart.harness.grader import (
        _LEGIT_CURATED_RESALE,
        _LEGIT_MARKETPLACE,
        _LEGIT_NEUTRAL,
        grade_legitimacy,
    )

    # curated resale sits above neutral(0.5) and marketplace(0.45) — authenticated (CD #240 B).
    assert _LEGIT_MARKETPLACE < _LEGIT_NEUTRAL < _LEGIT_CURATED_RESALE
    # a NON-graph brand via a curated source scores the curated tier (checked AFTER graph).
    res = grade_legitimacy([_prod("Some Obscure Label Tee", "Obscure Label", source="grailed.com")])
    assert res.score == _LEGIT_CURATED_RESALE


def test_engine_honors_source_quality_flag_end_to_end():
    # The wiring itself: run_spec_through_engine drops junk resale ONLY when the flag is set.
    # (Unit-testing _apply_source_quality can't prove the engine actually calls it.)
    resale = _raw("r", "Todd Snyder Chore Coat", "Todd Snyder", "$180", "poshmark.com", "https://poshmark.com/x")
    c1 = _raw("c1", "Todd Snyder Chore Coat", "Todd Snyder", "$258", "toddsnyder.com", "https://toddsnyder.com/x")
    c2 = _raw("c2", "Filson Cruiser", "Filson", "$395", "filson.com", "https://filson.com/x")
    c3 = _raw("c3", "Noah Core Tee", "Noah", "$65", "noah.com", "https://noah.com/x")
    spec = ProductSpec(spec_id="s", query="chore coat", category="outerwear")
    items = [resale, c1, c2, c3]
    on = run_spec_through_engine(spec, {"name": "sq", "source_quality": True}, _fake_search(items))
    off = run_spec_through_engine(spec, {"name": "plain"}, _fake_search(items))
    assert "poshmark.com" not in [p.source for p in on]  # flag on -> junk resale dropped (3 clean remain)
    assert "poshmark.com" in [p.source for p in off]  # flag off -> byte-identical to today, kept


def test_source_quality_helpers_accept_result_dicts():
    # The look-resolution pool is result DICTS, not Product objects. The shared helpers must
    # read source/url off both — a getattr/.get mixup would pass every Product test but break
    # looks silently.
    from services.mart.harness.engine import _apply_source_quality, _is_junk_resale, _retailer_rank

    assert _is_junk_resale({"source": "poshmark.com"}) is True
    assert _is_junk_resale({"source": "", "product_url": "https://ebay.com/itm/x"}) is True  # url fallback
    assert _is_junk_resale({"source": "Grailed", "product_url": ""}) is False  # curated is NOT junk
    assert _is_junk_resale({"source": "filson.com"}) is False
    # retailer_rank on dicts (CD Pass A order): clean 0, outlet 1, curated 2, marketplace 3,
    # low_credibility 4, junk resale / junk 5.
    assert _retailer_rank({"source": "Banana Republic Factory"}) == 1
    assert _retailer_rank({"source": "Grailed"}) == 2
    assert _retailer_rank({"source": "amazon.com"}) == 3
    assert _retailer_rank({"source": "MensUSA"}) == 4  # low_credibility, demoted below marketplace
    assert _retailer_rank({"source": "poshmark.com"}) == 5
    pool = [{"source": "poshmark.com"}, {"source": "filson.com"}, {"source": "noah.com"}, {"source": "drakes.com"}]
    kept = _apply_source_quality(pool, min_results=3)
    assert {"source": "poshmark.com"} not in kept  # junk-resale floor-drop works on the dict pool too


def test_low_credibility_demoted_never_dropped_on_feed():
    # CD Pass A safety property: a low_credibility source (SHEIN / MensUSA) must SURVIVE both the
    # source-quality stage and the legitimacy floor — DEMOTED below recognized, never DROPPED.
    from services.mart.harness.engine import _apply_legitimacy_filter, _apply_source_quality

    pool = [
        {
            "source": "Taylor Stitch",
            "product_url": "https://taylorstitch.com/a",
            "title": "Chino",
            "brand": "Taylor Stitch",
        },
        {"source": "Todd Snyder", "product_url": "https://toddsnyder.com/b", "title": "Tee", "brand": "Todd Snyder"},
        {"source": "MensUSA", "product_url": "https://mensusa.example/c", "title": "3pc Suit", "brand": "Aldous"},
    ]
    kept = _apply_source_quality(list(pool))
    sources = [p["source"] for p in kept]
    assert "MensUSA" in sources  # low_credibility NOT dropped by source-quality
    assert sources[-1] == "MensUSA"  # demoted below the clean retailers (rank 4 > clean 0)

    # legitimacy floor drops scam + junk ONLY — a low_credibility SHEIN listing survives it.
    shein = Product.from_raw(_raw("s", "Linen Shirt", "SHEIN", "$12", "SHEIN", "https://shein.com/x"))
    clean = Product.from_raw(_raw("c", "Chino", "Taylor Stitch", "$120", "Taylor Stitch", "https://taylorstitch.com/x"))
    legit = _apply_legitimacy_filter([shein, clean])
    assert any(p is shein for p in legit)  # low_credibility survives the legitimacy floor
    # grade_junk telemetry buckets the new tier explicitly (Pass A Stage-1 fix).
    assert grader.grade_junk([shein, clean]).detail["low_credibility_count"] == 1


# --- BGX: the open requery routes through `_call_search` --------------------------------------


def _requery_probe():
    """A search_fn that records the FULL call shape. The gated call (brands truthy) returns
    nothing, so the open requery always fires."""
    calls: list = []

    def _fn(query, brands, max_results, start, max_price=None, **kw):
        calls.append({"brands": brands, "kwargs": dict(kw)})
        if brands:
            return []
        return [_raw("o1", "Clean White Sneaker", "Reebok", "$80.00", "reebok.com", "https://reebok.com/o1")]

    return _fn, calls


def test_requery_keeps_the_five_argument_call_for_a_plain_search_fn():
    """THE FROZEN-FIXTURE GUARANTEE, asserted rather than reasoned. Routing the requery through
    `_call_search` (BGX) must not start passing kwargs to a search_fn that never advertised them —
    every frozen fixture, recorded fake and test double has the five-argument signature. The open
    requery must also still be UNGATED: brands=None is the whole point of the call."""
    fn, calls = _requery_probe()
    run_spec_through_engine(_thin_spec(), "brand_gate_filtered", fn, counters={})
    assert len(calls) == 2, "gated call then open requery"
    assert calls[1]["brands"] is None
    assert calls[1]["kwargs"] == {}, f"a plain search_fn must get no extra kwargs: {calls[1]['kwargs']}"


def test_requery_carries_the_need_category_to_an_engine_that_advertises_it():
    """The BGX fix. Under the hybrid engine `search_fn` IS the retriever, and the requery used to
    reach it with no category at all — so `taxonomy_ids_for(None)` was empty, `_tier2` bailed
    before calling, and the widening pull could never touch ungated Shopify. It jumped straight to
    the open web, which inverts the ratified waterfall."""
    fn, calls = _requery_probe()
    fn.accepts_need_category = True
    fn.accepts_widening = True
    run_spec_through_engine(_thin_spec(), "brand_gate_filtered", fn, counters={})
    assert calls[1]["brands"] is None
    # `max_price` binds to the probe's own named parameter, so **kwargs holds only the two
    # opt-in fields — which is exactly what this asserts.
    assert calls[1]["kwargs"] == {"need_category": "streetwear_sneakers", "widening": True}


def test_requery_omits_widening_for_a_category_aware_engine_that_does_not_take_it():
    """Two independent opt-ins. A retriever migrated for `need_category` but not for `widening`
    must still get the category — one combined flag would make a half-migrated seam silently drop
    the field that already worked."""
    fn, calls = _requery_probe()
    fn.accepts_need_category = True
    run_spec_through_engine(_thin_spec(), "brand_gate_filtered", fn, counters={})
    assert "widening" not in calls[1]["kwargs"]
    assert calls[1]["kwargs"]["need_category"] == "streetwear_sneakers"


# ---------------------------------------------------------------------------
# price_sanity — the FLOOR direction nothing else checked
# ---------------------------------------------------------------------------


def _priced(price, category_title="Wool Overcoat"):
    return Product.from_raw(
        {
            "product_id": f"p{price}",
            "title": category_title,
            "brand": "Somebrand",
            "price": f"${price}",
            "source": "example.com",
        }
    )


def _spec_for(category, **kw):
    return ProductSpec(spec_id="ps", query="a coat", intent="vouched", category=category, **kw)


def test_price_sanity_flags_implausibly_cheap_listing():
    """A $12 'wool overcoat' passes every OTHER axis — in budget, not junk by domain,
    right silhouette, plausible title. This is the axis that catches it."""
    res = grader.grade_price_sanity([_priced(12), _priced(240)], _spec_for("outerwear"))
    assert res.applicable
    assert res.detail["band"] == 300.0 and res.detail["floor"] == 30.0
    assert res.detail["implausible"] == 1
    assert abs(res.score - 0.5) < 1e-9
    assert res.detail["examples"][0]["price"] == 12.0


def test_price_sanity_does_not_punish_a_genuine_sale():
    """Deliberately loose: one tenth of the band clears any legitimate clearance price.
    The false-flag direction is the dangerous one (see retrieval/guard.py's discipline)."""
    res = grader.grade_price_sanity([_priced(35), _priced(31)], _spec_for("outerwear"))
    assert res.applicable and res.score == 1.0


def test_price_sanity_is_provenance_independent():
    """The whole point of the axis: an off-graph brand can WIN on it. Identical prices,
    one curated brand and one nobody has ever vouched for, must score identically —
    otherwise it is allowlist_compliance wearing a different name."""
    on_graph = Product.from_raw(
        {"product_id": "a", "title": "Wool Overcoat", "brand": "Filson", "price": "$240", "source": "filson.com"}
    )
    off_graph = Product.from_raw(
        {"product_id": "b", "title": "Wool Overcoat", "brand": "Nobody Ever Heard", "price": "$240", "source": "x.com"}
    )
    a = grader.grade_price_sanity([on_graph], _spec_for("outerwear"))
    b = grader.grade_price_sanity([off_graph], _spec_for("outerwear"))
    assert a.applicable and b.applicable and a.score == b.score == 1.0


def test_price_sanity_unbanded_category_is_not_applicable_not_perfect():
    """An unbanded category must read as 'not measured', never as 'measured as perfect' —
    the same distinction feed.py's coverage block insists on."""
    res = grader.grade_price_sanity([_priced(12)], _spec_for("dresses"))
    assert res.applicable is False and res.score is None


def test_price_sanity_unpriced_results_are_not_failures():
    """No price is unknown, not a fail — same discipline as the size check in
    _check_constraints. All-unpriced yields applicable=False rather than a vacuous score."""
    unpriced = Product.from_raw({"product_id": "u", "title": "Wool Overcoat", "brand": "X", "source": "x.com"})
    res = grader.grade_price_sanity([unpriced], _spec_for("outerwear"))
    assert res.applicable is False and res.score is None
    mixed = grader.grade_price_sanity([unpriced, _priced(240)], _spec_for("outerwear"))
    assert mixed.applicable and mixed.score == 1.0 and mixed.detail["unpriced"] == 1


def test_price_sanity_is_unweighted_on_arrival():
    """It ships reported-and-floored, NOT weighted: adding a weighted axis re-scores every
    historical run and breaks the locked brand_gate_filtered baseline."""
    assert "price_sanity" in runner._DIAGNOSTIC_AXES
    assert "price_sanity" not in runner._WEIGHTED_AXES
    for intent_weights in grader._WEIGHTS.values():
        assert "price_sanity" not in intent_weights


# ---------------------------------------------------------------------------
# B5 — thin storefronts demote, never drop, and never via classify_source
# ---------------------------------------------------------------------------


def _listing(source, brand="Bonanza", title="Frontier Moc Toe Work Boots"):
    return {"source": source, "product_url": f"https://{_alnum_host(source)}/x", "brand": brand, "title": title}


def _alnum_host(s):
    return "".join(c for c in s.lower() if c.isalnum()) + ".com"


def test_thin_storefront_demotes_only_behind_its_flag(monkeypatch):
    from services.mart.harness.engine import _retailer_rank

    p = _listing("827 Outpost")
    monkeypatch.setattr("utils.config.EURA_MART_STOREFRONT_DEPTH", False, raising=False)
    assert _retailer_rank(p) == 0
    monkeypatch.setattr("utils.config.EURA_MART_STOREFRONT_DEPTH", True, raising=False)
    assert _retailer_rank(p) == 1


def test_thin_storefront_is_a_demote_never_a_drop(monkeypatch):
    """Rank 1 sits above curated resale, marketplace, low-credibility and junk. A thin
    storefront must still be reachable — it sells real product."""
    from services.mart.harness.engine import _MAX_RETAILER_RANK, _retailer_rank

    monkeypatch.setattr("utils.config.EURA_MART_STOREFRONT_DEPTH", True, raising=False)
    assert 0 < _retailer_rank(_listing("827 Outpost")) < _MAX_RETAILER_RANK


def test_thin_storefront_does_not_touch_junk_or_legitimacy(monkeypatch):
    """It is a RANK question. Folding shallowness into classify_source would degrade two axes
    that are load-bearing for scam and P2P handling to express a merchandising preference."""
    from services.mart.harness.domains import classify_source

    assert classify_source("827 Outpost", "https://827outpost.com/x", "Bonanza", "Boots") == "unclassified"
    res = grader.grade_junk([Product.from_raw({"product_id": "a", "title": "Boots", "source": "827 Outpost"})])
    assert res.score == 1.0  # not junk, and must not become junk


def test_thin_storefront_set_does_not_catch_first_party_makers(monkeypatch):
    """The calibration hazard. Hanks Belts is a legitimate first-party US leather maker whose
    title ('The Canyon') does not echo its name — exactly the case a name-mismatch heuristic
    would have false-flagged, which is why this is an authored set."""
    from services.mart.harness.engine import _retailer_rank

    monkeypatch.setattr("utils.config.EURA_MART_STOREFRONT_DEPTH", True, raising=False)
    assert _retailer_rank(_listing("Hanks Belts", brand="Hanks Belts", title="The Canyon")) == 0
    assert _retailer_rank(_listing("Schott N.Y.C.", brand="Schott N.Y.C.", title="BT54")) == 0


def test_scam_override_derives_from_the_rank_scale_not_a_literal():
    """`rank = 9` meant 'below every tier' in a literal whose meaning lived in another module.
    Widening the rank scale would have silently broken it."""
    from services.mart.harness.engine import _MAX_RETAILER_RANK

    assert _MAX_RETAILER_RANK == 5
    src = (Path(__file__).parent.parent / "services" / "mart" / "search_service.py").read_text()
    assert "_RANK_SCAM = _MAX_RETAILER_RANK + 1" in src
    assert "rank = 9" not in src


# ---------------------------------------------------------------------------
# S1a — the tier-1 Catalog exemption must not cover a multi-brand retailer
# ---------------------------------------------------------------------------


def _gated_row(title, shop="Kith"):
    """A row served by the GID-gated tier-1 Catalog call from `shop`'s own Shopify store."""
    return {"title": title, "brand": shop, "source": shop, "engine": "catalog", "catalog_tier": 1}


def test_gated_retailer_shop_does_not_claim_other_brands_products():
    """Kith is a curated graph row WITH a shopify_gid, so the router gates to its shop and stamps
    tier 1 — and Kith's shop legitimately sells Nike, Vans and Arc'teryx. Measured on a dev drop:
    a Nike Dunk shipped branded `Kith`, counting against Kith's max_per_brand and keying a Nike
    gesture onto Kith in the score ledger."""
    from services.mart.harness.brands import resolve_brand

    assert resolve_brand(_gated_row("Nike Dunk Low Retro SE - Phantom / Phantom")) == "Nike"
    assert resolve_brand(_gated_row("VANS LX Old Skool 36")) == "Vans"
    assert resolve_brand(_gated_row("Arc'teryx Gamma Lightweight Jacket")) == "Arc'teryx"


def test_a_retailer_shops_own_products_still_resolve_to_it():
    """Narrowing the exemption must not stop Kith being a brand. Its own products carry the name
    in the title, so the graph match returns it before any retailer logic runs."""
    from services.mart.harness.brands import resolve_brand

    assert resolve_brand(_gated_row("Kith Adrian Tee - Sandrift")) == "Kith"
    assert resolve_brand(_gated_row("Kith Washed Canvas Ariel Blouson Jacket")) == "Kith"


def test_single_brand_gated_shop_keeps_the_exemption():
    """The Jordan-Brand regression the exemption exists for: an Alex Mill sweater whose STYLE NAME
    is 'Jordan' must not resolve to Jordan Brand. That hazard is real for every single-brand maker,
    so the narrowing is keyed on KNOWN_RETAILERS rather than applied to all gated rows."""
    from services.mart.harness.brands import resolve_brand

    assert resolve_brand(_gated_row("Jordan Sweater in Merino", shop="Alex Mill")) == "Alex Mill"
    assert resolve_brand(_gated_row("The Democratic Jean", shop="Taylor Stitch")) == "Taylor Stitch"


def test_kith_is_on_the_retailer_list_that_drives_both_paths():
    from services.mart.harness.brands import KNOWN_RETAILERS

    assert "kith" in KNOWN_RETAILERS


# ---------------------------------------------------------------------------
# H2 — the register axis gets a positive half
# ---------------------------------------------------------------------------


def _reg_spec(ident="workwear, utilitarian, rugged", **uc):
    return ProductSpec(
        spec_id="h2",
        query="work boots",
        intent="vouched",
        category="boots",
        user_context={"taste_identity": ident, "gender": "men", **uc},
    )


def _reg_products():
    return [
        Product.from_raw(
            {
                "product_id": "a",
                "title": "Filson Leather Belt",
                "brand": "Filson",
                "price": "$100",
                "source": "filson.com",
            }
        ),
        Product.from_raw(
            {
                "product_id": "b",
                "title": "Drew's 6\" Moc Toe Work Boot",
                "brand": "Drew's Boots",
                "price": "$390",
                "source": "drewsboots.com",
            }
        ),
    ]


def _reg_run(monkeypatch, on, spec=None):
    from services.mart.harness.engine import _apply_taste_sourcing, _safe_graph

    monkeypatch.setattr("utils.config.EURA_MART_REGISTER_TOWARD", on, raising=False)
    counters = {}
    out = _apply_taste_sourcing(_reg_products(), spec or _reg_spec(), _safe_graph(), counters=counters)
    return [(p.brand, p.taste_tier) for p in out], counters


def test_an_off_graph_product_can_now_earn_a_positive_tier(monkeypatch):
    """G0's bottom line: 649 candidates, not one above tier 0, because both scoring axes are
    graph-keyed. The register axis keys on what the CANDIDATE claims, so a work boot can claim
    `workwear_safety` on its own title regardless of who made it."""
    off, _ = _reg_run(monkeypatch, False)
    assert off == [("Filson", 0), ("Drew's Boots", 0)], "baseline: everything ties at tier 0"

    on, counters = _reg_run(monkeypatch, True)
    assert on[0] == ("Drew's Boots", 1), "an off-graph product must be able to beat a graph one on merit"
    assert counters["taste_sourcing"]["register_toward_resolution"] == {"workwear": ["workwear_safety"]}


def test_the_identity_is_fragmented_because_triggers_match_exactly(monkeypatch):
    """`registers_for` matches a trigger EXACTLY while a taste identity is a phrase list, so the
    whole string can never hit and its parts can. Without fragmenting, a cold-start user — the
    population G0 measured as entirely flat — resolves nothing."""
    from services.mart.harness.engine import _identity_register_terms

    terms = _identity_register_terms(_reg_spec())
    assert "workwear" in terms and "workwear, utilitarian, rugged" in terms


def test_coverage_is_bounded_by_the_authored_lexicon(monkeypatch):
    """The honest ceiling on H2, pinned so it is not mistaken for a mechanism failure. The lexicon
    holds five registers, all rugged/athletic/outdoor; there is nothing for streetwear, old-money,
    minimalist or tailored. Of six personas exactly one resolves. Expanding it is curated data in
    Marcus's lane."""
    on, counters = _reg_run(monkeypatch, True, _reg_spec("streetwear, baggy fits, bold but intentional"))
    assert on == [("Filson", 0), ("Drew's Boots", 0)]
    assert "register_toward_resolution" not in counters.get("taste_sourcing", {})


def test_away_wins_over_toward_on_the_same_register(monkeypatch):
    """A user who said both has changed their mind, and the safe reading of a contradiction is the
    restrictive one. Applied by DELETING the positive rather than summing, so a negative can never
    be softened into a weak positive by an older toward term."""
    from services.mart.harness.engine import _resolve_register_scores, _resolve_toward_register_scores

    neg, _ = _resolve_register_scores(["workwear"], {})
    pos, _ = _resolve_toward_register_scores(["workwear"], {})
    assert neg["workwear_safety"] < 0 < pos["workwear_safety"]

    monkeypatch.setattr("utils.config.EURA_MART_REGISTER_TOWARD", True, raising=False)
    spec = _reg_spec(mart_signals={"away": ["workwear"], "toward": []})
    from services.mart.harness.engine import _apply_taste_sourcing, _safe_graph

    out = _apply_taste_sourcing(_reg_products(), spec, _safe_graph(), counters={})
    tiers = {p.brand: p.taste_tier for p in out}
    assert tiers["Drew's Boots"] < 0, "the away term must not be softened by the identity's toward"


def test_a_positive_register_never_enters_a_drop_band():
    """The bands partition on `<= _REGISTER_DROP_AT` and `<= -W_DIRECTION`. A positive cannot reach
    either by arithmetic — asserted rather than left to the reader, because a future edit to those
    predicates would silently start dropping on the toward channel."""
    from services.mart.harness.engine import _REGISTER_DROP_AT, W_DIRECTION, _resolve_toward_register_scores

    pos, _ = _resolve_toward_register_scores(["workwear"], {})
    for score in pos.values():
        assert score > 0
        assert not (score <= _REGISTER_DROP_AT or score <= -W_DIRECTION)
