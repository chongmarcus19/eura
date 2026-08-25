"""X1/X5 (2026-08-25) — a run's status, and what its numbers may be used for.

X5. "All runs completed" is not a status, and the 08-25 batch reported it while four of
fourteen runs had fallen back mid-conversation and at least one was contaminated by a
concurrent same-persona run. A reader could not tell a clean run from one that merely
finished.

X1. And a fallback invalidates the RUN, not the turn. The existing per-turn caveat gets
this wrong: after a fallback the synthetic user goes on responding to recommendations
that were never delivered — preppy styling, navy overshirts, cream chinos that exist
only in its plan. Qwen is following a script, not the visible conversation.

Which does not make the run worthless, and the two-sided classification is the point:
invalid for naturalness and direct-answer scoring, VALID for adversarial state testing,
because the state layer is still being driven by real utterances through the real
controller.
"""

import dataclasses

import pytest

from harness.coach_scorecard import CoachScorecard


def card(**kw) -> CoachScorecard:
    required = {
        f.name: ""
        for f in dataclasses.fields(CoachScorecard)
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    }
    c = CoachScorecard(**required)
    c.turns = 6
    c.answered = 6
    for k, v in kw.items():
        setattr(c, k, v)
    return c


class TestTheSevenStatuses:
    def test_a_clean_run(self):
        assert card().run_status() == CoachScorecard.STATUS_VALID

    def test_an_extraction_fallback(self):
        assert card(extraction_fallbacks=1).run_status() == CoachScorecard.STATUS_FALLBACK

    def test_session_contamination(self):
        assert card(session_contaminated=True).run_status() == CoachScorecard.STATUS_CONTAMINATED

    def test_no_transcript(self):
        assert card(turns=0).run_status() == CoachScorecard.STATUS_NO_TRANSCRIPT

    def test_a_product_gate_failure(self):
        assert card(malformed_turns=[2]).run_status() == CoachScorecard.STATUS_PRODUCT_FAIL

    def test_turns_that_never_reached_the_model(self):
        assert card(infra_fallback_turns=[3]).run_status() == CoachScorecard.STATUS_HARNESS_FAIL

    def test_an_evaluator_failure_is_reachable(self):
        """The exception path. A scorecard that cannot compute its own status must say
        so rather than return a clean one — the failure mode this whole item is about."""

        class Explodes:
            def __bool__(self):
                raise RuntimeError("scorecard field is not what the grader assumed")

        c = card()
        c.infra_fallback_turns = Explodes()
        assert c.run_status() == CoachScorecard.STATUS_EVALUATOR_FAIL


class TestPrecedence:
    def test_contamination_outranks_a_fallback(self):
        """Nothing measured in a contaminated run is about this conversation, including
        the fact that it fell back."""
        c = card(session_contaminated=True, extraction_fallbacks=2)
        assert c.run_status() == CoachScorecard.STATUS_CONTAMINATED

    def test_a_missing_transcript_outranks_everything(self):
        c = card(turns=0, session_contaminated=True, malformed_turns=[1])
        assert c.run_status() == CoachScorecard.STATUS_NO_TRANSCRIPT

    def test_a_product_failure_outranks_a_fallback(self):
        """A gate that fired on a turn that DID reach the model is a real finding, and
        noise elsewhere does not excuse it — the same rule `gate()` already follows."""
        c = card(malformed_turns=[2], extraction_fallbacks=1)
        assert c.run_status() == CoachScorecard.STATUS_PRODUCT_FAIL


class TestWhatTheNumbersMayClaim:
    @pytest.mark.parametrize(
        "kw",
        [
            {"extraction_fallbacks": 1},
            {"session_contaminated": True},
            {"infra_fallback_turns": [3]},
            {"turns": 0},
        ],
    )
    def test_an_invalid_run_licenses_no_naturalness_metric(self, kw):
        assert not card(**kw).metrics_licensed()

    def test_a_clean_run_licenses_them(self):
        assert card().metrics_licensed()

    def test_a_product_failure_still_licenses_them(self):
        """A run that FAILED a product gate is a valid measurement OF that failure. The
        gate fired on turns that really happened."""
        assert card(malformed_turns=[2]).metrics_licensed()

    def test_an_unlicensed_rate_serialises_as_none_not_zero(self):
        """PRESENT-vs-ZERO, one level up. "The run cannot be scored on this" and "the
        run scored 0.0" are different findings and were rendered identically."""
        c = card(extraction_fallbacks=1, direct_questions=4, direct_answers=0)
        assert c.to_dict()["direct_answer_rate"] is None

    def test_a_licensed_zero_still_serialises_as_zero(self):
        """The other half. Suppressing a real 0.0 would be the same defect inverted."""
        c = card(direct_questions=4, direct_answers=0)
        assert c.to_dict()["direct_answer_rate"] == 0.0


class TestTheCaveatIsRendered:
    def test_a_fallback_run_says_what_it_forbids_and_what_it_still_proves(self):
        text = card(extraction_fallbacks=1).status_caveat()
        assert "INVALID for naturalness" in text
        assert "VALID for adversarial state testing" in text

    def test_a_clean_run_carries_no_caveat(self):
        assert card().status_caveat() == ""

    def test_the_status_reaches_the_rendered_card(self):
        """A value computed and never surfaced is the documented failure mode in this
        repo's own design log. The status has to be in what a reader opens."""
        assert "run status" in card().render()

    def test_the_status_reaches_the_serialised_card(self):
        d = card(extraction_fallbacks=1).to_dict()
        assert d["run_status"] == CoachScorecard.STATUS_FALLBACK
        assert d["metrics_licensed"] is False
        assert d["status_caveat"]
