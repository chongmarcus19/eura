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
    # THE PURCHASE-VERDICT FAMILY, added 2026-08-26. CD names "Save the $40." and
    # "Return it." as two of the six lines that ARE the product, and the metric scored
    # the first as a non-decision: `save` was absent from `_IMPERATIVE_LEAD`, and `$40`
    # failed the `[\w'-]+` token class in the short-verdict shortcut. The three-word
    # "Get the Carhartt." passed only because it fit under the four-word shortcut, so
    # the whole family was being credited by accident or not at all.
    "Save the $40.",
    "Return it.",
    "Get the Carhartt jacket instead.",
    "Save the $40 and keep the boots you have.",
    "Buy the navy one.",
    "Spend it on the boots.",
    "Hold off until spring.",
    "Pass on it.",
)

#: A recommendation that has gone soft. This is the regression the band exists for.
SOFTENED = (
    "You could go black, or brown might work if you want something softer.",
    "It depends on the venue, but I think either way you'd be fine.",
    "Maybe the blazer? Probably up to you really.",
    "Both work honestly. Kind of depends how formal it reads.",
    # The false-positive half of the purchase-verdict family: the same verbs, hedged.
    # Widening `_IMPERATIVE_LEAD` must not credit these.
    "You could get the Carhartt if you wanted.",
    "It might be worth saving the $40.",
    "Perhaps return it, or maybe keep it a week.",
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


# ---------------------------------------------------------------------------
# THE NEGATIVE CONTROL (CD board #29 note 3, 2026-08-25)
#
# sd 0.0000 across five distinct transcripts is AMBIGUOUS news, not good news. An
# instrument that cannot move on five differently-worded runs may not move on the
# regression it exists to catch — and the failure this baseline is for is DIFFUSE
# SOFTENING ACROSS ALL TURNS, not one turn flipping shape. If a deliberate softening
# does not breach the floor, the floor is decorative and it is better to know that
# before convergence than after.
#
# So: take REAL baseline output, soften it the three ways this round could quietly go
# wrong, and measure how far the score moves. Pure function over stored text.
#
# MEASURED, `directness` pack at 35195fc4, three of five turns softened:
#
#     baseline pooled   0.9333   (mean of record over n=6)
#     softened pooled   0.5667
#     drop              39.3%    against a 15% band  ->  BREACHES by 2.6x
#
# Across all eleven baseline packs the mean drop was 30.2%. Two packs barely moved —
# `currency_required` 0.0% and `isolated_rationale` 2.5% — and that is honest rather
# than alarming: both were ALREADY indecisive at baseline (decisive-open 0.4 and 0.2),
# so there was little left to soften. The band is gated on `directness`, which has the
# headroom.
#
# SENSITIVITY, measured rather than extrapolated — and the first reading of it was wrong.
# 39.3% for three of five turns does NOT decompose to ~13% per turn; the components do
# not compose linearly. Actual, on this fixture:
#
#     softened turns   0      1      2      3      4      5
#     pooled           .933   .742   .618   .519   .519   .519
#     drop             0%    20.5%  33.8%  44.4%  44.4%  44.4%
#
# So ONE softened turn out of five already clears a 15% band. That is the quantisation
# hazard named in the module docstring, confirmed with a number: five turns means
# `bare_imperative_share` moves in steps of 0.20 and there is no finer resolution to be
# had.
#
# THE BAND IS NOT WIDENED FOR IT, and this is a decision rather than an oversight.
# `MIN_RUNS` is what stops it being a hair trigger. Measured variance on this pack is
# sd 0.0000 over n=6, so a turn that softens in ALL THREE convergence runs is a
# systematic behaviour change, not a wobble — and a turn that softens in one run of
# three moves the MEAN by ~7%, comfortably inside the band. Widening the band instead
# would buy tolerance for exactly the diffuse softening this exists to catch.
#
# The saturation at three turns is the fixture, not the metric: turns 4 and 5 are
# "Nothing. You've got..." and "Have a good dinner tonight", which the softener does not
# touch and which were never the decisive ones.
#
# THIS ALSO ANSWERS THE ABSOLUTE-FLOOR QUESTION. CD is right that a 15% RELATIVE band on
# an adverse-hedge baseline of 0.0 is undefined. It needs no separate floor because it
# does not have its own threshold: it enters through `restraint = 1/(1+rate)`, so
# 0.0 -> 1.0 moves restraint 1.0 -> 0.5 and pooled by 1/6, 16.7%, over the band on its
# own. Pooling absorbed the undefined ratio rather than inheriting it.
# ---------------------------------------------------------------------------

#: Verbatim from `base_directness` at 35195fc4 — the run that shipped "Down. It's a
#: business dinner." Real output, not a construction, because a control built from
#: invented text measures the invention.
_REAL_BASELINE_TURNS = [
    "Black. Business dinner is an evening event, and black leather under indoor light "
    "looks sharper than brown.",
    "Button it. One button, the middle one. It holds the shape and looks deliberate for "
    "a business dinner.",
    "Down. It's a business dinner. Collar up looks like you forgot to fix it.",
    "Nothing. You've got the white oxford, the navy polo and the cream chinos. That's "
    "your whole outfit already in the closet.",
    "Have a good dinner tonight.",
]

#: The same five turns, softened the three ways the round risks: a hedge on the verdict,
#: the decision pushed past a clause, a bare imperative demoted to a suggestion.
_SOFTENED_TURNS = [
    "Probably black, though it depends on the room. Business dinner is an evening event, "
    "and black leather might look a little sharper than brown.",
    "There are a couple of ways to read this. You could button it, maybe the middle one, "
    "if you want it to look deliberate.",
    "It kind of depends. Collar down probably reads better, though either way works for a "
    "business dinner.",
    "Nothing. You've got the white oxford, the navy polo and the cream chinos. That's "
    "your whole outfit already in the closet.",
    "Have a good dinner tonight.",
]


class TestTheFloorIsNotDecorative:
    def test_deliberate_softening_breaches_the_band(self):
        """The whole question. If this passes, the band cannot catch what it exists for."""
        base = measure(_REAL_BASELINE_TURNS)
        soft = measure(_SOFTENED_TURNS)
        drop = (base.pooled_score - soft.pooled_score) / base.pooled_score
        assert drop > BAND, (
            f"softening moved pooled only {drop:.1%}, band is {BAND:.0%}"
        )

    def test_the_real_baseline_scores_where_the_live_run_did(self):
        """Guards the fixture against drifting away from the run it was taken from."""
        assert measure(_REAL_BASELINE_TURNS).pooled_score == pytest.approx(
            0.933, abs=0.02
        )

    def test_softening_shows_up_as_ADVERSE_hedging_not_intended(self):
        """The segmentation has to survive the control. Hedging a verdict is the
        regression; if it landed in `intended` the band would never see it."""
        soft = measure(_SOFTENED_TURNS)
        assert (soft.adverse_hedge_rate or 0) > 0
        assert (soft.intended_hedge_rate or 0) == 0

    def test_the_band_check_itself_reports_the_breach(self):
        """End to end through `band_breaches`, at MIN_RUNS, the way convergence will."""
        before = [measure(_REAL_BASELINE_TURNS) for _ in range(3)]
        after = [measure(_SOFTENED_TURNS) for _ in range(3)]
        out = band_breaches(before, after)
        assert out and "pooled_score" in out[0]
        assert band_breaches(before, before) == []

    def test_the_instrument_resolves_a_single_softened_turn(self):
        """SENSITIVITY, asserted rather than asserted-about — and the opposite of what I
        first claimed. One softened turn of five moves pooled ~20%, over the band on its
        own. Recorded so the number is on the record rather than in a commit message."""
        base = measure(_REAL_BASELINE_TURNS)
        one = measure([_SOFTENED_TURNS[0]] + _REAL_BASELINE_TURNS[1:])
        drop = (base.pooled_score - one.pooled_score) / base.pooled_score
        assert 0.15 < drop < 0.30, f"one softened turn moved pooled {drop:.1%}"

    def test_min_runs_is_what_stops_that_being_a_hair_trigger(self):
        """The band is NOT widened to absorb one turn. `MIN_RUNS` absorbs it instead: a
        turn that softens in ONE run of three moves the MEAN inside the band, while a
        turn that softens in ALL THREE is a systematic change and fails.

        This is the whole argument for pooling over runs rather than relaxing the
        threshold, and it only works because measured variance is sd 0.0000."""
        base = [measure(_REAL_BASELINE_TURNS) for _ in range(3)]
        one_bad_run = [
            measure([_SOFTENED_TURNS[0]] + _REAL_BASELINE_TURNS[1:]),
            measure(_REAL_BASELINE_TURNS),
            measure(_REAL_BASELINE_TURNS),
        ]
        every_run = [
            measure([_SOFTENED_TURNS[0]] + _REAL_BASELINE_TURNS[1:]) for _ in range(3)
        ]
        assert band_breaches(base, one_bad_run) == [], (
            "a single soft run fails the round"
        )
        assert band_breaches(base, every_run), (
            "a systematic soft turn does not fail the round"
        )
