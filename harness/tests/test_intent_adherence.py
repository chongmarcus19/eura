"""W2 — the governing defect, measured per act.

THE FIXTURE THAT MATTERS is the six symptoms from the board, verbatim. If this instrument
passes any of them it is measuring something other than the defect; if it fails any of the
same turns done RIGHT it will get relaxed until it says nothing. Both directions are
asserted, and the second is the one that keeps the first honest.

TWO BUGS THIS SUITE FOUND ON ITS FIRST RUN, both recorded as fixtures below:

  * The baseline doubt turn PASSED. "This works — the graphic is doing exactly what it
    needs to. Do you wear a watch?" matched the diagnosis frame on "the graphic is doing",
    because a positive read and a negative read share their grammar. Re-affirmation is now
    dispositive and checked first, which is also what Marcus's ruling says.
  * A correct focal answer FAILED. "and the shoes?" answered with "the sneakers are pulling
    it casual — try a boot" names neither "shoes" nor anything like it. Matching moved to
    production's own `slot_of`, which already folds shoe/boot/sneaker/loafer to `feet`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from harness.intent_adherence import ACTS_MEASURED, addressed, measure

# The backend is not on the path by default — the harness takes no backend imports, and
# `harness/intent_adherence.py` keeps that line by taking its classifier by INJECTION. This
# suite is the one place both halves have to meet, so it reaches for the backend the same
# way `test_photo_harness` does rather than inventing a second mechanism.
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend"))

pytest.importorskip("controller.coaching_keywords", reason="needs the backend on the path")

from controller.coaching_keywords import classify_act, focal_target, occasion_scope  # noqa: E402
from services.mart.reference_card import slot_of  # noqa: E402


def _score(said: str, spoken: str):
    return addressed(
        spoken,
        classify_act(said),
        focal=focal_target(said),
        occasion=occasion_scope(said),
        slot_of=slot_of,
    )


#: The six symptoms, verbatim from the board, with what the report recorded her saying.
SYMPTOMS = [
    ("what would you change", "That jacket's doing everything — the crop gives you a clean shape."),
    ("and the shoes?", "The bomber is the piece here. It's got enough personality."),
    ("would you change anything for brunch specifically", "Honestly this is working. The shirt is doing a lot."),
    ("hm, i'm not sure about it", "This works — the graphic is doing exactly what it needs to. Do you wear a watch?"),
    ("let me try something else", "Yeah, lock it in. Grab your wallet and keys."),
]


class TestTheSixSymptoms:
    @pytest.mark.parametrize("said,spoken", SYMPTOMS)
    def test_every_recorded_failure_is_measured_as_one(self, said, spoken):
        assert _score(said, spoken) is False, f"{said!r} scored as addressed"

    def test_the_closing_symptom_is_out_of_scope_rather_than_a_pass(self):
        """"that's helpful, thanks" answered with "anything else?" is W3's finding, not
        W2's. UNMEASURED, not passed — a turn we cannot grade must not inflate the rate,
        which is how `subtask_coverage` came to read complete on runs covering nothing."""
        assert _score("that's helpful, thanks", "Anything else you want to work through?") is None


class TestTheSameTurnsDoneRight:
    """The direction that keeps the metric honest. A metric whose failures are mostly
    correct behaviour points at good turns and asks for them to be fixed."""

    @pytest.mark.parametrize(
        "said,spoken",
        [
            ("what would you change", "Swap the sneakers for brown loafers."),
            ("what would you change", "Nothing — the proportions are already right."),
            ("and the shoes?", "The sneakers are pulling it casual — try a boot."),
            ("and the shoes?", "I didn't get a clear look at them. Show me again."),
            ("would you change anything for brunch specifically", "For brunch, lose the blazer. Too much for the room."),
            ("hm, i'm not sure about it", "The chinos are too wide — that's what's throwing it."),
            ("hm, i'm not sure about it", "What's not sitting right?"),
            ("let me try something else", "Fair enough — what are you thinking?"),
        ],
    )
    def test_a_real_answer_is_measured_as_one(self, said, spoken):
        assert _score(said, spoken) is True, f"{spoken!r} scored as a miss"


class TestTheTwoBugsTheFixtureFound:
    def test_a_positive_read_does_not_pass_as_a_diagnosis(self):
        """"the graphic IS DOING exactly what it needs to" matched the diagnosis frame that
        "the chinos are DOING nothing" matches. Only the affirmation separates them."""
        assert _score("hm, i'm not sure about it", "The graphic is doing exactly what it needs to.") is False

    def test_a_sibling_garment_answers_the_focal_query(self):
        """`slot_of` folds shoe/boot/sneaker/loafer to `feet`. Without it, the best possible
        answer to "and the shoes?" scores as a miss."""
        assert _score("and the shoes?", "Try a loafer instead.") is True

    def test_a_different_slot_does_not(self):
        """The negative control for the line above — if any garment counted, the metric
        would pass the symptom it exists to catch."""
        assert _score("and the shoes?", "The jacket is the piece here.") is False


class TestTheOccasionModifier:
    def test_a_change_without_the_occasion_is_a_half_answer(self):
        """"Would you change anything FOR BRUNCH SPECIFICALLY" needs both. Passing on the
        change alone is the half-answer the baseline gave."""
        assert _score("would you change anything for brunch specifically", "Swap the sneakers for loafers.") is False

    def test_a_change_that_names_the_occasion_passes(self):
        assert _score("would you change anything for brunch specifically", "For brunch, swap in loafers.") is True


class TestTheRollUp:
    class _Turn:
        def __init__(self, said, eura):
            self.said, self.eura = said, eura

    def _run(self, rows):
        return measure(
            [self._Turn(s, e) for s, e in rows], classify_act, focal_target, occasion_scope, slot_of
        )

    def test_it_reports_per_act_and_never_only_pooled(self):
        """A pooled 40% that is really 5%/70%/40% sends the work at the wrong act. The
        pooled figure exists so a report can quote one number and is NAMED so nobody gates
        on it."""
        out = self._run(SYMPTOMS).to_dict()
        assert set(out["by_act"]) == {"change_request", "focal_query", "doubt", "rejection"}
        assert "overall_rate_do_not_gate_on_this" in out
        assert all(row["rate"] == 0.0 for row in out["by_act"].values())

    def test_the_baseline_transcript_scores_near_zero_not_near_one(self):
        """The first thing to check on any new instrument: if it reports 95% on the turns
        the round called broken, it is broken."""
        out = self._run(SYMPTOMS).to_dict()
        assert out["overall_rate_do_not_gate_on_this"] == 0.0
        assert out["measured_turns"] == 5

    def test_misses_carry_the_turn_so_a_reader_can_check_it(self):
        """Read transcripts, not scorecards. A count with no line attached is a number
        nobody can verify."""
        miss = self._run(SYMPTOMS).to_dict()["misses"][0]
        assert miss["said"] and miss["eura"] and miss["act"]

    def test_an_unmeasured_act_does_not_enter_the_denominator(self):
        out = self._run([("that's helpful, thanks", "Anything else?")]).to_dict()
        assert out["measured_turns"] == 0
        assert out["overall_rate_do_not_gate_on_this"] is None

    def test_every_measured_act_is_declared(self):
        assert ACTS_MEASURED == {"focal_query", "change_request", "doubt", "rejection"}


class TestItReachesTheScorer:
    def test_the_field_arrives_with_real_per_act_counts(self):
        """The end-to-end assertion the plan requires of every new metric — not that it is
        computed, but that it reaches the scorer with a value."""
        from harness.coach_loop import CoachRun, CoachTurn
        from harness.coach_scorecard import score_coach_run

        run = CoachRun(persona_id="p", user_id="t")
        run.turns = [CoachTurn(n=i + 1, said=s, eura=e) for i, (s, e) in enumerate(SYMPTOMS)]
        card = score_coach_run(run)
        assert card.intent_adherence is not None, "intent_adherence never reached the scorer"
        d = card.to_dict()["intent_adherence"]
        assert d["measured_turns"] == 5
        assert d["by_act"]["focal_query"]["rate"] == 0.0
        assert "intent adherence" in card.render()
