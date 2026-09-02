"""V3 (item 7) — generalised praise standing in for the observation underneath it.

THE EXISTING INSTRUMENT COUNTS THE WRONG UNIT. `closings.distinct_formulae` casefolds the whole
sentence, so two closings differing by one word count as two. Over 447 archived runs it reports 89
DISTINCT LINES across 254 closings, which reads as range — and grouped by FORMULA there are five,
one of which is in 31.8% of all runs. The variety was in the words around the formula.

Same construct hole CD named for V2's move classes: distinctness by string is tunable by
paraphrase, so this groups by what the phrase DOES.

MEASURED BASELINE, 447 archived pre-experiment runs and 2,241 spoken turns — which is why the 30%
bar is meaningful here where V1's 0.26% floor was not. THESE ARE THE CORRECTED NUMBERS; the ones
this file shipped with (33.1%, 325 turns, 27%) came from the classifier before the ASK bug and the
narrowed definition below, and they are the numbers a behaviour change was wrongly argued from:

    have_fun         31.8% of runs                          OVER, and still open — see below
    the_whole_fit    28.2% of runs wide, 22.8% in scope     under
    generic praise   299 turns (13.3% of spoken), 29% of them naming a mechanism

TWO THINGS THIS FILE IS THE RECORD OF, both ruled at board #148:

1. V3 CLOSED ON THE PRAISE NUMBER, NOT THE CLOSING NUMBER. `the_whole_fit` is under the bar on
   every reading. `have_fun` is at 31.8% of runs and the narrowing does not touch it, because it
   is a CLOSING formula and the narrowed definition is about visual assessments. The exit
   criterion at board #144 had both clauses in it and the ruling addressed one.
2. 71% of praise turns still say something is working without saying what is doing it. That is
   NOT a threshold violation — the threshold measures formula repetition and concreteness is a
   different thing — and it is logged as a candidate product item rather than a defect.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import classify_praise, closing_formula, praise_scope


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


class TestTheNarrowedDefinition:
    """Board #146 step 1, ruled in at #148. Only a NEW VISUAL JUDGEMENT needs a mechanism."""

    def test_a_first_assessment_is_in_scope(self):
        assert praise_scope("what do you think", "", False) == "new_judgement"

    def test_confirming_her_own_recommendation_is_not(self):
        """She gave the reason one turn ago. Repeating it makes her sound like a textbook."""
        prev = "Swap the loafers for the black boots. They give the trousers more weight."
        assert praise_scope("like this?", prev, False) == "confirmation"

    def test_a_verdict_after_the_mechanism_is_reinforcement(self):
        assert praise_scope("ok", "The shorter jacket keeps your waist visible.", True) == "reinforcement"

    def test_a_turn_that_names_its_own_mechanism_is_still_a_new_judgement(self):
        """`mechanism_established` is the PREVIOUS turn's. A turn cannot reinforce itself."""
        assert praise_scope("what about this", "So what's the occasion?", False) == "new_judgement"

    @pytest.mark.parametrize(
        "said",
        ["ok what about this one", "ok this one instead — does the jacket work", "okay, and this?"],
    )
    def test_a_new_frame_is_never_a_confirmation(self, said):
        """THE RULE'S OWN FIRST DEFECT, and the reason `ok`/`okay`/`done` are not confirmation
        words. These seven turns in the archive are new outfits — the single most in-scope thing
        a turn can be — and the rule was excluding them as confirmations, which is the exact
        inversion of what it is for. Found by printing the seven and reading them."""
        prev = "Swap the loafers for the black boots. They give the trousers more weight."
        assert praise_scope(said, prev, False) != "confirmation"

    def test_an_offer_is_not_a_recommendation(self):
        """The rule's second defect. `swap` inside a QUESTION is her asking him what he wants,
        not an instruction he can come back and confirm."""
        prev = "What are you thinking. Different direction entirely, or just swap one piece?"
        assert praise_scope("like this?", prev, False) == "new_judgement"

    @pytest.mark.parametrize("bad", [None, "", 7, [], {}])
    def test_it_never_raises(self, bad):
        assert praise_scope(bad, bad, False) in {"new_judgement", "confirmation", "reinforcement"}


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
