"""Resolving the lane a turn is asking for, and steering the shelf to it.

Prod, 2026-08-19: "Can you make me a streetwear outfit" carded a Belstaff moto tee. Belstaff is
`outdoor/classic/heritage` in the brand graph; Stussy and Kith are `streetwear`. Nothing carried
the word from the user's message to the shelf, so a keyword collision in a product title decided
the pick.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.style_context import (
    OCCASION_TAGS,
    brand_taste_tags,
    resolve_style_context,
)


@pytest.mark.parametrize(
    "utterance,aesthetic,occasion",
    [
        ("Can you make me a streetwear outfit", "streetwear", ""),
        ("what do I wear to a wedding in september", "", "formal"),
        ("I have a job interview thursday", "", "formal"),
        ("gym fit", "", "casual"),
        ("going hiking this weekend", "", "casual"),
        ("streetwear for a wedding", "streetwear", "formal"),
        ("what should I wear tonight", "", ""),
    ],
)
def test_the_turn_resolves_to_a_lane(utterance, aesthetic, occasion):
    ctx = resolve_style_context(utterance)
    assert ctx.aesthetic == aesthetic
    assert ctx.occasion == occasion


def test_both_sources_union_rather_than_one_winning():
    """ "streetwear for a wedding" is a real ask. Neither half should silently drop."""
    ctx = resolve_style_context("streetwear for a wedding")
    assert "streetwear" in ctx.taste_tags
    assert ctx.taste_tags & OCCASION_TAGS["formal"]


def test_a_turn_that_says_nothing_steers_nothing():
    """No lane means no preference, not a default one — the ranker must fall through to the
    query's own ordering rather than inventing a taste for someone who stated none."""
    assert resolve_style_context("what should I wear tonight").is_empty


def test_the_user_outranks_the_reply():
    """What the user asked for beats anything inferred elsewhere — the correction that prompted
    this module was "she should still return a streetwear outfit regardless" of the profile."""
    ctx = resolve_style_context("make me a streetwear outfit", "A tailored blazer would work.")
    assert ctx.aesthetic == "streetwear"


def test_the_reply_is_a_fallback_for_the_aesthetic():
    """She often names the lane back on a turn where the user only described an occasion."""
    assert resolve_style_context("what do I wear tonight", "Go gorpcore with it.").aesthetic == "gorpcore"


def test_occasion_tags_stay_inside_the_brand_graph_vocabulary():
    """These have to be real `taste_directions` or the steering silently matches nothing —
    `aesthetic_vocab` makes the same promise about its own tags."""
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS

    for tags in OCCASION_TAGS.values():
        assert tags <= set(TASTE_DIRECTIONS), sorted(tags - set(TASTE_DIRECTIONS))


@pytest.mark.parametrize(
    "brand,expected",
    [("Stüssy", "streetwear"), ("Kith", "streetwear"), ("Drake's", "tailored"), ("Belstaff", "outdoor")],
)
def test_brand_tags_resolve_through_the_shared_resolver(brand, expected):
    """Works whether the caller holds a display name or a slug — `get_brand` is the resolver the
    rest of the system shares."""
    assert expected in brand_taste_tags(brand)


def test_an_unknown_brand_scores_neutral_rather_than_raising():
    assert brand_taste_tags("Nonesuch Apparel Co") == frozenset()
    assert brand_taste_tags("") == frozenset()


def test_belstaff_is_not_streetwear():
    """The specific miss this module exists for."""
    assert "streetwear" not in brand_taste_tags("Belstaff")
