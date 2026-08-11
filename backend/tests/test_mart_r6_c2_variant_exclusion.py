"""R6 C2 — a rejected item must not return as a colourway variant one drop later.

OBSERVED (Richard validation arc, three consecutive drops): wk3 rejected
`Premier Low Top | Tobacco`, wk4 served `Premier Low Top | Hickory` and it was rejected again,
wk5 served `Premier Low Top | Camel`. Three colourways of one shoe after two explicit rejections.

THE GATE OF THIS COMMIT IS THE NEGATIVE TEST, not the positive one. Making an exclusion broader is
easy; the failure mode that costs a user real cards is an exclusion that is broader than intended.
`The Unbranded Brand` sells UB301 (14.5oz), UB321 (21oz), UB322 (11oz stretch) and UB801 (relaxed) —
four different products from one merchant — and CD's acceptance criterion is explicit that a
genuinely different product must still serve. So `test_different_products_from_one_merchant_*` is
the test that decides whether this commit is correct; the Thursday tests only decide whether it
does anything at all.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.feed import _rotate_picks
from services.mart.harness.feed_blend import assemble_blend
from services.mart.harness.identity import IDENTITY_SITES, normalize_key, product_identity
from services.mart.harness.variant_key import variant_key, variant_keys
from services.mart.product_tokens import is_model_number, is_sku_token, strip_variant_tail

THURSDAY = "Thursday Boot Company"
UNBRANDED = "The Unbranded Brand"


def _item(title: str, source: str, **kw):
    return {"title": title, "source": source, "brand": kw.pop("brand", source), **kw}


# ---------------------------------------------------------------------------
# The key itself
# ---------------------------------------------------------------------------


def test_colourways_of_one_product_share_a_variant_key():
    keys = {variant_key(_item(f"Premier Low Top | {c}", THURSDAY)) for c in ("Tobacco", "Hickory", "Camel")}
    assert len(keys) == 1
    assert keys.pop() == ("premier low top", "thursday boot company")


def test_different_products_from_one_merchant_keep_distinct_variant_keys():
    """THE GATE. Four Unbranded jeans, four keys. Blocking these is W13 and W13 is deferred."""
    titles = [
        "UB301 Straight Fit - 14.5oz Indigo Selvedge Denim",
        "UB321 Straight Fit - 21oz Heavyweight Indigo Selvedge Denim",
        "UB322 Straight Fit - 11oz Indigo Stretch Selvedge Denim",
        "UB801 Relaxed Straight Fit - 14.5oz Indigo Selvedge",
    ]
    assert len({variant_key(_item(t, UNBRANDED)) for t in titles}) == 4


def test_a_different_merchant_is_never_matched():
    """Item identity, not brand. Two merchants selling the same-named thing stay distinct."""
    assert variant_key(_item("Premier Low Top | Tobacco", THURSDAY)) != variant_key(
        _item("Premier Low Top | Tobacco", "Some Other Store")
    )


def test_unkeyable_entries_are_skipped_not_collapsed():
    """An entry with no source must not key to ("", "") and match every other unkeyable entry."""
    assert variant_keys([{"title": "A Shirt"}, {"source": "A Store"}, {}]) == set()


def test_fit_words_are_identity_not_variant_metadata():
    """`Slim` and `Straight` name different products; only colour/size/weight tails strip."""
    assert strip_variant_tail("Nomad Chino - Slim") == "Nomad Chino - Slim"
    assert variant_key(_item("Nomad Chino - Slim", "Outerknown")) != variant_key(
        _item("Nomad Chino - Straight", "Outerknown")
    )


def test_model_numbers_survive_the_stem():
    """The shared guard, from C2's side. C4 asserts the same list from the display side."""
    for title in (
        "New Balance Made in USA 996",
        "Levi's 501",
        "Levi's 517",
        "Red Wing 8111 Iron Ranger",
        "Red Wing 875",
        "Richardson 111",
        "ALD New Balance 650R",
    ):
        assert strip_variant_tail(title) == title


def test_sku_and_model_predicates_are_inverses_on_real_tokens():
    for sku in ("B6U014CRPC", "TB0A6VG6", "Fit03-51"):
        assert is_sku_token(sku) and not is_model_number(sku)
    for model in ("996", "501", "UB301", "650R", "RC56", "8111", "875", "111", "475"):
        assert is_model_number(model) and not is_sku_token(model)


def test_an_unrecognised_tail_leaves_the_title_whole():
    """Fails CLOSED: one token the vocabulary does not know stops the strip."""
    raw = "Utility Shirt in Natural Sashiko"
    assert strip_variant_tail(raw) == raw


# ---------------------------------------------------------------------------
# change_rate protection — the constraint that shaped the commit
# ---------------------------------------------------------------------------


def test_the_exact_identity_is_untouched():
    """`product_identity` must still see three DIFFERENT products, or change_rate has moved."""
    ids = {product_identity(_item(f"Premier Low Top | {c}", THURSDAY)) for c in ("Tobacco", "Hickory", "Camel")}
    assert len(ids) == 3


def test_variant_key_is_not_enrolled_in_the_identity_registry():
    """`IDENTITY_SITES` forces six functions onto ONE key. This is a second key with different
    semantics; enrolling it would invite exactly the merge this commit avoids."""
    assert not any("variant" in module or "variant" in fn for module, fn in IDENTITY_SITES)
    assert len(IDENTITY_SITES) == 6


def test_the_stem_is_case_and_entity_normalised_like_the_exact_key():
    assert variant_key(_item("PREMIER  LOW  TOP | Tobacco", THURSDAY))[0] == normalize_key("premier low top")


# ---------------------------------------------------------------------------
# The exclusion actually firing — rotation, blend, same-drop
# ---------------------------------------------------------------------------


def test_rotation_skips_a_colourway_of_a_rejected_product():
    """`_rotate_picks` is where a need's product rotates. Excluding only at the blend would cost
    the need its slot instead of rotating it to a genuinely different candidate."""
    products = [
        _item("Premier Low Top | Hickory", THURSDAY),
        _item("Captain Boot | Honey", THURSDAY),
    ]
    rejected = variant_keys([_item("Premier Low Top | Tobacco", THURSDAY)])
    picks, stats = _rotate_picks(products, 2, set(), set(), None, exclude_variants=rejected)
    assert [p["title"] for p in picks] == ["Captain Boot | Honey"]
    assert stats["excluded"] == 1


def test_rotation_without_variants_is_byte_identical():
    """Empty default = no behaviour change for every existing caller."""
    products = [_item("A", "S"), _item("B", "S")]
    assert _rotate_picks(products, 2, set(), set(), None) == _rotate_picks(
        products, 2, set(), set(), None, exclude_variants=set()
    )


def test_blend_excludes_a_rejected_colourway():
    entries = [_item("Premier Low Top | Camel", THURSDAY, score=1.0)]
    blend = assemble_blend(
        [],
        entries,
        looks_count=0,
        standalone_count=4,
        exclude_variants=variant_keys([_item("Premier Low Top | Tobacco", THURSDAY)]),
    )
    assert blend["items"] == []


def test_blend_keeps_a_genuinely_different_product_from_the_same_merchant():
    """The negative gate again, this time through the blend rather than the key."""
    entries = [_item("UB321 Straight Fit - 21oz Heavyweight Indigo Selvedge Denim", UNBRANDED, score=1.0)]
    blend = assemble_blend(
        [],
        entries,
        looks_count=0,
        standalone_count=4,
        exclude_variants=variant_keys([_item("UB301 Straight Fit - 14.5oz Indigo Selvedge Denim", UNBRANDED)]),
    )
    assert [it["title"] for it in blend["items"]] == ["UB321 Straight Fit - 21oz Heavyweight Indigo Selvedge Denim"]


def test_two_variants_of_one_product_never_share_a_feed():
    """Set 2 probe 11: a Patagonia Long and Short inseam shipped in ONE drop. Same defect,
    same key, inside a single feed rather than across drops."""
    entries = [
        _item("Better Sweater Fleece Jacket | Long", "Patagonia", score=2.0),
        _item("Better Sweater Fleece Jacket | Short", "Patagonia", score=1.0),
    ]
    blend = assemble_blend([], entries, looks_count=0, standalone_count=4, max_per_brand=5)
    assert len(blend["items"]) == 1


def test_same_drop_dedup_does_not_block_distinct_products():
    entries = [
        _item("UB301 Straight Fit - 14.5oz Indigo Selvedge Denim", UNBRANDED, score=2.0),
        _item("UB321 Straight Fit - 21oz Heavyweight Indigo Selvedge Denim", UNBRANDED, score=1.0),
    ]
    blend = assemble_blend([], entries, looks_count=0, standalone_count=4, max_per_brand=5)
    assert len(blend["items"]) == 2


def test_a_standalone_colourway_of_a_look_piece_is_deduped():
    looks = [{"type": "look", "items": [_item("Premier Low Top | Tobacco", THURSDAY)]}]
    entries = [_item("Premier Low Top | Camel", THURSDAY, score=1.0)]
    blend = assemble_blend(looks, entries, looks_count=1, standalone_count=4)
    assert blend["items"] == []


# ---------------------------------------------------------------------------
# The BACKFILL admit path — a separate door from the main loop, and the one a
# colourway could walk back in through after the main pass rejected it.
# ---------------------------------------------------------------------------

ITEM_ENTRY = "item"


def _pc_item(title, score, brand, need, category, rank=None):
    """Mirrors test_feed_blend._pc_item — the shape the Pass C backfill reasons over."""
    e = {
        "type": ITEM_ENTRY,
        "title": title,
        "source": f"{brand}.com",
        "score": score,
        "origin": "affinity",
        "brand": brand,
        "need": need,
        "category": category,
    }
    if rank is not None:
        e["rank"] = rank
    return e


def _capped():
    """Three items from one brand: the third is brand-capped, so its slot needs a backfill."""
    primaries = [
        _pc_item("AF Sweater", 0.95, "A&F", "n_knit", "knitwear"),
        _pc_item("AF Trouser", 0.93, "A&F", "n_trou", "trousers"),
        _pc_item("AF Mac Coat", 0.91, "A&F", "n_outer", "outerwear"),
    ]
    return primaries


def test_backfill_will_not_promote_a_reserve_that_is_a_rejected_colourway():
    """THE SECOND DOOR. `_backfill` admits from reserves through its own `_admit`, not the main
    loop's checks — so without the variant test there, a colourway the main pass just excluded
    walks straight back in as a refill. The exact-key twin of this is
    `test_backfill_skips_windowed_and_duplicate_reserves` in test_feed_blend."""
    primaries = _capped()
    reserves = [_pc_item("Premier Low Top | Hickory", 0.91, "Thursday Boot Company", "n_outer", "outerwear", rank=1)]
    rejected = variant_keys([_item("Premier Low Top | Tobacco", "Thursday Boot Company.com")])
    out = assemble_blend(
        [],
        primaries,
        looks_count=0,
        standalone_count=3,
        reserves=reserves,
        backfill=True,
        exclude_variants=rejected,
    )
    assert "Premier Low Top | Hickory" not in [it["title"] for it in out["items"]]


def test_backfill_still_promotes_a_genuinely_different_reserve():
    """The negative gate at the backfill door — the refill must not become a blanket block."""
    primaries = _capped()
    reserves = [_pc_item("Captain Boot | Honey", 0.91, "Thursday Boot Company", "n_outer", "outerwear", rank=1)]
    rejected = variant_keys([_item("Premier Low Top | Tobacco", "Thursday Boot Company.com")])
    out = assemble_blend(
        [],
        primaries,
        looks_count=0,
        standalone_count=3,
        reserves=reserves,
        backfill=True,
        exclude_variants=rejected,
    )
    assert "Captain Boot | Honey" in [it["title"] for it in out["items"]]


def test_backfill_rebuilds_variant_state_when_called_without_it():
    """`_backfill`'s `chosen_variants=None` branch — the direct-caller path (tests, the sim), which
    rebuilds from `chosen` exactly as `chosen_ids` does. Without the rebuild, a direct caller would
    silently lose same-drop variant dedup while the production caller kept it."""
    from services.mart.harness.feed_blend import _backfill

    chosen = [_pc_item("Premier Low Top | Tobacco", 0.95, "Thursday Boot Company", "n_feet", "boots")]
    reserves = [_pc_item("Premier Low Top | Camel", 0.90, "Thursday Boot Company", "n_feet", "boots", rank=1)]
    _backfill(
        chosen,
        {"thursday boot company": 1},
        reserves=reserves,
        deferred=[],
        in_looks=set(),
        exclude=set(),
        standalone_count=3,
        max_per_brand=5,
        max_per_category=5,
        max_per_garment=0,
        dedup=True,
        enabled=True,
    )
    assert [c["title"] for c in chosen] == ["Premier Low Top | Tobacco"]


# ---------------------------------------------------------------------------
# The LOOK half — threading proved to fire, not merely wired
# ---------------------------------------------------------------------------


def test_resolve_look_honours_the_variant_exclusion():
    """R5 Pass D 31a carried the negative channel to the look half; C2 widens it to colourways.
    Wiring a parameter and having it fire are different claims — this asserts the second."""
    import asyncio

    from services.mart.harness.looks import Look
    from services.mart.harness.looks_resolver import resolve_look

    look = Look.from_dict(
        {
            "look_id": "c2_probe",
            "name": "C2 Probe",
            "taste_lane": "rugged-casual",
            "taste_tags": ["outdoor"],
            "palette": "earthy warm",
            "roles": [
                {
                    "slot": "feet",
                    "canonical_category": "boots",
                    "descriptor": "leather boot",
                    "palette_hint": "brown",
                    "required": True,
                }
            ],
        }
    )
    rows = [
        {
            "product_id": "p",
            "title": "Premier Low Top | Hickory",
            "brand": "Thursday Boot Company",
            "price": "$135.00",
            "currency": "USD",
            "source": "Thursday Boot Company",
            "product_url": "https://thursdayboots.com/products/premier-hickory",
            "retailer_url": "https://thursdayboots.com/cart/1:1",
            "image_url": "",
            "extensions": [],
        }
    ]

    def _fn(query, brands, max_results, start, max_price=None):
        return rows[:max_results]

    res = asyncio.run(
        resolve_look(
            look,
            taste_identity="rugged",
            tier="accessible",
            config="raw_serpapi",
            search_fn=_fn,
            with_taste=False,
            resolve_links=False,
            use_vision=False,
            source_quality=False,
            exclude_variants=variant_keys([_item("Premier Low Top | Tobacco", "Thursday Boot Company")]),
        )
    )
    assert res["roles"][0]["covered"] is False  # the only candidate was a rejected colourway
