"""A4's card half — no buy-link for a garment he already has.

`Outcome.ALREADY_OWNED` was declared on 2026-08-26 and had ZERO producers until W1.4. Family 1,
built-but-not-routed, sitting inside the gate that needed it.

R6: `exploration` T4 is the fixture, and it is TWO assertions, because the obvious one is wrong.
"""

from __future__ import annotations

import pytest

from services.mart.reference_card import Outcome, is_verified_owned

#: `coach-exploration-warm-d71ca219`, seeded closet, verbatim.
_OWNS = [
    "burgundy pants",
    "black tee",
    "white tee",
    "white sneakers",
    "grey hoodie",
    "denim jacket",
]


class TestExplorationT4:
    def test_the_denim_jacket_he_owns_is_suppressed(self):
        """ "Try swapping the denim jacket for a chore coat." The card fired on both. He has one
        of them. Neither review named this turn -- both named T3."""
        assert is_verified_owned("denim jacket", _OWNS) is True

    def test_the_chore_coat_beside_it_still_cards(self):
        """Per-garment, not per-turn: the proposal is the whole point of the card."""
        assert is_verified_owned("chore coat", _OWNS) is False

    @pytest.mark.parametrize("garment", ["heavyweight tee", "carpenter pants", "service boots", "flannel"])
    def test_t3s_three_cards_are_correct_once_provenance_is_honest(self, garment):
        """THE ASSERTION THAT LOOKS WRONG AND IS NOT. T3 carded three garments he does not own
        while claiming he did. The OWNERSHIP CLAIM is the defect; the cards are not. Once A4
        labels them proposals, carding a proposal is the feature working -- so a gate keyed on
        her assertion would suppress three good cards and call it a fix."""
        assert is_verified_owned(garment, _OWNS) is False


class TestItIsKeyedOnStateNotOnWhatSheSaid:
    def test_carpenter_pants_are_not_burgundy_pants(self):
        """The bare head noun makes them the same garment and suppresses a real proposal --
        the identical trap `unowned_in_claim` fell into on the instrument side of this item."""
        assert is_verified_owned("carpenter pants", ["burgundy pants"]) is False

    def test_the_same_garment_matches_regardless_of_extra_words(self):
        assert is_verified_owned("denim jacket", ["a denim jacket"]) is True
        assert is_verified_owned("hoodie", ["grey hoodie"]) is True

    def test_an_empty_closet_suppresses_nothing(self):
        """A cold user owns nothing recorded, and every card is legitimate."""
        assert is_verified_owned("denim jacket", []) is False
        assert is_verified_owned("denim jacket") is False

    def test_the_outcome_token_now_has_a_producer(self):
        """It was declared with none for five days. This is the assertion that keeps it wired."""
        import inspect

        from services.mart import reference_card

        assert f"Outcome.{Outcome.ALREADY_OWNED.upper()}" in inspect.getsource(reference_card)
