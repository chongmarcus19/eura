"""Gate 2c — at most one bottom per drop, behind EURA_MART_ROLE_COMPOSITION.

THE BASELINE THIS MOVES. The 2026-09-04 sweep shipped 140 of 192 drops (72.9%) carrying two or
more competing bottoms, and 74 of 192 (38.5%) carrying no footwear. Sofia routinely received a
dress, a skirt and trousers in the same drop. 69 of 72 women's drops carried a dress plus
another bottom.

WHY max_per_garment DOES NOT ALREADY DO THIS. That cap keys on a garment noun parsed from the
title, so `trousers`, `skirts` and `dresses` are three different families and all three ship.
It is a duplicate detector; this is a composition rule.
"""

from __future__ import annotations

import pytest

from services.mart.harness.feed_blend import _role_slot, assemble_blend


def _item(cat: str, brand: str, title: str) -> dict:
    return {
        "type": "item",
        "category": cat,
        "brand": brand,
        "title": title,
        "source": f"{brand}.com",
        "score": 1.0,
    }


class TestSlotMapping:
    @pytest.mark.parametrize("cat", ["trousers", "denim", "skirts", "chinos", "shorts", "sweatpants"])
    def test_bottoms_are_bottoms(self, cat):
        assert _role_slot(_item(cat, "b", "t")) == "bottom"

    def test_a_dress_occupies_the_bottom_slot(self):
        """Not a quirk — a dress sits where trousers sit, which is why 'dress + skirt +
        trousers' reads as three of one thing rather than as a wardrobe."""
        assert _role_slot(_item("dresses", "b", "t")) == "bottom"

    @pytest.mark.parametrize("cat", ["sneakers", "boots", "dress_shoes", "sandals"])
    def test_footwear_is_footwear(self, cat):
        assert _role_slot(_item(cat, "b", "t")) == "footwear"

    @pytest.mark.parametrize("cat", ["shirts", "knitwear", "outerwear", "belts", "jewelry", ""])
    def test_everything_else_competes_for_no_slot(self, cat):
        assert _role_slot(_item(cat, "b", "t")) is None


class TestTheCap:
    def _mixed_bottoms(self):
        # Sofia's actual failure shape: a dress, a skirt and trousers in one drop.
        return [
            _item("dresses", "alpha", "Midi Dress"),
            _item("skirts", "beta", "Pleated Skirt"),
            _item("trousers", "gamma", "Wide Trouser"),
            _item("shirts", "delta", "Oxford Shirt"),
            _item("boots", "epsilon", "Chelsea Boot"),
        ]

    def test_flag_off_ships_all_three_bottoms(self):
        """The pre-flag baseline, pinned. If this ever changes without the flag, the
        composition rule leaked into the default path."""
        blend = assemble_blend([], self._mixed_bottoms(), looks_count=0, standalone_count=5, role_composition=False)
        assert blend["composition"]["bottoms"] == 3
        assert blend["composition"]["role_composition"] is False

    def test_flag_on_ships_exactly_one(self):
        blend = assemble_blend([], self._mixed_bottoms(), looks_count=0, standalone_count=5, role_composition=True)
        assert blend["composition"]["bottoms"] == 1
        assert blend["composition"]["skipped_bottom_slot"] == 2

    def test_the_bottom_that_survives_is_the_best_ranked_one(self):
        items = self._mixed_bottoms()
        items[0]["score"] = 0.1  # the dress is the worst candidate
        items[2]["score"] = 9.0  # the trouser is the best
        blend = assemble_blend([], items, looks_count=0, standalone_count=5, role_composition=True)
        cats = [e["category"] for e in blend["feed"]]
        assert "trousers" in cats and "dresses" not in cats

    def test_non_bottoms_are_untouched(self):
        blend = assemble_blend([], self._mixed_bottoms(), looks_count=0, standalone_count=5, role_composition=True)
        cats = [e["category"] for e in blend["feed"]]
        assert "shirts" in cats and "boots" in cats

    def test_footwear_is_never_capped(self):
        items = [_item("boots", "a", "Boot"), _item("sneakers", "b", "Sneaker"), _item("shirts", "c", "Shirt")]
        blend = assemble_blend([], items, looks_count=0, standalone_count=5, role_composition=True)
        assert blend["composition"]["footwear"] == 2


class TestTheBackfillMirror:
    """The refill door reopens what the main pass rejected — a bug class this file documents
    and has been bitten by before. A composition rule enforced in only one of the two places
    is not enforced."""

    def test_backfill_cannot_readmit_a_second_bottom(self):
        # Two same-brand bottoms force the brand cap to defer one, which is exactly the pool
        # tier 3 refills from.
        items = [
            _item("trousers", "alpha", "Trouser One"),
            _item("skirts", "alpha", "Skirt Two"),
            _item("denim", "alpha", "Jean Three"),
            _item("shirts", "beta", "Shirt"),
        ]
        blend = assemble_blend([], items, looks_count=0, standalone_count=4, backfill=True, role_composition=True)
        assert blend["composition"]["bottoms"] == 1, "the backfill re-admitted a capped bottom"


class TestTelemetry:
    def test_composition_is_reported_with_the_flag_OFF_too(self):
        """The pre-flag baseline and the post-flag number must come off the same field, or
        the comparison is between two different measurements."""
        blend = assemble_blend(
            [],
            [_item("trousers", "a", "T"), _item("skirts", "b", "S")],
            looks_count=0,
            standalone_count=4,
            role_composition=False,
        )
        assert "composition" in blend
        assert blend["composition"]["bottoms"] == 2


class TestFootwearPresence:
    """A CAP CANNOT EXPRESS A FLOOR, and shipping the cap alone is why 47.2% of live drops
    still had nothing on the feet after Gate 2c: "at most one bottom" is a ceiling a skip-rule
    enforces, "footwear present" is a floor no amount of skipping produces."""

    def _pool(self, with_boots=True):
        items = [
            _item("shirts", "a", "Oxford Shirt"),
            _item("knitwear", "b", "Wool Crew"),
            _item("trousers", "c", "Wide Trouser"),
            _item("outerwear", "d", "Field Jacket"),
        ]
        for i, it in enumerate(items):
            it["score"] = 9.0 - i
        if with_boots:
            boot = _item("boots", "e", "Chelsea Boot")
            boot["score"] = 0.1  # deliberately the WORST candidate — the floor must still take it
            items.append(boot)
        return items

    def test_flag_off_ships_a_drop_with_no_footwear(self):
        blend = assemble_blend([], self._pool(), looks_count=0, standalone_count=4, role_composition=False)
        assert blend["composition"]["footwear"] == 0

    def test_flag_on_swaps_footwear_in(self):
        blend = assemble_blend([], self._pool(), looks_count=0, standalone_count=4, role_composition=True)
        assert blend["composition"]["footwear"] == 1
        assert blend["composition"]["footwear_swapped"] is True

    def test_it_is_a_SWAP_not_an_extra_slot(self):
        """Drop size is a product decision — MART_STANDALONE_COUNT is 8 so the two-up grid has
        no orphan row. The floor trades a card, it does not add one."""
        blend = assemble_blend([], self._pool(), looks_count=0, standalone_count=4, role_composition=True)
        assert len(blend["feed"]) == 4

    def test_the_card_given_up_is_never_the_bottom(self):
        """A bottom is already unique under the cap; taking it would empty a slot the outfit
        needs."""
        blend = assemble_blend([], self._pool(), looks_count=0, standalone_count=4, role_composition=True)
        cats = [e["category"] for e in blend["feed"]]
        assert "trousers" in cats and "boots" in cats

    def test_no_footwear_in_the_pool_ships_without_it_and_says_so(self):
        """The constraint must not invent a shoe. It reports honestly instead."""
        blend = assemble_blend(
            [], self._pool(with_boots=False), looks_count=0, standalone_count=4, role_composition=True
        )
        assert blend["composition"]["footwear"] == 0
        assert blend["composition"]["footwear_swapped"] is False

    def test_a_drop_that_already_has_footwear_is_untouched(self):
        items = self._pool()
        items[0] = _item("sneakers", "z", "Runner")
        items[0]["score"] = 9.0
        blend = assemble_blend([], items, looks_count=0, standalone_count=4, role_composition=True)
        assert blend["composition"]["footwear_swapped"] is False
        assert blend["composition"]["footwear"] >= 1
