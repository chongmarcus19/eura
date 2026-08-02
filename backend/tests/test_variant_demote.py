"""R3 Pass C (C5) — variant-aware exclusion, DEMOTE semantics (Marcus R1).

Problem 6: Richard was served four distinct Nautica crew-tee SKUs across five drops. They differ by
punctuation and pack size, not colourway, so the exact `(title, source)` exclusion key catches none
of them — but all four resolve to the same `(brand, canonical_garment)` family.

Demote, not drop. Over-block on the arc measured zero legitimate items, but the key generalises
badly: `(taylor stitch, shirt)` covers six distinct titles in the corpus and `(todd snyder, shirt)`
six more, so a drop would cost the user five shirts he never rejected.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.feed import _rotate_picks
from services.mart.harness.mart import Mart

# The four SKUs, verbatim from the arc on disk.
_NAUTICA_TEES = [
    "Nautica Men's Crew-Neck Solid Short Sleeve T-Shirt",
    "Nautica Men's Shirts Nautica T-Shirt",
    "Nautica Men's Crewneck T-Shirt",
    "Nautica Men's 3-Pack Crewneck T-Shirts",
]


def _p(title, brand, source="macys.com"):
    return {"title": title, "brand": brand, "source": source}


def _mart(**kw):
    return Mart({"gender": "men"}, looks=[], with_taste=False, **kw)


# --------------------------------------------------------------------------------------
# The key itself
# --------------------------------------------------------------------------------------


def test_every_nautica_tee_variant_shares_one_demote_key():
    m = _mart()
    keys = {m._demote_key(_p(t, "Nautica")) for t in _NAUTICA_TEES}
    assert keys == {("nautica", "tee")}, "the four SKUs must collapse to one family"


def test_the_key_does_not_reach_other_garments_of_the_same_brand():
    """D3 intact: rejecting a tee says nothing about a sport coat. Both are real arc items."""
    m = _mart()
    assert m._demote_key(_p("Nautica Men's Linen Deck Short", "Nautica")) == ("nautica", "shorts")
    assert m._demote_key(_p("Nautica Men's Brielle Herringbone Sport Coat", "Nautica")) == ("nautica", "coat")


def test_the_key_is_item_intrinsic_and_ignores_a_stamped_garment_field():
    """The B3 hazard. A blend entry carries a `garment` field, and since C2 that field may hold
    `cat:<need.category>` — a label of whichever NEED retrieved the item, which can differ next
    drop. Reading it would make the key fail to match itself. `_demote_key` computes from the
    title, so a poisoned stamp is ignored."""
    m = _mart()
    poisoned = {**_p("Nautica Men's Crewneck T-Shirt", "Nautica"), "garment": "cat:tops"}
    assert m._demote_key(poisoned) == ("nautica", "tee")


def test_an_unkeyable_title_yields_a_key_that_matches_nothing():
    m = _mart()
    assert m._demote_key(_p("ALD / NB Made in USA 996", "Aime Leon Dore")) == ("aime leon dore", "")
    m.disliked_keys = [["aime leon dore", ""]]
    assert m.demote_keys() == set()  # empty half is filtered out, not stored as a live key


# --------------------------------------------------------------------------------------
# CROSS-DROP STABILITY — the property the mechanism exists to provide (CD's added gate)
# --------------------------------------------------------------------------------------


def test_the_demote_key_matches_itself_across_drops():
    """A dislike recorded in drop N must still match the same product family in drop N+1, even
    when the item arrives from a DIFFERENT need, with a different category, a different source,
    and a differently-punctuated title. That is the whole contract."""
    m = _mart()
    drop_n = {**_p("Nautica Men's Crewneck T-Shirt", "Nautica", "macys.com"), "category": "tees"}
    m._add_disliked(drop_n)
    assert m.demote_keys() == {("nautica", "tee")}

    # Same family, next drop: different SKU, retailer, need and category.
    drop_n1 = {**_p("Nautica Men's 3-Pack Crewneck T-Shirts", "NAUTICA", "kohls.com"), "category": "tops"}
    assert m._demote_key(drop_n1) in m.demote_keys()


def test_the_key_survives_a_persistence_round_trip():
    m = _mart()
    m._add_disliked(_p("Nautica Men's Crewneck T-Shirt", "Nautica"))
    revived = _mart()
    revived.load_state(m.snapshot())
    assert revived.demote_keys() == {("nautica", "tee")}


def test_a_legacy_ledger_without_the_bucket_hydrates_empty():
    """No migration: every ledger written before C5 lacks the key, exactly like `drops_shown`."""
    m = _mart()
    m.load_state({"toward": {}, "away": {}, "disliked_items": [["a tee", "shop.com"]]})
    assert m.disliked_keys == [] and m.demote_keys() == set()


def test_disliked_items_rows_keep_their_two_element_shape():
    """`_terminal_excludes` and `state_view` both guard on `len(x) == 2`; widening those rows
    instead of adding a bucket would have broken a hydrated ledger."""
    m = _mart()
    m._add_disliked(_p("Nautica Men's Crewneck T-Shirt", "Nautica"))
    assert all(len(x) == 2 for x in m.disliked_items)


# --------------------------------------------------------------------------------------
# DEMOTE, NOT DROP — at the rotation layer
# --------------------------------------------------------------------------------------


def test_a_rejected_variant_sinks_below_a_fresh_candidate():
    products = [_p(_NAUTICA_TEES[3], "Nautica"), _p("Taylor Stitch Heavy Bag Tee", "Taylor Stitch")]
    picks, _ = _rotate_picks(products, 1, set(), set(), {("nautica", "tee")})
    assert picks[0]["title"] == "Taylor Stitch Heavy Bag Tee"


def test_a_rejected_variant_still_ships_when_it_is_the_only_candidate():
    """The R1 property, and why demote is safe next to the pool-depth cliff: a DROP here would
    delete the slot and manufacture the underfill Problem 12 was falsely accused of."""
    products = [_p(_NAUTICA_TEES[0], "Nautica")]
    picks, stats = _rotate_picks(products, 1, set(), set(), {("nautica", "tee")})
    assert [p["title"] for p in picks] == [_NAUTICA_TEES[0]]
    assert stats == {"considered": 1, "excluded": 0}  # sunk, never excluded


def test_the_demote_never_reaches_a_different_garment_of_that_brand():
    products = [_p("Nautica Men's Linen Deck Short", "Nautica"), _p("Gap Chino", "Gap")]
    picks, _ = _rotate_picks(products, 1, set(), set(), {("nautica", "tee")})
    assert picks[0]["title"] == "Nautica Men's Linen Deck Short"  # untouched: shorts != tee


def test_variant_demote_outranks_the_prior_drop_brand_demote():
    """A rejected variant is a stronger signal than 'this brand filled the slot last week'."""
    products = [
        _p("Nautica Men's Crewneck T-Shirt", "Nautica"),  # variant-rejected
        _p("Uniqlo Supima Tee", "Uniqlo"),  # brand filled a slot last drop
        _p("Todd Snyder Tee", "Todd Snyder"),  # fresh
    ]
    picks, _ = _rotate_picks(products, 3, set(), {"uniqlo"}, {("nautica", "tee")})
    assert [p["brand"] for p in picks] == ["Todd Snyder", "Uniqlo", "Nautica"]


def test_the_prior_drop_brand_set_and_the_candidate_side_use_one_normalizer():
    """Caught in pre-PR review. `_prior_drop_brands` PRODUCES the soft-demote set and
    `_rotate_picks` CONSUMES it, so the two must normalize identically. With the set built by a
    bare `.strip().lower()` and the candidate side on `normalize_key`, "A&amp;F" landed in the set
    as `a&amp;f` while the candidate keyed `a&f` — the CD #229 D4 brand-diversity demote silently
    stopped firing for every brand whose name carries punctuation or a doubled space."""
    m = _mart()
    m.feed = {"feed": [{"type": "item", "title": "A&amp;F Tee", "brand": "A&amp;F", "source": "af.com"}]}
    brands = m._prior_drop_brands()
    assert brands == {"a&f"}

    products = [_p("A&F Heavyweight Tee", "A&F"), _p("Todd Snyder Tee", "Todd Snyder")]
    picks, _ = _rotate_picks(products, 2, set(), brands, set())
    assert [p["brand"] for p in picks] == ["Todd Snyder", "A&F"], "the encoded brand must still sink"


def test_no_demote_keys_is_byte_identical():
    products = [_p(t, "Nautica") for t in _NAUTICA_TEES]
    with_none, s1 = _rotate_picks(products, 4, set(), set(), None)
    with_empty, s2 = _rotate_picks(products, 4, set(), set(), set())
    assert [p["title"] for p in with_none] == [p["title"] for p in with_empty] == _NAUTICA_TEES
    assert s1 == s2


def test_the_ledger_write_reaches_rotation_end_to_end():
    """Gesture -> _add_disliked -> disliked_keys -> demote_keys() -> _rotate_picks, in one line."""
    m = _mart()
    m._add_disliked(_p(_NAUTICA_TEES[2], "Nautica"))
    products = [_p(_NAUTICA_TEES[3], "Nautica"), _p("Quince Organic Cotton T-Shirt", "Quince")]
    picks, _ = _rotate_picks(products, 2, set(), set(), m.demote_keys())
    assert [p["brand"] for p in picks] == ["Quince", "Nautica"]


def test_the_exact_exclusion_still_wins_where_it_applies():
    """C5 adds a soft channel; it does not weaken the terminal exclude. The disliked SKU itself is
    still hard-excluded by `(title, source)` — the demote governs its SIBLINGS."""
    m = _mart()
    disliked = _p(_NAUTICA_TEES[2], "Nautica")
    m._add_disliked(disliked)
    products = [disliked, _p(_NAUTICA_TEES[3], "Nautica")]
    picks, stats = _rotate_picks(products, 2, m._terminal_excludes(), set(), m.demote_keys())
    assert [p["title"] for p in picks] == [_NAUTICA_TEES[3]]
    assert stats["excluded"] == 1


def test_build_feed_threads_demote_keys_to_rotation():
    from services.mart.harness.feed import build_feed
    from services.mart.harness.specs import ProductSpec

    def search_fn(query, brands, max_results, start, max_price=None):
        rows = [
            ("Nautica Crewneck T-Shirt", "Nautica", "macys.com"),
            ("Todd Snyder Heavy Tee", "Todd Snyder", "toddsnyder.com"),
        ]
        return [
            {
                "product_id": t,
                "title": t,
                "brand": b,
                "price": "$40.00",
                "currency": "USD",
                "image_url": "",
                "product_url": f"https://{s}/{t}",
                "source": s,
                "extensions": [],
            }
            for t, b, s in rows
        ][:max_results]

    need = ProductSpec(spec_id="n1", category="tees", query="a tee", intent="open", constraints={"budget_max": 200})
    res = asyncio.run(
        build_feed(
            [need],
            "raw_serpapi",
            search_fn=search_fn,
            with_taste=False,
            resolve_links=False,
            max_size=1,
            demote_keys={("nautica", "tee")},
        )
    )
    assert [it["brand"] for it in res["feed"]] == ["Todd Snyder"]
    assert res["size"] == 1  # demoted, so the slot is still filled
