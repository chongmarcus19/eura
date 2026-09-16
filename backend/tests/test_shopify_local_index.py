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
    # NO GENDER EVIDENCE -> depends on whether the STORE's default is worth anything.
    #
    # This used to assert "men" for Alex Mill, which is the guess that put four WOMEN'S products
    # on a men's profile in prod (Alex Mill "Jo Shirt In Cotton Poplin" among them). Alex Mill
    # marks gender on 92% of its catalogue and sells womenswear, so an unmarked product is a gap
    # in its data, not a men's product — `distinguishes_gender` says so and the answer is "unknown".
    assert normalize_product(_product(tags=["Jackets"]), ALEX_MILL)["gender"] == "unknown"
    # ...and the default still stands where it is the ONLY signal. Stan Ray marks nothing and
    # sells no womenswear, so distrusting its default would empty a 387-row menswear catalogue to
    # fix a leak it does not have.
    assert normalize_product(_product(tags=["Jackets"]), BRANDS_BY_KEY["stan_ray"])["gender"] == "men"
    assert normalize_product(_product(tags=["Tees"]), BRANDS_BY_KEY["sporty_and_rich"])["gender"] == "unisex"


def test_gender_tag_evidence_is_not_fooled_by_containment():
    """`men` is a substring of `women` and `male` is a substring of `female`.

    The tags stores actually write are compound — `womens-wovens`, `Womens_SP23`, `All Women's`,
    `feed-gender-female` — and none of them reaches `normalize_gender`, which is an exact-match
    lookup. Broadening it to a plain substring test genders every one of those as MENSWEAR, which
    is the defect inverted. Pinned because the naive version is the obvious implementation.
    """
    for tag in ("womens-wovens", "Womens_SP23", "women's_FA24-1", "All Women's", "feed-gender-female"):
        assert normalize_product(_product(tags=[tag]), ALEX_MILL)["gender"] == "women", tag
    for tag in ("mens-shirts-button-up", "men-outerwear-coats-jackets", "menswear"):
        assert normalize_product(_product(tags=[tag]), ALEX_MILL)["gender"] == "men", tag
    # A women tag anywhere in the list wins, whatever order it arrives in.
    assert normalize_product(_product(tags=["mens-sale", "womens-wovens"]), ALEX_MILL)["gender"] == "women"
    assert normalize_product(_product(tags=["womens-wovens", "mens-sale"]), ALEX_MILL)["gender"] == "women"


def test_size_tags_do_not_set_gender():
    """A bare "M" tag is a SIZE. `normalize_gender` used to canonicalize "m"->men and "f"->women,
    so one brand tagging sizes S/M/L would have re-gendered its whole catalogue silently. No live
    row hits this today, which is exactly why it would have gone unnoticed."""
    assert normalize_product(_product(tags=["S", "M", "L"]), BRANDS_BY_KEY["stan_ray"])["gender"] == "men"
    assert normalize_product(_product(tags=["F"]), BRANDS_BY_KEY["stan_ray"])["gender"] == "men"


def test_colors_are_tokenized_from_every_source():
    """`_canon_color` is an EXACT membership test, so a multi-word colourway handed to it whole
    matches nothing. Only the TITLE source used to split on whitespace, and Shopify colourway
    option values are overwhelmingly multi-word — which is how 3,911 of 12,416 men/unisex rows
    ended up with an empty `colors` array and the `colors &&` predicate could only see two thirds
    of the catalogue."""
    # (3) variant options — the biggest hole. "Vintage Black" is a real colourway shape.
    row = normalize_product(
        _product(title="The Aurora", tags=[], options=[{"name": "Color", "values": ["Vintage Black"]}]),
        STUSSY,
    )
    assert "black" in row["colors"]
    # Hyphens split as well as spaces: `off-white` was dropped by a vocabulary containing `white`.
    row = normalize_product(
        _product(title="The Aurora", tags=[], options=[{"name": "Colour", "values": ["Off-White"]}]),
        STUSSY,
    )
    assert "white" in row["colors"]
    # (1) a COLOUR-KEYED tag is tokenized, in any of the shapes stores write.
    for tag in ("color-black", "primary color: black", "colour group: black", "colour title : black"):
        row = normalize_product(_product(title="The Aurora", tags=[tag], options=[]), STUSSY)
        assert "black" in row["colors"], tag
    # ...and nothing is guessed. Neither word of "Sea Salt" is a menswear colour.
    row = normalize_product(
        _product(title="The Aurora", tags=[], options=[{"name": "Color", "values": ["Sea Salt"]}]), STUSSY
    )
    assert row["colors"] == []


def test_unkeyed_tags_are_not_tokenized_for_colour():
    """A tag that merely CONTAINS a colour word is not a statement about this product's colour.

    Measured on the live index, tokenizing every tag reads a colour off 2,762 distinct tag/colour
    pairs, and the loudest are promo furniture or another product's colourway: `green friday fw24`
    on a BLUE STRIPED shirt (130 rows), `bf21:women-belt-black` on "Fancy | Burgundy" (109),
    `related:...-leather-belt-black` on a brandy oxford, `stone island` from a BRAND NAME (55).
    """
    for tag in ("green friday fw24", "black-friday-cyber-monday", "bf21:w-boot-brown", "stone island"):
        row = normalize_product(_product(title="The Aurora", tags=[tag], options=[]), STUSSY)
        assert row["colors"] == [], f"{tag!r} leaked a colour: {row['colors']}"
    # A BARE colour tag still counts — that is the whole-string path, and it is unchanged.
    row = normalize_product(_product(title="The Aurora", tags=["Olive"], options=[]), STUSSY)
    assert row["colors"] == ["olive"]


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


def test_real_footwear_product_type_overrides_knit_title_and_gloves_are_dropped():
    from services.shopify.normalize import _resolve_category

    assert _resolve_category("The Royale Knit 2.0 - Navy", "Men's Shoes") == "shoe"
    assert _resolve_category("The Paros Penny Loafer - Navy", "Men's Shoes") == "loafer"
    assert normalize_product(_product(title="WATCH GLOVES", product_type="HATS/GLOVES/SCARVES - U"), STUSSY) is None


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

    def fake_query(spec, *, gender=None, max_price=None, limit=None, trace=None):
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
        assert classify_source(brand.canonical_brand, product_url) == "unclassified", brand.key
        # the bare domain is also not on any junk/resale/marketplace tier
        assert classify_source(brand.domain, product_url) == "unclassified", brand.key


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
    serp_row = {"product_id": "serp1", "title": "Some Sweater", "source": "huckberry.com"}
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
    serp = _serp_shaped("serp1", "Taylor Stitch", "huckberry.com", "https://huckberry.com/x", "Merino Crewneck Sweater")
    assert _run_merge(monkeypatch, local, serp, "gen_x_0")[0].startswith("shopify_")  # even -> local leads
    # odd need-index -> serp leads -> the tied in-graph SerpAPI item takes rank 0 instead
    assert not _run_merge(monkeypatch, local, serp, "gen_x_1")[0].startswith("shopify_")


def test_phase2_offgraph_local_still_sinks(monkeypatch):
    # off-graph local must NOT win even when it LEADS — not_in_graph sinks it below the in-graph
    # SerpAPI item. Merge order changes only the tiebreak, not the sort key.
    #
    # The brand here is SYNTHETIC on purpose (R3 Pass G). This test used to use Alex Mill as its
    # off-graph example, and then Alex Mill was authored into the graph — so a founder data edit
    # turned a behavioural test red without the behaviour changing at all. A test whose SUBJECT is
    # "a brand the graph does not know" must not name a real brand, because every real brand is one
    # authoring decision away from invalidating it.
    local = _serp_shaped(
        "shopify_am_1",
        "Nonesuch Supply Co",
        "Nonesuch Supply Co",
        "https://nonesuchsupply.example/p",
        "The Merino Crewneck",
    )
    serp = _serp_shaped("serp1", "Taylor Stitch", "huckberry.com", "https://huckberry.com/x", "Merino Crewneck Sweater")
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
        return [_serp_dict("serp1", "Navy Merino Crewneck Sweater", "huckberry.com", "https://huckberry.com/x")]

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
    cur,
    run_ts,
    *,
    shopify_id,
    category="sweater",
    gender="men",
    colors=("navy",),
    price_cents=15000,
    available=True,
    title=None,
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
            title or f"Navy Knit {shopify_id}",  # distinct titles → distinct products for dedup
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


# R4 Pass C. A taste string measured to resolve to NO graph tag, shared by every test below that
# needs the UNRESOLVED-lane branch. It is a constant with a guard rather than a literal per test
# because `techwear` — the previous choice — stopped being unresolved the moment C3 authored its
# alias, and three tests here silently became matched-branch tests. The guard fails loudly the next
# time the vocabulary grows into this fixture, instead of letting the coverage evaporate again.
_UNRESOLVED_TASTE = "cottagecore y2k balletcore"


def test_the_unresolved_fixture_is_actually_unresolved():
    """If this fails, `_UNRESOLVED_TASTE` now resolves and every test using it is testing the wrong
    branch. Re-point it at a term that still resolves to nothing — do not delete this guard."""
    from services.mart.harness.brand_gate import _parse_taste

    assert _parse_taste(_UNRESOLVED_TASTE) == set()


def _row(brand: str) -> dict:
    return {"brand": brand, "title": f"{brand} Sweater", "shopify_id": 1, "price_cents": 9000}


def test_lane_gate_off_is_passthrough(monkeypatch):
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", False)
    rows = [_row("Taylor Stitch"), _row("Noah")]
    assert _lane_gate(rows, _spec_taste(_UNRESOLVED_TASTE)) == rows  # untouched, even off-lane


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


def test_lane_gate_unresolved_taste_degrades_to_unrestricted(monkeypatch):
    """THE KAI PIN (R3 Pass D, Constraint 3).

    This test used to assert the opposite — that an unresolved lane injects NOTHING — and that
    assertion was P-D1: Richard's taste resolves to no graph tag, so the gate discarded 545
    matching rows on every need for a full round. Inverted rather than deleted, because the
    intent it encoded (an unresolved lane is a real state that must be handled deliberately)
    survives; only the correct answer changed.

    An unresolved lane is the case where no amount of resolution creates supply, so failing OPEN
    costs nothing and failing closed costs everything. Every brand here is founder-vouched, so
    unfiltered local supply still beats the mass-retail open web beside it.

    FIXTURE RE-POINTED (R4 Pass C). This was written on kai's "techwear" string as THE unresolved
    lane; C3 authored the `techwear` alias, so that string now resolves via tier 2 and the test
    stopped exercising the unresolved branch. Third instance of this staleness class in two rounds —
    hence `_UNRESOLVED_TASTE` and its guard below, so the next vocabulary row fails loudly here.
    """
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    rows = [_row("Taylor Stitch"), _row("Noah")]
    trace: dict = {}
    kept = _lane_gate(rows, _spec_taste(_UNRESOLVED_TASTE), trace=trace)

    assert kept == rows  # no lane restriction — NOT []
    assert trace["tier"] == "none"
    assert trace["lane_unresolved"] is True
    assert trace.get("lane_gated", 0) == 0  # nothing was gated, so the counter must not claim it


# ---------------------------------------------------------------------------
# R3 Pass D (P-D2) — the instrument. These pin the DISTINCTIONS, not the counts:
# `injected: 0` had three causes and rendered as one silent zero for a full round.
# ---------------------------------------------------------------------------


def test_trace_separates_an_unresolved_lane_from_an_empty_index(monkeypatch):
    """The distinction that survives P-D1. Before the fix an unresolved lane DISCARDED every
    matching row and read identically to an empty index; now it falls through instead. The
    counter still has to tell the two apart — `lane_unresolved` marks the fallback, and it fires
    only when rows actually existed to fall through with."""
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    rows = [_row("Taylor Stitch"), _row("Noah")]
    unresolved: dict = {}
    assert _lane_gate(rows, _spec_taste(_UNRESOLVED_TASTE), trace=unresolved) == rows
    assert unresolved["lane_unresolved"] is True
    assert unresolved.get("lane_gated", 0) == 0  # fell through — nothing was gated
    assert unresolved["tier"] == "none"

    # An index that genuinely had nothing: also [], and NOT flagged — there was nothing to lose.
    empty: dict = {}
    assert _lane_gate([], _spec_taste(_UNRESOLVED_TASTE), trace=empty) == []
    assert empty.get("lane_unresolved") is None


def test_trace_records_which_tier_opened_the_gate(monkeypatch):
    """CD review M1: tier is recorded, not inferred. Today `parse_taste` is the only resolver —
    a drop reading 100% parse_taste IS the finding, so it has to be visible."""
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    t: dict = {}
    _lane_gate([_row("Taylor Stitch")], _spec_taste("workwear rugged"), trace=t)
    assert t["tier"] == "parse_taste"

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", False)
    off: dict = {}
    _lane_gate([_row("Noah")], _spec_taste("minimalist"), trace=off)
    assert off["tier"] == "off"


def test_trace_keeps_the_weaker_tier_across_a_requery(monkeypatch):
    """The engine's fallbacks call the wrapped search_fn a second time for one need. A need that
    resolved once and fell through once is reported at the weaker tier — the weaker one is the
    finding, and last-write-wins would hide it half the time."""
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    t: dict = {}
    # Call 1 resolves via tier 2 and gates Noah off a workwear lane; call 2 resolves nothing.
    _lane_gate([_row("Taylor Stitch"), _row("Noah")], _spec_taste("workwear"), trace=t)
    _lane_gate([_row("Taylor Stitch")], _spec_taste(_UNRESOLVED_TASTE), trace=t)
    assert t["tier"] == "none"  # the weaker of the two, not the last one written
    assert t["lane_gated"] == 1  # accumulated from call 1, not overwritten by call 2's zero


def test_swallowed_injection_error_is_recorded_not_silent(monkeypatch):
    """The fail-safe stays — local must never break search — but a swallowed error must not look
    like an empty index. This handler catches programming errors too: it caught a signature
    mismatch while P-D2 was being written and turned it into a clean-looking `injected: 0`."""
    import services.shopify.query as q
    from services.shopify.feed_hook import augment_search_fn

    def boom(spec, **kw):
        raise RuntimeError("index unreachable")

    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", True)
    monkeypatch.setattr(q, "query_local_products", boom)
    counters: dict = {}
    aug = augment_search_fn(lambda *a, **k: [], _spec(), counters=counters)
    assert aug("q", None, 10, 0) == []  # search still works
    assert counters["shopify_local"]["error"] == "RuntimeError"
    assert counters["shopify_local"]["injected"] == 0


def test_rollup_renders_a_measured_zero_and_stays_absent_when_never_computed():
    """Presence is the computed/not-computed signal (the C1 contract). A flag-OFF drop must
    render nothing rather than a fabricated zero; a flag-ON drop that injected nothing must
    render `injected 0` — that zero is the entire Pass D finding."""
    from mart_mcp.server import _short_line
    from services.mart.harness.feed import _local_rollup

    rows = [
        {
            "shopify_local": {
                "injected": 0,
                "survived": 0,
                "matched": 12,
                "lane_gated": 12,
                "lane_unresolved": True,
                "tier": "none",
            }
        },
        {"shopify_local": {"injected": 0, "survived": 0, "matched": 0, "lane_gated": 0, "tier": "none"}},
    ]
    roll = _local_rollup(rows)
    assert roll == {
        "injected": 0,
        "survived": 0,
        "matched": 12,
        "lane_gated": 12,
        # RENAMED from `lane_zeroed` with P-D1: the gate can no longer zero a lane, so a counter
        # named for zeroing would describe a behaviour the code cannot perform.
        "lane_unresolved": 1,
        "no_garment_key": 0,
        "needs": 2,
        "tiers": {"none": 2},
    }

    html = _short_line({"standalone_meta": {"shopify_local": roll}})
    assert "injected 0" in html  # the measured zero renders
    assert "lane-unresolved 1 of 2" in html
    assert "tier {none 2}" in html
    assert "class='short'" in html  # own CSS class on the summary line, not diag

    # Never computed (flag off) -> the key is absent -> nothing rendered, no invented zero.
    assert "local {" not in _short_line({"standalone_meta": {}})


def test_report_instrument_never_touches_the_card_or_meta_opening_tags():
    """`_parse_report` splits on the literal card div and regexes the meta div. An attribute on
    either opening tag silently breaks every report already on disk."""
    from mart_mcp.server import _short_line
    from services.mart.harness.feed import _local_rollup

    html = _short_line(
        {
            "standalone_meta": {
                "shopify_local": _local_rollup(
                    [
                        {
                            "shopify_local": {
                                "injected": 1,
                                "survived": 1,
                                "matched": 4,
                                "lane_gated": 3,
                                "tier": "parse_taste",
                            }
                        }
                    ]
                )
            }
        }
    )
    assert "<div class='card'" not in html
    assert "<div class='meta'" not in html


# ---------------------------------------------------------------------------
# R3 Pass D (P-D1) — the three pins. Each tests a DIFFERENT thing and they are
# not interchangeable; see CD board id 10 / DESIGN_LOG entry 3.
# ---------------------------------------------------------------------------


def _spec_tags(tags, conf=0.7, taste="intentional simplicity - taste without announcement"):
    """A spec carrying PRE-RESOLVED tags — the tier-1 input, which no harness persona could
    carry before CD review B2 (need_generator built user_context as three fixed keys)."""
    spec = _spec_taste(taste)
    spec.user_context["resolved_taste_tags"] = list(tags)
    spec.user_context["tag_confidence"] = conf
    return spec


def test_forward_pin_resolution_works_on_a_user_language_taste(monkeypatch):
    """THE FORWARD PIN (Jules). A taste written the way a person actually talks, on a lane the
    index serves well. `_parse_taste` cannot bridge it; pre-resolved tags can.

    Tier 1 execution is ASSERTED, not inferred from a good-looking feed — without that this
    would silently be a second Kai pin, which is the hole CD caught in review (B2).
    """
    from services.mart.harness.brand_gate import _parse_taste
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    anchor = "intentional simplicity - taste without announcement"
    assert _parse_taste(anchor) == set()  # the gap this pin exists for

    rows = [_row("Taylor Stitch"), _row("Noah")]  # TS is classic/creative/outdoor/prep; Noah streetwear
    trace: dict = {}
    kept = _lane_gate(rows, _spec_tags(["minimalist", "workwear", "casual-default"], taste=anchor), trace=trace)

    assert trace["tier"] == "tags"  # TIER 1 FIRED — the assertion the pin exists for
    assert [r["brand"] for r in kept] == ["Taylor Stitch"]  # a real lane decision, not a pass-through


def test_regression_pin_richard_no_longer_loses_a_stocked_lane(monkeypatch):
    """THE REGRESSION PIN (Richard). The observed failure: a vocabulary miss on a lane the index
    serves well — measured gate-OFF, his chino need returns Drake's x3 under ceiling. He resolves
    to nothing, so he lands on the Constraint 3 fallback and keeps his supply."""
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    richard = "refined casual, quality-first, investment dressing, elevated basics, premium fabrics"
    rows = [_row("Drake's"), _row("Sunspel"), _row("Taylor Stitch")]
    trace: dict = {}

    assert _lane_gate(rows, _spec_taste(richard), trace=trace) == rows  # was [] — this is P-D1
    # The OUTCOME above is the pin and it still holds: Richard keeps his whole stocked lane.
    #
    # The MECHANISM moved. This asserted tier == "none", i.e. he kept his supply by falling through
    # to the Constraint 3 fallback after resolving nothing — the vocabulary miss was the premise.
    # R4 Pass B taught the gate to hear the positive lane ("refined casual", "elevated basics"), so
    # he now resolves through parse_taste and keeps the same rows for a better reason. Pinning
    # "none" would re-assert the vocabulary miss as if it were the desired state.
    assert trace["tier"] == "parse_taste"


def test_tier_2_still_resolves_so_the_existing_roster_is_unmoved(monkeypatch):
    """Tier 2 is scaffolding held for byte-identical comparability with Phase 1 / Pass B / Pass C
    RUN 2. A persona carrying no tags must take it and behave exactly as before."""
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    trace: dict = {}
    kept = _lane_gate([_row("Noah"), _row("Drake's")], _spec_taste("streetwear, baggy fits"), trace=trace)
    assert trace["tier"] == "parse_taste"
    assert [r["brand"] for r in kept] == ["Noah"]


def test_low_confidence_tags_fall_through_rather_than_steer(monkeypatch):
    """`tag_confidence` below the floor is treated as no resolution. A thin resolution must not
    narrow supply on evidence too weak to trust — the floor is PROVISIONAL (CD review M2) and is
    instrumented on the trace so it can be set from data."""
    from services.shopify.query import TAG_CONFIDENCE_FLOOR, _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    rows = [_row("Noah"), _row("Drake's")]
    trace: dict = {}
    kept = _lane_gate(rows, _spec_tags(["minimalist"], conf=TAG_CONFIDENCE_FLOOR - 0.1, taste="zzz"), trace=trace)
    assert kept == rows
    assert trace["tier"] == "none"


def test_out_of_vocabulary_tags_never_steer_the_gate(monkeypatch):
    """The gate re-validates against the graph vocabulary even though the writer already did:
    this dict also arrives from the harness and the REST door, not only from a validated row.
    An invented tag matches no brand, so admitting one would silently zero the lane."""
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    rows = [_row("Noah"), _row("Drake's")]
    trace: dict = {}
    # BOARD 84: was ["techwear", "gorpcore"]. `gorpcore` became a first-class taste direction in the
    # board-73 expansion, so it is no longer out-of-vocabulary and this fixture was half-testing the
    # opposite branch. Re-pointed at terms that are genuinely invented; `techwear` stays because it
    # is an ALIAS and not a token, which is exactly the distinction the gate re-validates.
    assert _lane_gate(rows, _spec_tags(["techwear", "cottagecore"], taste="zzz"), trace=trace) == rows
    assert trace["tier"] == "none"  # not "tags" — nothing survived validation


def test_any_of_union_admits_both_lanes(monkeypatch):
    """Constraint 1: tags are a UNION and the gate opens on ANY of them. A user who likes quiet
    tailoring AND wants streetwear pieces gets both; requiring all would box them into one."""
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    rows = [_row("Noah"), _row("Drake's")]  # streetwear/creative vs classic/prep
    kept = _lane_gate(rows, _spec_tags(["streetwear", "classic"], taste="zzz"))
    assert {r["brand"] for r in kept} == {"Noah", "Drake's"}


def test_persona_profile_carries_tags_only_when_declared():
    """B2's harness half. A tag-less persona's profile dict must be unchanged DOWN TO ITS KEYS —
    `_session_key` hashes it, so a new key on every persona would land every existing run on a
    different session and move every prior measurement."""
    from services.mart.harness.personas import get_persona

    assert set(get_persona("dev").profile()) == {"gender", "taste_identity", "preferences", "rejections", "owns"}
    jules = get_persona("jules").profile()
    assert jules["resolved_taste_tags"] == ["minimalist", "workwear", "casual-default"]
    assert jules["tag_confidence"] == 0.7
    # The founder-authored string, verbatim (CD board id 12) — this assertion is the guard.
    assert jules["taste_identity"] == "intentional simplicity - taste without announcement"


# ---------------------------------------------------------------------------
# R3 Pass D — P-D6 (fail-closed cache) and P-D5 (requery suppression).
# ---------------------------------------------------------------------------


def test_brand_taste_map_does_not_cache_an_empty_map_on_failure(monkeypatch):
    """P-D6. A graph unreadable for one moment at process start must not drop 100% of local rows
    for the LIFETIME of the process — a transient failure becoming a permanent one, and
    indistinguishable from an honest lane miss."""
    import services.shopify.query as q

    monkeypatch.setattr(q, "_BRAND_TASTE_MAP", None)
    calls = {"n": 0}

    def _boom():
        calls["n"] += 1
        raise RuntimeError("graph unreadable")

    monkeypatch.setattr("services.fashion.brand_graph.get_brand_graph", _boom)
    assert q._brand_taste_map() == {}
    assert q._BRAND_TASTE_MAP is None  # NOT cached — the whole point
    assert q._brand_taste_map() == {}
    assert calls["n"] == 2  # it retried rather than serving a poisoned cache


def test_is_local_product_is_the_single_provenance_definition():
    """P-D5. Two hand-written prefix tests are how a producer and a consumer drift apart; the
    mismatch then reads as 'no local rows' rather than as an error (cf. 02ae1b77)."""
    from services.shopify.feed_hook import is_local_product

    assert is_local_product({"product_id": "shopify_taylor_stitch_123"})
    assert not is_local_product({"product_id": "serp_abc"})
    assert not is_local_product({})

    class _P:
        product_id = "shopify_noah_9"

    assert is_local_product(_P())


def test_local_rows_do_not_suppress_the_empty_gate_requery(monkeypatch):
    """P-D5. The threshold asks 'did the VOUCHED-BRAND query come back thin'. Local rows are not
    an answer — they were never searched for. Counting them let a zero-result gated SerpAPI call
    look non-empty, suppressing the open-web fallback and stranding the need on <=4 local
    candidates: the pool-depth cliff Pass C named as the real fill ceiling."""
    import services.shopify.query as q
    from services.mart.harness.engine import run_spec_through_engine

    monkeypatch.setattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", True)
    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", False)
    local_row = {
        "shopify_id": 1,
        "brand": "Taylor Stitch",
        "title": "The Democratic Chino",
        "price_cents": 12000,
        "colors": [],
        "product_url": "https://taylorstitch.com/p",
        "currency": "USD",
    }
    monkeypatch.setattr(q, "query_local_products", lambda spec, **kw: [row_to_feed_dict(local_row)])

    queries: list = []

    def _search(query, brands, max_results, offset=0, *, max_price=None, **kw):
        queries.append(brands)
        return [] if brands else [_raw_serp(i) for i in range(5)]  # gated call empty, open web full

    def _raw_serp(i):
        return {
            "product_id": f"serp_{i}",
            "title": f"Chino {i}",
            "brand": "Bonobos",
            "price": "$90.00",
            "source": "Bonobos",
            "product_url": "https://bonobos.com/p",
            "image_url": "",
            "extensions": [],
        }

    spec = _spec(query="mens chinos")
    spec.user_context["mart_signals"] = {}
    from services.shopify.feed_hook import augment_search_fn

    run_spec_through_engine(spec, "brand_gate_filtered_sourced", augment_search_fn(_search, spec))

    # The gated call returned zero SERPAPI rows, so the open-web fallback MUST have fired even
    # though a local row was sitting in the merged pool.
    assert None in queries, f"open-web requery never fired; calls={queries}"


def test_report_names_which_tags_resolved_not_merely_that_some_did(monkeypatch):
    """CD board id 14. `tier {tags 7}` is the complete visible output of a fix whose premise is
    that the model picks the RIGHT tags — so the report could show the resolver ran and not
    whether it ran correctly. An instrument that cannot show the resolution cannot certify the
    resolver."""
    from mart_mcp.server import _short_line
    from services.mart.harness.feed import _local_rollup
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    trace: dict = {}
    _lane_gate([_row("Taylor Stitch")], _spec_tags(["minimalist", "workwear"]), trace=trace)
    assert trace["tags"] == ["minimalist", "workwear"]  # recorded at the resolver

    html = _short_line({"standalone_meta": {"shopify_local": _local_rollup([{"shopify_local": trace}])}})
    assert "tags {minimalist, workwear} @ 0.70" in html  # ...and named on the report
    assert "class='short'" in html
    assert "<div class='card'" not in html and "<div class='meta'" not in html


def test_tags_are_absent_not_empty_when_tier_1_did_not_resolve(monkeypatch):
    """Presence is the computed signal. A tier-2 drop must render no `tags {}` — an empty list
    would read as 'resolved to nothing', which is a different fact from 'never resolved'."""
    from mart_mcp.server import _short_line
    from services.mart.harness.feed import _local_rollup
    from services.shopify.query import _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    trace: dict = {}
    _lane_gate([_row("Noah")], _spec_taste("streetwear"), trace=trace)
    roll = _local_rollup([{"shopify_local": trace}])
    assert "tags" not in roll
    assert "tags {" not in _short_line({"standalone_meta": {"shopify_local": roll}})


def test_a_need_with_no_garment_noun_reads_not_run_not_a_fourth_tier():
    """Richard's `unknown 1` (CD board id 14). The gate never ran for that need —
    `query_local_products` returns before it when the query names no garment — so it is not a
    resolution state. It is already counted as `no_garment_key`, which now also renders."""
    from mart_mcp.server import _short_line
    from services.mart.harness.feed import _local_rollup

    rows = [
        {"shopify_local": {"injected": 0, "no_garment_key": 1}},  # never reached the gate
        {"shopify_local": {"injected": 3, "tier": "none", "lane_unresolved": True, "matched": 9}},
    ]
    roll = _local_rollup(rows)
    assert roll["tiers"] == {"not_run": 1, "none": 1}
    assert roll["no_garment_key"] == 1
    html = _short_line({"standalone_meta": {"shopify_local": roll}})
    assert "no-garment-key 1" in html
    assert "not_run 1" in html
    assert "unknown" not in html


def test_below_floor_tags_render_as_not_used(monkeypatch):
    """A near-miss resolution is worth seeing, but `tags {...}` beside `tier {none}` reads as
    though the tags steered the gate. They did not."""
    from mart_mcp.server import _short_line
    from services.mart.harness.feed import _local_rollup
    from services.shopify.query import TAG_CONFIDENCE_FLOOR, _lane_gate

    monkeypatch.setattr(config, "SHOPIFY_LANE_GATE_ENABLED", True)
    trace: dict = {}
    _lane_gate([_row("Noah")], _spec_tags(["minimalist"], conf=TAG_CONFIDENCE_FLOOR - 0.2, taste="zzz"), trace=trace)
    html = _short_line({"standalone_meta": {"shopify_local": _local_rollup([{"shopify_local": trace}])}})
    assert "tags {minimalist} @ 0.30 (below floor — not used)" in html
    assert "tier {none 1}" in html


# ---------------------------------------------------------------------------
# `title_tokens` — the subtype filter the reference-card path added.
#
# It lives in the SQL and not in the caller because `canonical_category` is a FAMILY: "camp
# collar shirt" and "work shirt" are both `shirt`, and `ORDER BY shopify_id LIMIT 200` then hands
# back an arbitrary slice. A caller cannot rescore rows the query already discarded.
#
# The no-op default is the part that protects the feed and looks paths, so it is asserted too.
# ---------------------------------------------------------------------------


def test_gender_strict_flag_controls_whether_unknown_is_shown(monkeypatch):
    """EURA_GENDER_STRICT is the rollback seam for the ingest change, so it has to actually move
    the predicate. Asserted on the generated SQL rather than on rows: the flag's whole job is to
    decide which genders the query asks for, and a DB fixture would test the data instead.

    Default OFF is the permissive reading — 'unknown' still reaches a men-first profile, which
    reproduces the behaviour every caller had before the ingest change. ON is the strict reading
    that collects the win (605 women's rows out of the men's pool, measured).
    """
    import services.shopify.query as q

    captured: list[str] = []

    class _Cursor:
        def execute(self, sql, params=None):
            captured.append(sql)

        def fetchall(self):
            return []

    class _Conn:
        def cursor(self):
            return _Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _DB:
        def get_connection(self):
            return _Conn()

    monkeypatch.setattr(q, "ClosetDatabase", _DB)
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_GENDER_STRICT", False, raising=False)
    q.query_local_products(_spec(query="shirt", gender="men"), gender="men")
    assert "'unknown'" in captured[-1], "flag OFF must keep unknown-gender rows visible"

    monkeypatch.setattr(cfg, "EURA_GENDER_STRICT", True, raising=False)
    q.query_local_products(_spec(query="shirt", gender="men"), gender="men")
    assert "'unknown'" not in captured[-1], "flag ON must exclude unknown-gender rows"
    assert "gender IN (%s, 'unisex')" in captured[-1]


def test_title_tokens_narrow_to_a_subtype(local_db):
    from datetime import datetime, timezone

    from services.shopify.query import query_local_products

    now = datetime.now(timezone.utc)
    with local_db.get_connection() as conn:
        cur = conn.cursor()
        _insert(cur, now, shopify_id=901, category="shirt", title="Work Shirt Indigo Selvedge")
        _insert(cur, now, shopify_id=902, category="shirt", title="Blue Chambray Camp Collar Shirt")
        _insert(cur, now, shopify_id=903, category="shirt", title="Oxford Button Down Shirt")

    def ids(**kw):
        return {
            r["product_url"].rsplit("/", 1)[1]
            for r in query_local_products(_spec(query="shirt", gender="men"), gender="men", limit=100000, **kw)
            if _TEST_STORE.split("//")[1] in r["product_url"]
        }

    # Absent -> byte-identical to before this parameter existed. This is the contract the feed
    # and looks paths rely on; if it breaks, they silently lose supply.
    assert ids() == {"901", "902", "903"}
    assert ids(title_tokens=None) == {"901", "902", "903"}
    assert ids(title_tokens=[]) == {"901", "902", "903"}

    # Present -> AND-ed across tokens, case-insensitive.
    assert ids(title_tokens=["camp", "collar"]) == {"902"}
    assert ids(title_tokens=["CAMP"]) == {"902"}
    # A subtype the index does not stock returns nothing rather than the wrong garment — the
    # caller is the one that decides to retry wider (services/mart/reference_card.py).
    assert ids(title_tokens=["western"]) == set()
    # Blank/whitespace tokens are ignored rather than matching everything.
    assert ids(title_tokens=["  ", ""]) == {"901", "902", "903"}


def test_title_tokens_match_words_not_substrings(local_db):
    """The prod defect: `ILIKE '%very%'` matched "E-VERY-day Oxford" and carded a white oxford
    shirt under the phrase "very Oxford common room". A substring test cannot tell a word from
    the middle of one, so the predicate is a regex with a LEFT word boundary.

    The left/right asymmetry is pinned here too, because it is the thing a future tightening
    would get wrong: `garment_vocab.subtype_token` returns the SINGULAR ("cargo" for "cargos")
    and catalogue titles are written both ways, so a trailing boundary would silently break the
    subtype narrowing this filter exists for.
    """
    from datetime import datetime, timezone

    from services.shopify.query import query_local_products

    now = datetime.now(timezone.utc)
    with local_db.get_connection() as conn:
        cur = conn.cursor()
        _insert(cur, now, shopify_id=911, category="shirt", title="The Jack in White Everyday Oxford")
        _insert(cur, now, shopify_id=912, category="shirt", title="Very Nice Shirt")
        _insert(cur, now, shopify_id=913, category="pant", title="Stan Ray Cargo Pant")
        _insert(cur, now, shopify_id=914, category="pant", title="Wide Leg CARGOS")

    def ids(category, tokens):
        return {
            r["product_url"].rsplit("/", 1)[1]
            for r in query_local_products(
                _spec(query=category, gender="men"), gender="men", limit=100000, title_tokens=tokens
            )
            if _TEST_STORE.split("//")[1] in r["product_url"]
        }

    # MID-WORD IS NOT A MATCH. "Everyday" contains "very" and must not answer for it.
    assert ids("shirt", ["very"]) == {"912"}
    # PREFIX-OF-A-WORD STILL IS. The singular token has to reach the plural title.
    assert ids("pant", ["cargo"]) == {"913", "914"}


def test_title_tokens_cannot_smuggle_a_like_wildcard(local_db):
    r"""Tokens originate in LLM prose. A stray metacharacter would match everything and silently
    widen the filter to a no-op. `_WORD_RE` already restricts them to letters at the call site;
    this pins the behaviour at the query boundary too.

    THE METACHARACTER CLASS CHANGED WITH THE PREDICATE. Under the old `ILIKE` it was `%` and `_`;
    under `~*` those two are ordinary literals and the dangerous ones are the regex operators —
    `.` and `.*` match anything, `(` and `[` can make the pattern invalid, and `\y` / `(?i)` are
    ARE constructs. The old two are kept (they must stay literal, not become no-ops in reverse)
    and the new class is added, because a test that pins the previous grammar cannot catch an
    escaping miss in the current one."""
    from datetime import datetime, timezone

    from services.shopify.query import query_local_products

    now = datetime.now(timezone.utc)
    with local_db.get_connection() as conn:
        _insert(conn.cursor(), now, shopify_id=904, category="shirt", title="Work Shirt")

    def ours(tokens):
        rows = query_local_products(_spec(query="shirt", gender="men"), gender="men", limit=100000, title_tokens=tokens)
        return [r for r in rows if _TEST_STORE.split("//")[1] in r["product_url"]]

    # Escaped, so both are matched LITERALLY and no seeded title contains either. Without the
    # ESCAPE clause `%` matches every row — a filter meant to NARROW silently becomes a no-op,
    # which is the invisible kind of wrong because it returns more rows rather than fewer.
    assert ours(["%"]) == []
    assert ours(["_"]) == []
    # The regex class. Each must narrow to nothing rather than match every row, and `(a` / `[a`
    # must not raise — an invalid pattern reaching Postgres is an exception, not an empty result.
    for _meta in (".", ".*", "+", "(a", "[a", "\\y", "(?i)a", "^", "$", "a|b"):
        assert ours([_meta]) == [], f"metacharacter {_meta!r} was not escaped"
    # ...and escaping does not break an ordinary token.
    assert len(ours(["Work"])) == 1


# ---------------------------------------------------------------------------
# Gender from the title, when the store tags nothing.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Women's Wool Long Cruiser Coat", "women"),
        ("Women’s Chambray Shirt", "women"),  # typographic apostrophe
        ("Womens 13-oz. Work Jeans", "women"),
        ("Ladies Field Jacket", "women"),
        ("Men's Mackinaw Cruiser", "men"),
        ("Mackinaw Wool Cruiser", "men"),  # unmarked -> brand default
    ],
)
def test_gender_falls_back_to_the_title_before_the_brand_default(title, expected):
    """A store that tags nothing per-product otherwise inherits `brand.default_gender` for its
    ENTIRE catalogue, including the half that is not that gender. Measured on the live index:
    546 of 9,903 men/unisex rows were titled "Women's", almost all Filson and Rowing Blazers."""
    from services.shopify.brand_config import BRANDS_BY_KEY
    from services.shopify.normalize import _extract_gender

    assert _extract_gender({"title": title, "tags": []}, BRANDS_BY_KEY["filson"]) == expected


def test_a_womens_title_now_beats_a_mens_tag():
    """INVERTED ON 2026-08-26, and the measurement is why.

    This asserted that a real tag is better evidence than the merchant's prose. On the live
    19,551-row index, 239 rows are tagged `men` and say "women" in their own title — Rowing
    Blazers ships "Women's Striped Polo Maxi Dress" tagged men, because the store tags its
    whole catalogue one way. A store-wide tag is not a fact about the product.

    The old behaviour is what put a womenswear jean in front of a man (P1-6), and the plan's
    diagnosis pointed at `brand.default_gender` — which is a real weakness but not this one.
    The tag beat the title before the fallback was ever consulted.
    """
    from services.shopify.brand_config import BRANDS_BY_KEY
    from services.shopify.normalize import _extract_gender

    assert _extract_gender({"title": "Womens Coat", "tags": ["mens"]}, BRANDS_BY_KEY["filson"]) == "women"


def test_the_override_runs_one_way_only():
    """A men's title does NOT beat a women tag. The failure that matters is a man shown
    womenswear; the reverse costs a row."""
    from services.shopify.brand_config import BRANDS_BY_KEY
    from services.shopify.normalize import _extract_gender

    assert _extract_gender({"title": "Mens Coat", "tags": ["womens"]}, BRANDS_BY_KEY["filson"]) == "women"


def test_the_title_check_no_longer_requires_the_possessive():
    """ "Kith Women Convertible Scarf Top" has no apostrophe-s and was missed by every pattern.
    Kith is the largest brand in the index at 5,708 rows."""
    from services.shopify.brand_config import BRANDS_BY_KEY
    from services.shopify.normalize import _extract_gender

    for title in ("Kith Women Convertible Scarf Top - Black", "Woman Cotton Cardigan"):
        assert _extract_gender({"title": title, "tags": ["men"]}, BRANDS_BY_KEY["kith"]) == "women", title


def test_a_brand_name_cannot_supply_the_garment_noun():
    """D12. Measured before the fix:

        canonical_garment("Rowing Blazers Gift Card") -> 'blazer'
        canonical_garment("Gift Card")                -> ''

    The head-final scan found nothing in "gift card", walked left and hit the BRAND — so the
    row keyed `blazer`, passed the apparel gate, and could be shown to a man asking for one.
    Fourth instance of the "non-garment token wins canonical_category" class, new cause."""
    from services.shopify.normalize import _resolve_category

    assert _resolve_category("Rowing Blazers Gift Card", "", "Rowing Blazers") is None
    assert _resolve_category("Gift Card", "", "Taylor Stitch") is None
    # And the brand's real garments are untouched.
    assert _resolve_category("Rowing Blazers Croquet Blazer", "", "Rowing Blazers") == "blazer"
    assert _resolve_category("Rowing Blazers Rugby Shirt", "", "Rowing Blazers") == "shirt"


def test_the_brand_strip_is_leading_only():
    """A brand name mid-title is usually a collaboration, where the garment noun after it is
    real. A bare substring strip would eat the word "blazer" out of a genuine blazer."""
    from services.shopify.normalize import _strip_brand

    assert _strip_brand("Rowing Blazers Gift Card", "Rowing Blazers") == "Gift Card"
    assert _strip_brand("Noah x Rowing Blazers Rugby", "Noah") == "x Rowing Blazers Rugby"
    assert _strip_brand("Croquet Blazer", "Rowing Blazers") == "Croquet Blazer"


def test_watch_model_name_defers_to_structured_garment_product_type():
    """Belstaff calls a cardigan model WATCH; it must not enter the watch shelf."""
    from services.shopify.normalize import _resolve_category

    assert _resolve_category("WATCH FULL ZIP LIGHT", "CARDIGANS - M", "Belstaff") == "cardigan"


@pytest.mark.parametrize(
    "title",
    [
        "Il Bisonte Leather Watch Case",
        "Kith Monogram Tumbled Saffiano Leather Watch Box - Ink",
    ],
)
def test_watch_storage_is_not_a_wearable_watch(title):
    from services.shopify.normalize import _resolve_category

    assert _resolve_category(title, "Accessories", "") is None
