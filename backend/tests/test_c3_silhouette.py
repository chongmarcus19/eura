"""C3 — he asked for slim, not chunky, and she endorsed a wedge boot as "nothing bulky".

The Thursday Diplomat is a moc-toe with a substantial wedge. She returned it and called it
"slim profile, nothing bulky about it" — same class as last wave's Lyrical Lemonade miss:
**a product claim made from a title and a price.**

THE ASYMMETRY IS THE WHOLE ADDITION, and it is why this does not contradict
`constraint_modifiers`. That function deliberately excludes silhouette words and its reasoning
is measured and right: REQUIRING "chunky" in a title drops "chunky sneaker" entirely, because no
product title contains the word. That decision stands and is not touched.

This is the negation, which runs the other way. EXCLUDING a title that actively contradicts an
explicit constraint cannot drop everything — it only ever removes products whose own words argue
against the advice, and a query with no silhouette language in it is untouched.

The second half of C3 — no construction or quality claims about a product she has only text for
— is G3 in the commerce lane and is covered by `mechanism.py`, not here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.mart.garment_vocab import (  # noqa: E402
    constraint_modifiers,
    contradicts_silhouette,
    excluded_silhouettes,
)


class TestTheWaveCase:
    ASK = "i want something slim, nothing bulky"

    def test_the_thursday_diplomat_is_excluded(self):
        assert contradicts_silhouette("Thursday Diplomat Moc Toe Wedge Boot", self.ASK)

    def test_a_slim_boot_is_not(self):
        assert not contradicts_silhouette("Thursday Chelsea Slim Boot", self.ASK)

    def test_the_negation_is_read_from_his_words(self):
        assert "bulky" in excluded_silhouettes(self.ASK)

    def test_a_stated_preference_implies_its_antonyms(self):
        """ "I want slim" and "I don't want chunky" are the same instruction, and a user says
        only one of them."""
        assert {"chunky", "wedge", "oversized"} <= excluded_silhouettes("something slim please")


class TestItCannotDropEverything:
    def test_a_query_with_no_silhouette_language_is_untouched(self):
        assert excluded_silhouettes("what boots should i get") == frozenset()
        assert not contradicts_silhouette("Thursday Diplomat Moc Toe Wedge Boot", "what boots should i get")

    def test_asking_FOR_a_silhouette_does_not_exclude_it(self):
        """The failure `constraint_modifiers` measured, in reverse: a request for chunky must
        not exclude the chunky product."""
        assert not contradicts_silhouette("Chunky Knit Jumper", "i want a chunky knit")

    def test_it_still_does_not_REQUIRE_a_silhouette_word(self):
        """`constraint_modifiers`' decision is untouched — silhouette words stay out of the
        must-match set, so "chunky sneaker" still cards an ordinary sneaker rather than nothing."""
        assert constraint_modifiers(["chunky", "oversized", "boxy", "relaxed"]) == []
        assert constraint_modifiers(["navy"]) == ["navy"]

    def test_the_opposite_direction_works_too(self):
        assert contradicts_silhouette("Slim Fit Oxford", "i want something oversized")

    @pytest.mark.parametrize("bad", [None, "", 12345])
    def test_it_never_raises(self, bad):
        assert excluded_silhouettes(bad) == frozenset()
        assert contradicts_silhouette(bad, bad) is False
