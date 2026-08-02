"""Tests for the Shopify Local Product Index (board #1).

Pure-unit coverage (no network / no DB) for normalization, extraction, feed-shape, source
classification, and the feed hook. A guarded DB block covers upsert idempotency, stale
marking, and the query filters against the real local_products table (skips if no DB).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as config
from services.mart.harness.domains import classify_source
from services.mart.harness.specs import ProductSpec
from services.shopify import feed_hook
from services.shopify.brand_config import BRANDS, BRANDS_BY_KEY
from services.shopify.normalize import normalize_product, row_to_feed_dict

# --- fixtures ------------------------------------------------------------------------------

TAYLOR_STITCH = BRANDS_BY_KEY["taylor_stitch"]
STUSSY = BRANDS_BY_KEY["stussy"]
ALEX_MILL = BRANDS_BY_KEY["alex_mill"]


def _product(**overrides):
    base = {
        "id": 111,
        "title": "Dry Wax Field Jacket in Grey",
        "handle": "dry-wax-field-jacket-grey",
        "product_type": "Outerwear",
        "vendor": "Some Retailer",  # deliberately wrong — config brand must win
        "tags": ["mens", "Color:Grey", "Jackets"],
        "images": [{"src": "https://cdn.example.com/a.jpg"}],
        "variants": [{"price": "298.00", "available": True, "option1": "M"}],
        "options": [{"name": "Color", "values": ["Grey"]}],
    }
    base.update(overrides)
    return base


# --- normalization -------------------------------------------------------------------------


def test_normalize_row_columns_and_brand_override():
    row = normalize_product(_product(), TAYLOR_STITCH)
    assert row["shopify_id"] == 111
    assert row["brand"] == "Taylor Stitch"  # config canonical, not the vendor field
    assert row["source"] == "shopify"  # provenance
    assert row["store_url"] == TAYLOR_STITCH.store_url
    assert row["product_url"] == f"{TAYLOR_STITCH.store_url}/products/dry-wax-field-jacket-grey"
    assert row["price_cents"] == 29800
    assert row["available"] is True
    assert row["image_url"] == "https://cdn.example.com/a.jpg"


def test_normalize_returns_none_when_unrepresentable():
    assert normalize_product({"id": 1, "title": "", "handle": "x"}, TAYLOR_STITCH) is None
    assert normalize_product({"id": None, "title": "T", "handle": "h"}, TAYLOR_STITCH) is None


def test_colors_three_source_union():
    # title="...Grey", tag Color:Grey, option Color=Grey all agree -> single 'grey'
    row = normalize_product(_product(), TAYLOR_STITCH)
    assert row["colors"] == ["grey"]

    # distinct signals from each source, gray->grey folded
    p = _product(
        title="Merino Crewneck Sweater",
        tags=["Color:Navy", "womens"],
        options=[{"name": "Color", "values": ["Olive", "Gray"]}],
    )
    row = normalize_product(p, TAYLOR_STITCH)
    assert set(row["colors"]) == {"navy", "olive", "grey"}


def test_gender_extraction_tag_then_default():
    assert normalize_product(_product(tags=["mens"]), ALEX_MILL)["gender"] == "men"
    assert normalize_product(_product(tags=["womens"]), ALEX_MILL)["gender"] == "women"
    # no gender tag -> brand default
    assert normalize_product(_product(tags=["Jackets"]), ALEX_MILL)["gender"] == "men"
    assert normalize_product(_product(tags=["Tees"]), BRANDS_BY_KEY["sporty_and_rich"])["gender"] == "unisex"


def test_canonical_category_title_then_umbrella():
    # title noun wins
    assert normalize_product(_product(title="Merino Crewneck"), STUSSY)["canonical_category"] == "sweater"
    # umbrella map on product_type when title has no garment noun (Outerwear -> jacket, kept)
    assert (
        normalize_product(_product(title="The Aurora", product_type="Outerwear"), STUSSY)["canonical_category"]
        == "jacket"
    )


def test_sleeve_strip_prevents_shorts_miskey():
    # "Short Sleeve" must NOT read as the noun "shorts"
    assert (
        normalize_product(_product(title="Short Sleeve Utility Shirt"), TAYLOR_STITCH)["canonical_category"] == "shirt"
    )
    assert normalize_product(_product(title="Long Sleeve Polo"), TAYLOR_STITCH)["canonical_category"] == "polo"
    # a genuine shorts product still resolves
    assert (
        normalize_product(_product(title="Camp Shorts", product_type="Bottoms"), TAYLOR_STITCH)["canonical_category"]
        == "shorts"
    )
    # colors are extracted from the UNstripped title (strip is garment-only)
    row = normalize_product(_product(title="Short Sleeve Crew in Navy", product_type="Knits", tags=[]), TAYLOR_STITCH)
    # "...Crew" has no vocab noun after strip -> NULL -> dropped by the apparel gate
    assert row is None


def test_apparel_gate_drops_non_apparel_and_null():
    # non-apparel via product_type=Accessories with no garment noun in the title -> dropped
    assert normalize_product(_product(title="Thor Storage Bin 53L", product_type="Accessories"), STUSSY) is None
    assert normalize_product(_product(title="Link Twist Carabiner", product_type="Accessories"), STUSSY) is None
    # unclassifiable (NULL category) -> dropped
    assert normalize_product(_product(title="The Aurora", product_type="Mystery"), STUSSY) is None
    # a title-resolved wearable accessory still passes on its own noun
    assert (
        normalize_product(_product(title="Ribbed Beanie", product_type="Accessories"), STUSSY)["canonical_category"]
        == "beanie"
    )


# --- Phase 1 pool hygiene: head-noun re-key/drop + colorway base (defect 4) -----------------


def test_title_base_strips_colorway():
    from services.shopify.normalize import _title_base

    assert _title_base("The Jack in Pine Twist Waffle") == "the jack"
    assert _title_base("Boot Sock ~ Marled Olive") == "boot sock"
    assert _title_base("USA Gym Short - Heather") == "usa gym short"
    assert _title_base("Merino Crewneck") == "merino crewneck"


def test_tote_pouch_rekey_to_bag_and_kept():
    # CD override (a): tote/pouch re-key to bag and are KEPT (a tote IS a bag)
    assert (
        normalize_product(_product(title="Carryall Marina Tote", product_type="Bags"), STUSSY)["canonical_category"]
        == "bag"
    )
    assert (
        normalize_product(_product(title="Nylon Sling Pouch", product_type="Bags"), STUSSY)["canonical_category"]
        == "bag"
    )
    # consistency: "...Tote Bag" already keys to bag via canonical_garment; "...Tote" now matches it
    assert normalize_product(_product(title="Unisphere Tote Bag"), STUSSY)["canonical_category"] == "bag"


def test_non_apparel_heads_drop_but_modifiers_kept():
    for t in ["Cable Knit Hiking Sock", "Boot Sock ~ Marled Olive", "Insulated Water Bottle", "Trail Carabiner"]:
        assert normalize_product(_product(title=t, product_type="Accessories"), STUSSY) is None, t
    # a real garment whose title merely CONTAINS a non-apparel word as a modifier is KEPT
    # (head noun is the last word after colorway strip → "shirt", not "blanket")
    assert (
        normalize_product(_product(title="The Ranger Shirt in Sable Heather Blanket Stripe"), STUSSY)[
            "canonical_category"
        ]
        == "shirt"
    )
    assert normalize_product(_product(title="Webbing Belt"), STUSSY)["canonical_category"] == "belt"


def test_d8_zero_or_null_price_dropped():
    # TS "Spacer -" layout placeholders ship at 0.00
    assert (
        normalize_product(
            _product(title="Spacer - Sweaters 01", variants=[{"price": "0.00", "available": True}]), TAYLOR_STITCH
        )
        is None
    )
    assert normalize_product(_product(variants=[{"available": True}]), TAYLOR_STITCH) is None  # null price
    # a real priced garment still passes
    assert (
        normalize_product(_product(variants=[{"price": "98.00", "available": True}]), TAYLOR_STITCH)["price_cents"]
        == 9800
    )


def test_d9_pins_and_merch_dropped_as_head():
    for t in [
        "Enamel Pin ~ Type 3s Jacket",
        "Enamel Pin ~ Jeans",
        "Woven Patch",
        "Fridge Magnet",
        "Art Print",
        "Field Zine",
    ]:
        assert normalize_product(_product(title=t, product_type="Accessories"), STUSSY) is None, t
    # a garment with a merch word as a MODIFIER is kept (head is the real garment)
    assert normalize_product(_product(title="Floral Print Shirt"), STUSSY)["canonical_category"] == "shirt"


def test_d11_colorway_noun_no_longer_poisons_category():
    # the "non-garment token wins category" class fix: a colorway suffix's noun must not set the
    # garment — resolve from the colorway-stripped base, fall back to the full title on NULL.
    def cat(title, pt="Wovens"):
        r = normalize_product(_product(title=title, product_type=pt), TAYLOR_STITCH)
        return r["canonical_category"] if r else None

    assert cat("The Bywater Polo in Rinsed Indigo Knit Stripe") == "polo"  # not "knit"
    assert cat("The Hyde Shirt in White Pinpoint Oxford") == "shirt"  # not "oxford"
    assert cat("Standard Pleated Pant in Chino", "Bottoms") == "pant"  # not "chino"
    assert cat("Supply Jacket // Stealth Black", "Outerwear") == "jacket"  # // separator stripped
    assert cat("Made in USA Tee", "Tees") == "tee"  # base "made" NULL -> full-title fallback keeps it
    # gaiter re-keys to scarf (CD refinement — scarf is in the vocab), not dropped, not left as knit
    assert cat("Knit Gaiter", "Accessories") == "scarf"


def test_d10_kids_youth_junior_dropped_but_kid_mohair_kept():
    for t in ["Stars Health Crew Kids Sweatpants", "Youth Logo Tee", "Junior Gym Short"]:
        assert normalize_product(_product(title=t, product_type="Bottoms"), BRANDS_BY_KEY["sporty_and_rich"]) is None, t
    # singular "kid" (the fabric kid mohair / kidskin) must NOT be caught
    assert normalize_product(_product(title="Kid Mohair Crewneck"), STUSSY)["canonical_category"] == "sweater"


# --- feed dict shape (SerpAPI parity) ------------------------------------------------------

_SERPAPI_KEYS = {
    "product_id",
    "title",
    "brand",
    "price",
    "currency",
    "image_url",
    "product_url",
    "source",
    "rating",
    "reviews",
    "extensions",
    "immersive_token",
}


def test_row_to_feed_dict_matches_serpapi_shape():
    row = normalize_product(_product(), TAYLOR_STITCH)
    fd = row_to_feed_dict(row)
    assert set(fd.keys()) >= _SERPAPI_KEYS  # has every key the pipeline reads (+ retailer_url, F2)
    assert fd["retailer_url"] == fd["product_url"]  # F2: local mirrors the direct URL as destination
    assert fd["source"] == "Taylor Stitch"  # DISPLAY name, not provenance/domain
    assert fd["brand"] == "Taylor Stitch"
    assert fd["price"] == "$298.00"
    assert fd["currency"] == "USD"
    assert fd["immersive_token"] == ""  # retailer-link enrichment no-ops
    assert fd["extensions"] == ["Grey"]  # colors ride here for palette scoring
    assert fd["product_url"].startswith(TAYLOR_STITCH.store_url)
    # R3 Pass C (C6): stock status existed on the row and was dropped at this boundary, so no
    # candidate downstream could know whether it was still buyable.
    assert fd["available"] == row["available"]


def test_available_survives_when_the_row_lacks_it():
    # Defensive: a row written before `available` was normalized carries no key -> None, not KeyError.
    assert row_to_feed_dict({"brand": "X", "shopify_id": 1, "title": "T", "price_cents": 100})["available"] is None


def test_feed_dict_priceless_is_empty_string():
    # D8 drops null-price at ingest, so exercise the serializer's null guard directly (defensive:
    # a legacy null-price row could still exist in the table).
    assert row_to_feed_dict({"brand": "X", "shopify_id": 1, "title": "T", "price_cents": None})["price"] == ""


def test_f2_retailer_url_survives_product_roundtrip():
    # the mirror must survive Product.from_raw -> to_dict so the flat feed item carries it
    from services.mart.harness.engine import Product

    local = row_to_feed_dict(normalize_product(_product(), TAYLOR_STITCH))
    assert Product.from_raw(local).to_dict()["retailer_url"] == local["product_url"]
    # SerpAPI-shaped raw (no retailer_url) stays None — enrichment fills it later, unchanged
    serp = {"product_id": "s", "title": "T", "brand": "B", "price": "$1.00", "product_url": "https://x/y"}
    assert Product.from_raw(serp).to_dict()["retailer_url"] is None


def test_f1_c2_augment_applies_budget_ceiling_and_cap(monkeypatch):
    # F1: the augment must pass the resolved per-need ceiling as max_price (the sourced config passes
    # None). C2: it must cap the injection at _INJECT_CAP.
    import services.shopify.query as q
    from services.shopify.feed_hook import _INJECT_CAP, augment_search_fn

    seen = {}

    def fake_query(spec, *, gender=None, max_price=None, limit=None):
        seen["max_price"] = max_price
        seen["limit"] = limit
        return []

    monkeypatch.setattr(q, "query_local_products", fake_query)
    spec = _spec(query="leather boots", gender="men")
    spec.constraints = {"budget_max": 280, "currency": "USD"}
    aug = augment_search_fn(lambda *a, **k: [], spec)
    aug("leather boots", None, 10, 0, max_price=None)  # engine passes None (budget_cap=False)
    assert seen["max_price"] == 280  # resolved ceiling enforced despite the None from the engine
    assert seen["limit"] == _INJECT_CAP == 4


# --- source classification (never dropped) -------------------------------------------------


def test_all_brand_domains_and_display_names_classify_ok():
    for brand in BRANDS:
        product_url = f"{brand.store_url}/products/x"
        # feed dict uses the display name as `source`; classification must still be 'ok'
        assert classify_source(brand.canonical_brand, product_url) == "ok", brand.key
        # the bare domain is also not on any junk/resale/marketplace tier
        assert classify_source(brand.domain, product_url) == "ok", brand.key


def test_stussy_stored_as_graph_form():
    assert STUSSY.canonical_brand == "Stüssy"  # graph full_name, matches feed max_per_brand


# --- feed hook -----------------------------------------------------------------------------


def _spec(query="navy merino crewneck sweater", color=None, gender="men", spec_id="gen_test_0"):
    # spec_id default has an EVEN trailing index -> C1 makes local LEAD (holds i=0)
    constraints = {"color": color} if color else {}
    return ProductSpec(
        spec_id=spec_id,
        query=query,
        intent="open",
        constraints=constraints,
        user_context={"gender": gender},
    )


def test_is_enabled_reads_config_at_call_time(monkeypatch):
    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", False)
    assert feed_hook.is_enabled() is False
    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", True)
    assert feed_hook.is_enabled() is True


def test_augment_merges_local_rows(monkeypatch):
    serp_row = {"product_id": "serp1", "title": "Some Sweater", "source": "nordstrom.com"}
    local_row = {"product_id": "shopify_stussy_1", "title": "Stüssy Knit", "source": "Stüssy"}

    import services.shopify.query as q

    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [local_row])

    def base_fn(query, brands, max_results, offset=0, *, max_price=None, **kw):
        return [serp_row]

    counters: dict = {}
    aug = feed_hook.augment_search_fn(base_fn, _spec(spec_id="gen_x_0"), counters=counters)  # even -> local leads
    out = aug("navy sweater", None, 10, 0, max_price=200)
    assert out == [local_row, serp_row]  # C1: even need-index -> local leads (holds i=0)
    assert counters["shopify_local"]["injected"] == 1


def test_c1_alternation_by_need_index(monkeypatch):
    import services.shopify.query as q

    serp = {"product_id": "serp1"}
    local = {"product_id": "shopify_x_1"}
    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [dict(local)])

    def run(spec_id):
        aug = feed_hook.augment_search_fn(lambda *a, **k: [dict(serp)], _spec(spec_id=spec_id))
        return [p["product_id"] for p in aug("q", None, 10, 0, max_price=None)]

    assert run("gen_tees_6")[0] == "shopify_x_1"  # even -> local leads
    assert run("gen_denim_1")[0] == "serp1"  # odd -> serp leads
    assert run("no_index")[0] == "serp1"  # non-numeric -> serp leads (conservative)


def test_explicit_policy_overrides_index(monkeypatch):
    # CD board id 37: the merge leader is set by an EXPLICIT policy, not spec_id shape.
    import services.shopify.query as q
    from services.shopify.feed_hook import ALTERNATE, LOCAL_LEADS, SERP_LEADS, augment_search_fn

    serp, local = {"product_id": "serp1"}, {"product_id": "shopify_x_1"}
    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [dict(local)])

    def lead(policy, spec_id):
        aug = augment_search_fn(lambda *a, **k: [dict(serp)], _spec(spec_id=spec_id), policy=policy)
        return aug("q", None, 10, 0, max_price=None)[0]["product_id"]

    # SERP_LEADS / LOCAL_LEADS ignore the index entirely
    assert lead(SERP_LEADS, "gen_x_0") == "serp1"  # even index, but serp still leads
    assert lead(LOCAL_LEADS, "gen_x_1") == "shopify_x_1"  # odd index, but local still leads
    # ALTERNATE honors the index
    assert lead(ALTERNATE, "gen_x_0") == "shopify_x_1"
    assert lead(ALTERNATE, "gen_x_1") == "serp1"


def test_each_surface_gets_its_policy():
    # CD board id 37: wiring assertion so the per-surface policy cannot silently drift.
    import inspect

    import utils.config as cfg
    from services.mart.harness import looks_resolver, runner

    # standalone default is ALTERNATE (C1); looks LIVE default is serp_leads (the A/B control)
    assert inspect.signature(runner.run_spec).parameters["local_policy"].default == "alternate"
    assert cfg.SHOPIFY_LOOKS_LOCAL_POLICY in ("serp_leads", "local_leads")
    assert cfg.SHOPIFY_LOOKS_LOCAL_POLICY == "serp_leads"  # live/control until the A/B decides
    # looks_resolver reads the looks policy from config (not the spec_id) and threads it to run_spec
    src = inspect.getsource(looks_resolver.resolve_look)
    assert "SHOPIFY_LOOKS_LOCAL_POLICY" in src and "local_policy=" in src


def _serp_shaped(pid, brand, source, url, title):
    return {
        "product_id": pid,
        "title": title,
        "brand": brand,
        "price": "$150.00",
        "currency": "USD",
        "image_url": "",
        "product_url": url,
        "source": source,
        "rating": None,
        "reviews": None,
        "extensions": [],
        "immersive_token": "",
    }


def _run_merge(monkeypatch, local_row, serp_row, spec_id):
    import asyncio

    import services.shopify.query as q
    from services.mart.harness import runner
    from services.mart.harness.specs import ProductSpec

    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", True)
    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [dict(local_row)])
    spec = ProductSpec(spec_id=spec_id, query="merino crewneck sweater", intent="open", user_context={"gender": "men"})
    res = asyncio.run(
        runner.run_spec(
            spec, "brand_gate_filtered_sourced", search_fn=lambda *a, **k: [dict(serp_row)], with_taste=False
        )
    )
    return [p["product_id"] for p in res["products"]]


def test_c1_ingraph_local_wins_tie_when_it_leads(monkeypatch):
    # even need-index -> local leads -> in-graph local wins the genuine tie at rank 0
    local = _serp_shaped(
        "shopify_ts_1", "Taylor Stitch", "Taylor Stitch", "https://www.taylorstitch.com/p", "The Merino Crewneck"
    )
    serp = _serp_shaped("serp1", "Taylor Stitch", "nordstrom.com", "https://nordstrom.com/x", "Merino Crewneck Sweater")
    assert _run_merge(monkeypatch, local, serp, "gen_x_0")[0].startswith("shopify_")  # even -> local leads
    # odd need-index -> serp leads -> the tied in-graph SerpAPI item takes rank 0 instead
    assert not _run_merge(monkeypatch, local, serp, "gen_x_1")[0].startswith("shopify_")


def test_phase2_offgraph_local_still_sinks(monkeypatch):
    # off-graph local (Alex Mill) must NOT win even when it LEADS — not_in_graph sinks it below
    # the in-graph SerpAPI item. Merge order changes only the tiebreak, not the sort key.
    local = _serp_shaped("shopify_am_1", "Alex Mill", "Alex Mill", "https://www.alexmill.com/p", "The Merino Crewneck")
    serp = _serp_shaped("serp1", "Taylor Stitch", "nordstrom.com", "https://nordstrom.com/x", "Merino Crewneck Sweater")
    ids = _run_merge(monkeypatch, local, serp, "gen_x_0")  # even -> local leads, yet it still sinks
    assert ids and not ids[0].startswith("shopify_"), ids  # in-graph SerpAPI outranks off-graph local


def test_augment_passes_through_when_no_local(monkeypatch):
    import services.shopify.query as q

    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [])

    serp_row = {"product_id": "serp1"}
    aug = feed_hook.augment_search_fn(lambda *a, **k: [serp_row], _spec())
    assert aug("q", None, 10, 0, max_price=None) == [serp_row]


def test_counter_shape_uniform_on_zero_injection(monkeypatch):
    # defect 7: even when nothing is injected, the counter carries {injected: 0} (uniform shape)
    import services.shopify.query as q

    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [])
    counters: dict = {}
    aug = feed_hook.augment_search_fn(lambda *a, **k: [{"product_id": "s"}], _spec(), counters=counters)
    aug("q", None, 10, 0, max_price=None)
    assert counters["shopify_local"] == {"injected": 0}


# --- Phase 1 pool hygiene: colorway dedup (defect 5) ---------------------------------------


def test_dedup_colorways_keeps_cheapest_id_breaks_price_tie():
    from services.shopify.query import _dedup_colorways

    rows = [
        {"brand": "Taylor Stitch", "title": "The Jack in Pine", "shopify_id": 1, "price_cents": 12800},
        {"brand": "Taylor Stitch", "title": "The Jack in Timber", "shopify_id": 2, "price_cents": 8900},
        {"brand": "Taylor Stitch", "title": "The Jack in Sable", "shopify_id": 3, "price_cents": 8900},  # ties #2
        {"brand": "Taylor Stitch", "title": "The Democratic Jean in Indigo", "shopify_id": 9, "price_cents": 15000},
    ]
    out = _dedup_colorways(rows, limit=20)
    jacks = [r for r in out if "jack" in r["title"].lower()]
    # CD override (b): cheapest colorway wins (8900, not the lowest-id 12800); shopify_id 2 breaks
    # the 8900 tie over 3
    assert len(jacks) == 1 and jacks[0]["shopify_id"] == 2
    assert len(out) == 2  # The Jack + The Democratic Jean


def test_dedup_colorways_null_price_sorts_last():
    from services.shopify.query import _dedup_colorways

    rows = [
        {"brand": "B", "title": "X in Red", "shopify_id": 5, "price_cents": None},
        {"brand": "B", "title": "X in Blue", "shopify_id": 6, "price_cents": 9900},
    ]
    out = _dedup_colorways(rows, 20)
    assert len(out) == 1 and out[0]["shopify_id"] == 6  # a priced colorway beats a null-price one


# --- instrumentation: shopify_local counters in the per-need diag ---------------------------


def _serp_dict(pid, title, source, url):
    return {
        "product_id": pid,
        "title": title,
        "brand": "Nordstrom",
        "price": "$120.00",
        "currency": "USD",
        "image_url": "",
        "product_url": url,
        "source": source,
        "rating": None,
        "reviews": None,
        "extensions": [],
        "immersive_token": "",
    }


def _run_build_feed(monkeypatch, flag, local_rows):
    import asyncio

    import services.shopify.query as q
    from services.mart.harness.feed import build_feed

    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", flag)
    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [dict(r) for r in local_rows])

    def fake_search(query, brands, max_results, offset=0, *, max_price=None, **kw):
        return [_serp_dict("serp1", "Navy Merino Crewneck Sweater", "nordstrom.com", "https://nordstrom.com/x")]

    need = _spec(query="navy merino crewneck sweater", gender="men")
    return asyncio.run(build_feed([need], "raw_serpapi", search_fn=fake_search, with_taste=False, diagnostics=True))


def test_per_need_diag_omits_shopify_local_when_flag_off(monkeypatch):
    res = _run_build_feed(monkeypatch, False, [])
    assert all("shopify_local" not in row for row in res["per_need"])  # byte-identical per_need when OFF


def test_per_need_diag_carries_shopify_local_when_flag_on(monkeypatch):
    local = _serp_dict(
        "shopify_stussy_1", "Stüssy Merino Crewneck Sweater", "Stüssy", "https://www.stussy.com/products/x"
    )
    res = _run_build_feed(monkeypatch, True, [local])
    rows = [row for row in res["per_need"] if "shopify_local" in row]
    assert rows, "per_need row should carry shopify_local when the flag ran"
    counter = rows[0]["shopify_local"]
    assert counter["injected"] >= 1 and counter["survived"] >= 1


# --- sync exit-code threshold (CD board id 10) ---------------------------------------------


def test_sync_exit_code_threshold():
    from scripts.sync_shopify_products import _exit_code

    assert _exit_code(0, 6572) == 0  # all good
    assert _exit_code(1, 5000) == 0  # one transient brand failure — tolerated
    assert _exit_code(2, 5000) == 0  # two — still tolerated
    assert _exit_code(3, 5000) == 1  # three of eight is systemic → red X
    assert _exit_code(0, 0) == 1  # nothing synced (DB unreachable) → red X
    assert _exit_code(1, 0) == 1  # nothing synced dominates


# --- fetch retry / throttle handling (datacenter-IP 429/5xx) --------------------------------


class _FakeResp:
    def __init__(self, status, payload=None, retry_after=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = {"Retry-After": retry_after} if retry_after else {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return self._payload


def test_retry_after_honors_header_and_caps():
    from scripts.sync_shopify_products import _retry_after

    assert _retry_after(_FakeResp(429, retry_after="5"), 2.0) == 5.0  # server header wins
    assert _retry_after(_FakeResp(429), 2.0) == 2.0  # no header → fallback
    assert _retry_after(_FakeResp(429, retry_after="999"), 2.0) == 30.0  # capped at _MAX_BACKOFF_SEC


def test_get_json_retries_on_429_then_succeeds(monkeypatch):
    from scripts import sync_shopify_products as s

    seq = [_FakeResp(429, retry_after="1"), _FakeResp(503), _FakeResp(200, {"products": [{"id": 1}]})]
    calls = {"n": 0}

    def fake_get(url, params=None, timeout=None, headers=None):
        calls["n"] += 1
        assert "Mozilla" in headers["User-Agent"]  # browser UA, not the bot UA
        return seq[calls["n"] - 1]

    monkeypatch.setattr(s.requests, "get", fake_get)
    monkeypatch.setattr(s.time, "sleep", lambda *_: None)
    assert s._get_json("https://x/products.json", {}) == {"products": [{"id": 1}]}
    assert calls["n"] == 3  # 429, 503, then 200


def test_get_json_raises_after_exhausting_retries(monkeypatch):
    import requests

    from scripts import sync_shopify_products as s

    monkeypatch.setattr(s.requests, "get", lambda *a, **k: _FakeResp(503))
    monkeypatch.setattr(s.time, "sleep", lambda *_: None)
    with pytest.raises(requests.HTTPError):
        s._get_json("https://x/products.json", {})


# --- query filters (guarded DB integration) ------------------------------------------------

_TEST_STORE = "https://unit-test.example.invalid"


@pytest.fixture
def local_db():
    """Yield a ClosetDatabase with the local_products table present and a clean test store,
    or skip if no DB is reachable."""
    try:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
        migration = (Path(__file__).parent.parent / "migrations" / "054_add_local_products.sql").read_text()
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute(migration)  # idempotent (IF NOT EXISTS)
            cur.execute("DELETE FROM local_products WHERE store_url = %s", (_TEST_STORE,))
    except Exception as e:
        pytest.skip(f"no DB for local_products integration test: {e}")
    yield db
    with db.get_connection() as conn:
        conn.cursor().execute("DELETE FROM local_products WHERE store_url = %s", (_TEST_STORE,))


def _insert(
    cur, run_ts, *, shopify_id, category="sweater", gender="men", colors=("navy",), price_cents=15000, available=True
):
    cur.execute(
        "INSERT INTO local_products (shopify_id, store_url, brand, title, canonical_category, "
        "colors, gender, price_cents, product_url, available, synced_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (shopify_id, store_url) DO UPDATE SET synced_at = EXCLUDED.synced_at, "
        "available = EXCLUDED.available",
        (
            shopify_id,
            _TEST_STORE,
            "Stüssy",
            f"Navy Knit {shopify_id}",  # distinct titles → distinct products (not colorways) for dedup
            category,
            list(colors),
            gender,
            price_cents,
            f"{_TEST_STORE}/products/{shopify_id}",
            available,
            run_ts,
        ),
    )


def test_query_filters_category_gender_price_color(local_db):
    from datetime import datetime, timezone

    from services.shopify.query import query_local_products

    now = datetime.now(timezone.utc)
    with local_db.get_connection() as conn:
        cur = conn.cursor()
        _insert(cur, now, shopify_id=1, category="sweater", gender="men", colors=("navy",), price_cents=15000)
        _insert(cur, now, shopify_id=2, category="jacket", gender="men", colors=("navy",), price_cents=15000)
        _insert(cur, now, shopify_id=3, category="sweater", gender="women", colors=("navy",), price_cents=15000)
        _insert(cur, now, shopify_id=4, category="sweater", gender="men", colors=("olive",), price_cents=15000)
        _insert(cur, now, shopify_id=5, category="sweater", gender="men", colors=("navy",), price_cents=90000)

    # High limit so real local_products rows (this points at a shared DB in dev) can't push the
    # test rows past the LIMIT; the _TEST_STORE filter then isolates our fixtures.
    def test_rows(spec):
        return {
            r["product_url"].rsplit("/", 1)[1]
            for r in query_local_products(spec, gender="men", max_price=500, limit=100000)
            if _TEST_STORE.split("//")[1] in r["product_url"]
        }

    # category=sweater + men + <= $500: excludes jacket(2), women(3), over-budget(5)
    assert test_rows(_spec(query="navy sweater", gender="men")) == {"1", "4"}  # any color, in budget
    # explicit color=navy also drops the olive one (4)
    assert test_rows(_spec(query="navy sweater", color="navy", gender="men")) == {"1"}


def test_query_returns_empty_without_garment(local_db):
    from services.shopify.query import query_local_products

    # a query with no garment noun -> no category to match -> []
    assert query_local_products(_spec(query="something nice", gender="men"), gender="men") == []


def test_upsert_idempotent_and_stale_mark(local_db):
    from datetime import datetime, timedelta, timezone

    from scripts.sync_shopify_products import _mark_stale_unavailable, _upsert_rows

    brand = STUSSY
    row = normalize_product(_product(id=777, title="Merino Crewneck"), brand)
    row["store_url"] = _TEST_STORE
    row["product_url"] = f"{_TEST_STORE}/products/x"

    run1 = datetime.now(timezone.utc)
    with local_db.get_connection() as conn:
        cur = conn.cursor()
        _upsert_rows(cur, [row], run1)
        _upsert_rows(cur, [row], run1)  # idempotent — same (shopify_id, store_url)
        cur.execute("SELECT COUNT(*) AS n FROM local_products WHERE store_url = %s", (_TEST_STORE,))
        assert cur.fetchone()["n"] == 1

    # a later run that doesn't touch this row marks it unavailable
    run2 = run1 + timedelta(seconds=5)
    with local_db.get_connection() as conn:
        cur = conn.cursor()
        marked = _mark_stale_unavailable(cur, type(brand)(brand.key, brand.canonical_brand, _TEST_STORE), run2)
        assert marked == 1
        cur.execute("SELECT available FROM local_products WHERE store_url = %s", (_TEST_STORE,))
        assert cur.fetchone()["available"] is False


# --- CD board id 43 (fork A): taste-lane gate on local injection --------------
def _spec_taste(taste_identity: str, gender: str = "men") -> ProductSpec:
    return ProductSpec(
        spec_id="s0_sweater",
        query="merino crewneck sweater",
        intent="open",
        user_context={"gender": gender, "taste_identity": taste_identity},
    )


def _row(brand: str) -> dict:
    return {"brand": brand, "title": f"{brand} Sweater", "shopify_id": 1, "price_cents": 9000}


def test_lane_gate_off_is_passthrough(monkeypatch):
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", False)
    rows = [_row("Taylor Stitch"), _row("Noah")]
    assert _lane_gate(rows, _spec_taste("techwear dark futuristic")) == rows  # untouched, even off-lane


def test_lane_gate_keeps_on_lane_brand(monkeypatch):
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    # Taylor Stitch taste_directions include workwear -> a workwear persona keeps it.
    kept = _lane_gate([_row("Taylor Stitch")], _spec_taste("workwear utilitarian rugged"))
    assert [r["brand"] for r in kept] == ["Taylor Stitch"]


def test_lane_gate_drops_off_lane_brand(monkeypatch):
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    # Noah is streetwear/creative; a strictly minimalist persona shares no tag -> dropped.
    assert _lane_gate([_row("Noah")], _spec_taste("minimalist")) == []


def test_lane_gate_unresolved_taste_zeroes_local(monkeypatch):
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    # "techwear" resolves to NO graph tag -> no confirmable lane -> inject nothing (the Kai case).
    assert _lane_gate([_row("Taylor Stitch"), _row("Noah")], _spec_taste("techwear urban ninja")) == []
