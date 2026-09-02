"""V3 (item 7) — generalised praise standing in for the observation underneath it.

MEASURED OVER 447 ARCHIVED RUNS AND 2,241 SPOKEN TURNS. 325 turns said a piece was working and
only 27% of them named a mechanism — so 73% of the time she says something is working and never
says what is doing it. Two formulas are over the 30% bar on their own: `the_whole_fit` in 33.1%
of runs and the closing `have_fun` in 31.8%.

THE FALSIFIER IS VARIETY WITHOUT CONCRETENESS. A formula count that rises because she has more
ways to say nothing is not a pass, which is why `harness/coach_scorecard.formulae` reports
`mechanism_share` beside the formula counts and why the copy says so in its own text.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _PROMPT_SECTIONS  # noqa: E402

SECTION = " ".join(_PROMPT_SECTIONS["earn_the_praise"].split())


class TestTheMeasuredFormulaeAreTheNotExamples:
    """Verbatim from the archive rather than invented — the round's standing finding is that a
    constraint quoting something concrete wins and one naming a category loses."""

    @pytest.mark.parametrize(
        "line",
        [
            "That jacket is doing everything.",
            "The trousers are doing a lot here.",
            "The whole fit works.",
            "That's what's making it.",
        ],
    )
    def test_each_one_ships_as_a_NOT(self, line):
        assert line in SECTION

    def test_the_replacement_names_a_property_and_what_it_does(self):
        """A NOT with no YES beside it is a ban she can obey by going silent, which is this
        item's own falsifier."""
        assert "The jacket's shorter length balances the wider trousers, so your waist still reads." in SECTION

    def test_it_says_the_test_is_something_you_can_see(self):
        assert "whether you named something you can see" in SECTION.lower()


class TestItDoesNotFightTheRulesAroundIt:
    def test_it_does_not_ask_for_more_words(self):
        """`reasoning_moments` rations the why to a beat or two and the voice cap is real. This
        is about the praise sentence not being EMPTY, not about saying more of them."""
        assert "THIS IS NOT AN INSTRUCTION TO SAY MORE" in SECTION
        assert "Same length budget" in SECTION

    def test_the_closing_fix_is_concreteness_not_a_longer_list(self):
        """The falsifier, written into the copy: a new send-off is not better for being new."""
        assert "not by finding new ways to say nothing" in SECTION.lower()
        assert "31.8%" in SECTION

    def test_it_does_not_forbid_praise(self):
        """She SHOULD say when a fit lands. A rule that suppressed praise would trade a vague
        compliment for no compliment, which is worse."""
        assert "you should say when a fit lands" in SECTION.lower()


class TestItRendersOnEveryTurn:
    def test_the_gate_is_always_on(self):
        assert _CONDITIONAL_SECTIONS["earn_the_praise"]({}) is True

    def test_it_is_conditional_not_core(self):
        """CONDITIONAL so `_CORE_SECTIONS` stays frozen at 13 and the cached prefix is untouched
        — the same reason `claim_register` is conditional despite also being always-on."""
        from prompts.eura_coaching_system import _CORE_SECTIONS

        assert "earn_the_praise" not in _CORE_SECTIONS
        assert "earn_the_praise" in _CONDITIONAL_SECTIONS
