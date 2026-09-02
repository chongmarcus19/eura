"""V3 (item 7) — generalised praise standing in for the observation underneath it.

THE EXISTING INSTRUMENT COUNTS THE WRONG UNIT. `closings.distinct_formulae` casefolds the whole
sentence, so two closings differing by one word count as two. Over 447 archived runs it reports 89
DISTINCT LINES across 254 closings, which reads as range — and grouped by FORMULA there are five,
one of which is in 31.8% of all runs. The variety was in the words around the formula.

Same construct hole CD named for V2's move classes: distinctness by string is tunable by
paraphrase, so this groups by what the phrase DOES.

MEASURED BASELINE, 447 runs and 2,241 spoken turns — which is why the 30% bar is meaningful here
where V1's 0.26% floor was not:

    have_fun         31.8% of runs      OVER
    the_whole_fit    33.1% of runs      OVER
    generic praise   325 turns (14.5% of spoken), 27% of them naming a mechanism
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import classify_praise, closing_formula


class TestPraiseIsGroupedByWhatItSays:
    @pytest.mark.parametrize(
        "line,formula",
        [
            ("That jacket is doing everything.", "doing_everything"),
            ("The trousers are doing a lot here.", "doing_a_lot"),
            ("The whole fit works.", "the_whole_fit"),
            ("That's what's making it.", "whats_making_it"),
            ("Nothing to change, don't touch it.", "dont_touch_it"),
            ("Nothing's fighting.", "nothing_fighting"),
        ],
    )
    def test_the_generic_formulae_are_recognised(self, line, formula):
        assert classify_praise(line)[0] == formula

    def test_a_concrete_read_uses_no_formula_at_all(self):
        """The replacement, from the ruling: a property and what it does."""
        line = "The jacket's shorter length balances the wider trousers so the waist stays visible."
        formula, mechanism = classify_praise(line)
        assert formula is None
        assert mechanism

    def test_a_formula_with_a_mechanism_behind_it_is_both(self):
        """THE PAIR IS THE MEASUREMENT. The formula alone is the defect; the formula with a
        reason behind it is a stylist talking, and collapsing them to one number would score
        those two turns identically."""
        line = "The whole fit works because the shorter jacket keeps the waist visible."
        formula, mechanism = classify_praise(line)
        assert formula == "the_whole_fit"
        assert mechanism

    def test_generalised_praise_names_no_mechanism(self):
        assert classify_praise("That jacket is doing everything.") == ("doing_everything", False)

    @pytest.mark.parametrize("bad", [None, "", 7, [], {}])
    def test_it_never_raises(self, bad):
        assert classify_praise(bad) == (None, False)


class TestClosingsAreGroupedToo:
    @pytest.mark.parametrize(
        "line,formula",
        [
            ("Have fun tonight.", "have_fun"),
            ("Have a good one.", "have_a_good"),
            ("You're set.", "youre_set"),
            ("You're good to go.", "good_to_go"),
            ("Go rock it.", "go_rock_it"),
            ("Enjoy.", "enjoy"),
        ],
    )
    def test_the_closing_formulae_are_recognised(self, line, formula):
        assert closing_formula(line) == formula

    def test_two_lines_of_one_formula_group_together(self):
        """The whole point. These are two DISTINCT LINES and one formula, and the old count
        called them range."""
        a = closing_formula("Have fun tonight.")
        b = closing_formula("Have fun at the dinner.")
        assert a == b == "have_fun"

    def test_an_ordinary_line_closes_nothing(self):
        assert closing_formula("The trousers are what's carrying this.") is None

    @pytest.mark.parametrize("bad", [None, "", 7, []])
    def test_it_never_raises(self, bad):
        assert closing_formula(bad) is None
