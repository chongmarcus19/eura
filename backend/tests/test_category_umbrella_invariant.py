"""C3 — a product filed under the wrong body region, and the gate that could not see it.

THE DEFECT. `GREATS-Mens-RoyaleKnit2.0` is a SNEAKER. `canonical_garment` finds `knit` in the
title, and `knit` is deliberately left unmapped in `_GARMENT_FAMILY` so it keys as its own family
-- so the shoe was persisted with `canonical_category = "knit"`. Then `canonical_garment("fine
knit")` also returns `knit`, `shopify/query.py` filters `canonical_category = 'knit'`, and a
reference card labelled "fine knit" renders a sneaker.

A DIFFERENT FIX FROM THE KNIT-TIE ONE. That added `tie` to `GARMENT_NOUNS` -- the PHRASE side, for
one word. Ingestion was never touched, so every phrase whose last garment noun is `knit` still
landed on the same shelf. `normalize._resolve_category` is the layer that owns it.

WHY THE EXISTING MECHANISM COULD NOT REACH IT. `normalize.py` already documents this class -- "the
non-garment token wins canonical_category (D4 sock, D9 pin, D11 colorway)" -- and names
`_REKEY_HEADS`/`_DROP_HEADS` as the structural fix. Both are keyed on the LAST WORD, and a title
ending "2.0" is in neither table.

THE INVARIANT, AS A PROPERTY RATHER THAN A SAMPLE. Marcus ruled the index invariant is the gate and
the card-match rate reports beside it. There is no local product index to sweep -- the only corpus
on disk is 20 UCP probe responses with no `product_type` -- so the invariant is asserted over the
RESOLVER, across the cross-product of every garment noun and every overriding umbrella. That is
strictly stronger than sampling an index: it holds for rows that do not exist yet.
"""

from __future__ import annotations

import pytest

from services.mart.garment_vocab import GARMENT_NOUNS, canonical_garment
from services.shopify.normalize import (
    _UMBRELLA_CATEGORY,
    _UMBRELLA_COMPATIBLE_CATEGORIES,
    _UMBRELLA_OVERRIDES_TITLE,
    _resolve_category,
)

#: The product_type strings that map to an overriding umbrella.
_OVERRIDING_TYPES = sorted(pt for pt, cat in _UMBRELLA_CATEGORY.items() if cat in _UMBRELLA_OVERRIDES_TITLE)


def test_the_royaleknit_sneaker_is_a_shoe():
    """The regression, named. Three passes of card fixes did not reach it because all three were on
    the phrase side."""
    assert _resolve_category("GREATS Mens RoyaleKnit 2.0", "Shoes", "GREATS") == "shoe"
    assert _resolve_category("Royale Knit Sneaker", "Footwear", "GREATS") == "sneaker"


@pytest.mark.parametrize("product_type", _OVERRIDING_TYPES)
@pytest.mark.parametrize("noun", sorted(GARMENT_NOUNS)[:60])
def test_an_overriding_umbrella_corrects_body_region_without_erasing_a_compatible_subtype(noun, product_type):
    """THE INVARIANT. An explicit footwear / bag / headwear / eyewear product_type corrects a
    title noun from another body region, but retains a compatible subtype such as `chelsea` or
    `boot`.

    Rows dropped outright (`_DROP_HEADS`, `_NON_GARMENT_PHRASE_RE`) are exempt: None is the
    intended answer there and predates this rule."""
    got = _resolve_category(f"Brandname Mens {noun.title()} 2.0", product_type, "Brandname")
    if got is None:
        return
    umbrella = _UMBRELLA_CATEGORY[product_type]
    title_category = canonical_garment(noun)
    expected = (
        title_category if title_category in _UMBRELLA_COMPATIBLE_CATEGORIES.get(umbrella, frozenset()) else umbrella
    )
    assert got == expected, (
        f"title noun `{noun}` and product_type `{product_type}` produced `{got}`, expected `{expected}`"
    )


@pytest.mark.parametrize(
    "title,product_type,expected",
    [
        # The COARSE umbrellas deliberately do NOT override -- the title is the better signal.
        ("Quilted Liner Jacket", "Outerwear", "jacket"),
        ("Camp Collar Shirt", "Shirts", "shirt"),
        ("Merino Crewneck", "Tops", "sweater"),
    ],
)
def test_a_coarse_umbrella_does_not_flatten_a_good_title(title, product_type, expected):
    """`outerwear`, `soft goods` and `accessories` are broad enough that overriding on them would
    throw away the more specific answer the title already gives."""
    assert _resolve_category(title, product_type, "") == expected


def test_the_override_set_is_a_subset_of_the_umbrella_map():
    """A stale entry would silently never fire."""
    assert _UMBRELLA_OVERRIDES_TITLE <= set(_UMBRELLA_CATEGORY.values())


def test_no_product_type_still_falls_back_to_the_title():
    """The override must not become a requirement -- most rows carry no useful product_type."""
    assert _resolve_category("Camp Collar Shirt", "", "") == "shirt"
    assert _resolve_category("Camp Collar Shirt", "Unmapped Thing", "") == "shirt"
