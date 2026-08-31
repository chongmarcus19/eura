"""A8 and A7(ii) — right words, wrong object. One defect, two surfaces, one predicate.

    "white sneakers"  ->  a photo of white replacement LACES      (a card)
    a hoodie query    ->  hiking shoes and slide sandals          (products)

Both shipped in Phase E. The second only failed to reach the user because Eura noticed and
said so.
"""

from __future__ import annotations

import pytest

from controller.handlers.chat_handlers import _drop_wrong_category
from services.mart.reference_card import category_matches


class TestR6TheTwoShippedDefects:
    def test_the_white_sneakers_card_rendered_laces(self):
        """A slot comparison alone cannot catch this -- laces and the sneaker they belong to sit
        on the same slot. It needs the separate part-is-not-the-thing test."""
        assert category_matches("white sneakers", "White Replacement Shoe Laces 120cm") is False

    @pytest.mark.parametrize("title", ["Slide Sandals Mens", "Hiking Shoes Waterproof"])
    def test_footwear_for_a_hoodie_query(self, title):
        assert category_matches("broncos hoodie", title) is False

    def test_the_run_that_was_correct_is_untouched(self):
        assert category_matches("broncos hoodie", "Denver Broncos Pullover Hoodie") is True


class TestItFailsOpen:
    @pytest.mark.parametrize(
        "phrase,title",
        [
            ("chore coat", "Carhartt Chore Coat"),
            ("belt", "Leather Belt Brown"),
            ("carpenter pants", "Dickies Carpenter Pant"),
            ("white sneakers", "Some Brand Nobody Has Vocabulary For"),
        ],
    )
    def test_a_match_or_an_unknown_is_kept(self, phrase, title):
        """Suppressing what we cannot categorise shrinks the catalogue to the words in
        `garment_vocab` -- the failure the garment-noun gate already taught this codebase."""
        assert category_matches(phrase, title) is True

    def test_asking_for_laces_returns_laces(self):
        """The part test must not fire when the part IS what he asked for."""
        assert category_matches("shoe laces", "Replacement Laces Black") is True

    def test_accessories_are_not_judged(self):
        """A belt reads as `accent` and accessory nouns overlap garments', so the strict slots
        exclude it rather than guess."""
        assert category_matches("watch", "Leather Belt Brown") is True


class TestTheProductFilter:
    def test_off_category_products_are_dropped(self):
        products = [
            {"title": "Denver Broncos Pullover Hoodie"},
            {"title": "Slide Sandals Mens"},
            {"title": "Hiking Shoes Waterproof"},
        ]
        kept = _drop_wrong_category(products, "broncos hoodie")
        assert [p["title"] for p in kept] == ["Denver Broncos Pullover Hoodie"]

    def test_a_titleless_product_is_kept(self):
        assert _drop_wrong_category([{"brand": "X"}], "hoodie") == [{"brand": "X"}]

    def test_it_never_costs_the_search(self):
        assert _drop_wrong_category(None, "hoodie") == []
        assert len(_drop_wrong_category([{"title": "Hoodie"}], None)) == 1
