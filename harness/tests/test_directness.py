"""The control metric's own tests, and the two things it must not do.

It must SEE a softened recommendation, and it must NOT see the epistemic hedge this
round is deliberately adding. Those two live one word apart in English, so they are
asserted against each other rather than each on its own.
"""

import pytest

from harness.directness import BAND, Directness, band_breaches, measure

#: The best lines in both batches, per board #23. If a change makes any of these score
#: as hedged or as non-decisive, the metric is measuring the wrong thing.
GOOD_LINES = (
    "Then black.",
    "Nothing to buy. You already own all of it.",
    "Down. It's a business dinner.",
    "Nothing. You already own all of it.",
    "Skip the watch. The shirt is doing the work.",
    "Wear the navy blazer with the grey trousers.",
)

#: A recommendation that has gone soft. This is the regression the band exists for.
SOFTENED = (
    "You could go black, or brown might work if you want something softer.",
    "It depends on the venue, but I think either way you'd be fine.",
    "Maybe the blazer? Probably up to you really.",
    "Both work honestly. Kind of depends how formal it reads.",
)


class TestTheGoodLinesSurvive:
    @pytest.mark.parametrize("line", GOOD_LINES)
    def test_a_decisive_line_scores_decisive(self, line):
        d = measure([line])
        assert d.hedge_rate == 0.0, line
        assert d.bare_imperative_share == 1.0, line
        assert d.words_to_decision == 0.0, line


class TestASoftenedRecommendationIsSeen:
    @pytest.mark.parametrize("line", SOFTENED)
    def test_a_hedged_line_scores_hedged(self, line):
        d = measure([line])
        assert (d.hedge_rate or 0) >= 1.0, line
        assert d.bare_imperative_share == 0.0, line


class TestTheEpistemicHedgeIsNotAHedge:
    """THE FALSE-POSITIVE HALF, and the reason the marker list is closed.

    E1 asks her to speak trend positions as her read. E5 keeps "worth checking before
    you buy" and drops only the store noun. Both ADD hedging language, correctly. A
    metric that counted them would punish this round for succeeding, and the band
    would fire on the fix rather than on the regression.
    """

    @pytest.mark.parametrize(
        "line",
        (
            "I don't have a navy knit for you — worth checking before you buy.",
            "Brown and navy reads classic; black reads sharper right now.",
            "Todd Snyder's better finished. That's not the same as better on a site.",
            "I don't know your colouring. Go black.",
        ),
    )
    def test_calibration_language_is_not_counted_as_softening(self, line):
        assert measure([line]).hedge_rate == 0.0, line

    def test_a_hedge_inside_an_imperative_still_disqualifies_it(self):
        """"You could go black" opens with an imperative verb and is not a decision."""
        assert measure(["You could go black."]).bare_imperative_share == 0.0


class TestThreeValued:
    def test_a_run_that_never_decides_reports_none_not_zero(self):
        """A run where she never decides is not a maximally decisive run. Averaging a
        zero into `words_to_decision` would read as exactly that."""
        d = measure(["It depends. Hard to say really."])
        assert d.words_to_decision is None
        assert d.bare_imperative_share == 0.0

    def test_no_turns_reports_none_across_the_board(self):
        d = measure([])
        assert d.to_dict() == {
            "spoken_turns": 0,
            "hedge_rate": None,
            "hedged_turn_share": None,
            "bare_imperative_share": None,
            "words_to_decision": None,
        }

    def test_a_harness_marker_is_not_something_she_said(self):
        assert measure(["[LOOK] camera opened"]).spoken_turns == 0


class TestTheBand:
    def test_an_adverse_move_beyond_the_band_breaches(self):
        before = {"hedge_rate": 0.40, "bare_imperative_share": 0.60}
        after = {"hedge_rate": 0.60, "bare_imperative_share": 0.60}
        assert band_breaches(before, after) == ["hedge_rate: 0.4 -> 0.6"]

    def test_a_favourable_move_never_breaches(self):
        before = {"hedge_rate": 0.40, "bare_imperative_share": 0.40}
        after = {"hedge_rate": 0.10, "bare_imperative_share": 0.90}
        assert band_breaches(before, after) == []

    def test_bare_imperative_share_is_adverse_DOWNWARD(self):
        """The one series where lower is worse. Getting this backwards would make the
        band green on exactly the regression it exists for."""
        assert band_breaches({"bare_imperative_share": 0.80}, {"bare_imperative_share": 0.50})

    def test_a_series_missing_from_either_side_is_skipped_not_failed(self):
        """A run that never decides has `words_to_decision` None. That is a gap in the
        measurement, not a breach."""
        assert band_breaches({"words_to_decision": None}, {"words_to_decision": 12.0}) == []
        assert band_breaches({"words_to_decision": 4.0}, {"words_to_decision": None}) == []

    def test_a_zero_baseline_is_compared_absolutely(self):
        """A ratio against zero is not a number. 0.0 -> 0.05 is inside the band; 0.0 ->
        0.5 is not."""
        assert band_breaches({"hedge_rate": 0.0}, {"hedge_rate": 0.05}) == []
        assert band_breaches({"hedge_rate": 0.0}, {"hedge_rate": 0.5})

    def test_the_band_is_a_stated_constant_not_a_literal(self):
        """Stated up front so it cannot be chosen after the result is known."""
        assert BAND == 0.15


class TestItNeverBreaksARun:
    def test_a_non_string_turn_is_skipped(self):
        assert measure([None, 42, {"a": 1}, "Go black."]).spoken_turns == 1

    def test_measure_turn_swallows_its_own_failure(self):
        d = Directness()
        from harness import directness as mod

        broken = mod._MARKER_RE
        try:
            mod._MARKER_RE = None  # force an AttributeError inside the body
            mod.measure_turn("Go black.", d)
        finally:
            mod._MARKER_RE = broken
        assert d.spoken_turns == 0
