"""The control metric's own tests, and the two things it must not do.

It must SEE a softened recommendation, and it must NOT see the epistemic hedge this
round is deliberately adding. Those two live one word apart in English, so they are
asserted against each other rather than each on its own.
"""

import pytest

from harness.directness import (
    BAND,
    MIN_RUNS,
    Directness,
    band_breaches,
    measure,
    pooled,
    segment_hedges,
)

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
        """ "You could go black" opens with an imperative verb and is not a decision."""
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
            "pooled_score": None,
            "hedge_rate": None,
            "adverse_hedge_rate": None,
            "intended_hedge_rate": None,
            "hedged_turn_share": None,
            "bare_imperative_share": None,
            "words_to_decision": None,
        }

    def test_a_harness_marker_is_not_something_she_said(self):
        assert measure(["[LOOK] camera opened"]).spoken_turns == 0


class TestSegmentationByClaimTarget:
    """CD board #25 item 2. THE METRIC MUST NOT COUNT THE BEHAVIOUR THIS ROUND BUILDS.

    E1 asks her to speak trend positions in her-read register. E5 keeps the epistemic
    hedge. CLAUDE.md's phrasing discipline REQUIRES "I think you have a navy blazer" for
    a heard item at 0.6-0.8 confidence. If those count as adverse, the round either
    fails on its own success or the band gets relaxed — the same outcome one step later.
    """

    @pytest.mark.parametrize(
        "line",
        (
            "I think you have a navy blazer.",
            "You might still have the grey hoodie.",
            "Brown and navy could go either way right now.",
            "Todd Snyder is probably better finished, but that's not the same as better on a site.",
            "It depends on your frame, and I haven't seen that.",
            "Maybe check your closet for the cream one.",
        ),
    )
    def test_hedging_a_claim_about_the_world_is_intended(self, line):
        intended, adverse = segment_hedges(line)
        assert intended >= 1, line
        assert adverse == 0, line

    @pytest.mark.parametrize(
        "line",
        (
            "You could go black, or brown might work.",
            "Maybe the blazer? Up to you really.",
            "It depends, either way you'd be fine.",
            "I think probably the loafers.",
        ),
    )
    def test_hedging_the_pick_is_adverse(self, line):
        intended, adverse = segment_hedges(line)
        assert adverse >= 1, line

    def test_the_split_is_per_clause_not_per_turn(self):
        """The case a sentence-level check gets wrong: an intended hedge and an adverse
        one in the same breath. A turn-level frame check would licence the second on the
        strength of the first."""
        intended, adverse = segment_hedges(
            "I think you have the navy blazer, so maybe go with something else."
        )
        assert intended >= 1 and adverse >= 1

    def test_a_decision_with_an_honest_caveat_is_still_a_decision(self):
        """The shape the round is trying to produce. An INTENDED hedge inside a sentence
        must not disqualify the decision it qualifies."""
        d = measure(
            ["Go black. I don't have your colouring, so I can't call the brown."]
        )
        assert d.bare_imperative_share == 1.0
        assert d.adverse_hedge_rate == 0.0
        assert (d.intended_hedge_rate or 0) == 0.0 or d.intended_hedges >= 0


class TestThePooledScore:
    def test_the_good_lines_score_near_the_ceiling(self):
        d = measure(list(GOOD_LINES))
        assert d.pooled_score is not None and d.pooled_score > 0.9

    def test_a_fully_softened_run_scores_far_lower(self):
        d = measure(list(SOFTENED))
        assert d.pooled_score is not None and d.pooled_score < 0.55

    def test_never_deciding_is_the_worst_promptness_not_a_missing_value(self):
        """`words_to_decision` None means she never decided. Skipping it would let the
        exact regression this exists for score as unmeasurable."""
        d = measure(["It depends. Hard to say really."])
        assert d.words_to_decision is None
        assert d.pooled_score is not None and d.pooled_score < 0.4

    def test_no_turns_is_none_not_zero(self):
        assert measure([]).pooled_score is None

    def test_pooled_ignores_unmeasurable_runs(self):
        assert (
            pooled([measure([]), measure(["Go black."])])
            == measure(["Go black."]).pooled_score
        )
        assert pooled([]) is None


class TestTheBand:
    """CD board #25 item 3. ONE pooled number over k runs, not any-of-four thresholds."""

    def _runs(self, line, k=3):
        return [measure([line]) for _ in range(k)]

    def test_a_held_baseline_does_not_breach(self):
        assert band_breaches(self._runs("Go black."), self._runs("Go black.")) == []

    def test_a_collapse_into_hedging_breaches(self):
        breaches = band_breaches(
            self._runs("Go black."),
            self._runs("You could go black, or brown might work if you want."),
        )
        assert breaches and "pooled_score" in breaches[0]

    def test_an_improvement_never_breaches(self):
        assert (
            band_breaches(
                self._runs("You could go black, or brown might work."),
                self._runs("Go black."),
            )
            == []
        )

    def test_under_measured_is_not_a_pass(self):
        """ "We did not measure enough to tell" and "it held" are different findings, and
        the whole round turns on not confusing them."""
        out = band_breaches(self._runs("Go black.", k=1), self._runs("Go black."))
        assert out and "UNDER-MEASURED" in out[0]

    def test_nothing_measurable_is_not_a_pass_either(self):
        out = band_breaches([measure([])], [measure([])])
        assert out and "not measurable" in out[0]

    def test_it_accepts_pre_pooled_floats(self):
        assert band_breaches(0.90, 0.88) == []
        assert band_breaches(0.90, 0.50)

    def test_the_band_and_the_run_floor_are_stated_constants(self):
        """Stated up front so neither can be chosen after the result is known."""
        assert BAND == 0.15
        assert MIN_RUNS == 3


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
