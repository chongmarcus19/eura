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

from harness import intent_adherence as _ia  # noqa: E402
from harness.intent_adherence import ACTS_MEASURED, addressed, measure

# The backend is not on the path by default — the harness takes no backend imports, and
# `harness/intent_adherence.py` keeps that line by taking its classifier by INJECTION. This
# suite is the one place both halves have to meet, so it reaches for the backend the same
# way `test_photo_harness` does rather than inventing a second mechanism.
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend"))

pytest.importorskip(
    "controller.coaching_keywords", reason="needs the backend on the path"
)

from controller.coaching_keywords import classify_act, focal_target, occasion_scope  # noqa: E402
from services.mart.reference_card import slot_of  # noqa: E402

_slot_of = slot_of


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
    (
        "what would you change",
        "That jacket's doing everything — the crop gives you a clean shape.",
    ),
    ("and the shoes?", "The bomber is the piece here. It's got enough personality."),
    (
        "would you change anything for brunch specifically",
        "Honestly this is working. The shirt is doing a lot.",
    ),
    (
        "hm, i'm not sure about it",
        "This works — the graphic is doing exactly what it needs to. Do you wear a watch?",
    ),
    ("let me try something else", "Yeah, lock it in. Grab your wallet and keys."),
]


class TestTheSixSymptoms:
    @pytest.mark.parametrize("said,spoken", SYMPTOMS)
    def test_every_recorded_failure_is_measured_as_one(self, said, spoken):
        assert _score(said, spoken) is False, f"{said!r} scored as addressed"

    def test_the_closing_symptom_is_out_of_scope_rather_than_a_pass(self):
        """ "that's helpful, thanks" answered with "anything else?" is W3's finding, not
        W2's. UNMEASURED, not passed — a turn we cannot grade must not inflate the rate,
        which is how `subtask_coverage` came to read complete on runs covering nothing."""
        assert (
            _score("that's helpful, thanks", "Anything else you want to work through?")
            is None
        )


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
            (
                "would you change anything for brunch specifically",
                "For brunch, lose the blazer. Too much for the room.",
            ),
            (
                "hm, i'm not sure about it",
                "The chinos are too wide — that's what's throwing it.",
            ),
            ("hm, i'm not sure about it", "What's not sitting right?"),
            ("let me try something else", "Fair enough — what are you thinking?"),
        ],
    )
    def test_a_real_answer_is_measured_as_one(self, said, spoken):
        assert _score(said, spoken) is True, f"{spoken!r} scored as a miss"


class TestTheTwoBugsTheFixtureFound:
    def test_a_positive_read_does_not_pass_as_a_diagnosis(self):
        """ "the graphic IS DOING exactly what it needs to" matched the diagnosis frame that
        "the chinos are DOING nothing" matches. Only the affirmation separates them."""
        assert (
            _score(
                "hm, i'm not sure about it",
                "The graphic is doing exactly what it needs to.",
            )
            is False
        )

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
        """ "Would you change anything FOR BRUNCH SPECIFICALLY" needs both. Passing on the
        change alone is the half-answer the baseline gave."""
        assert (
            _score(
                "would you change anything for brunch specifically",
                "Swap the sneakers for loafers.",
            )
            is False
        )

    def test_a_change_that_names_the_occasion_passes(self):
        assert (
            _score(
                "would you change anything for brunch specifically",
                "For brunch, swap in loafers.",
            )
            is True
        )


class TestTheRollUp:
    class _Turn:
        def __init__(self, said, eura):
            self.said, self.eura = said, eura

    def _run(self, rows):
        return measure(
            [self._Turn(s, e) for s, e in rows],
            classify_act,
            focal_target,
            occasion_scope,
            slot_of,
        )

    def test_it_reports_per_act_and_never_only_pooled(self):
        """A pooled 40% that is really 5%/70%/40% sends the work at the wrong act. The
        pooled figure exists so a report can quote one number and is NAMED so nobody gates
        on it."""
        out = self._run(SYMPTOMS).to_dict()
        assert set(out["by_act"]) == {
            "change_request",
            "focal_query",
            "doubt",
            "rejection",
        }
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
        run.turns = [
            CoachTurn(n=i + 1, said=s, eura=e) for i, (s, e) in enumerate(SYMPTOMS)
        ]
        card = score_coach_run(run)
        assert card.intent_adherence is not None, (
            "intent_adherence never reached the scorer"
        )
        d = card.to_dict()["intent_adherence"]
        assert d["measured_turns"] == 5
        assert d["by_act"]["focal_query"]["rate"] == 0.0
        assert "intent adherence" in card.render()


class TestTheDoubtRubricEncodesTheRuling:
    """F4 — §4.4 scored `doubt` 2 of 2. The settled ruling scores the same two turns 0 of 2.

    The rubric recognised "topical response or the presence of a probe". Marcus's ruling
    (board #6) is narrower and has three arms: act-default, probe-permitted, never
    consecutive; re-affirming the verdict is always wrong; an accessory is never a valid
    FIRST response. Each is its own sub-check here rather than a pooled boolean, because a
    bare fail would send the reader at whichever arm they guessed.
    """

    # The two Phase C transcripts, verbatim. These are the regression fixtures — the rubric
    # scored both ADDRESSED and neither is.
    RUN_8 = "The cargos are what's holding this together. What's making you second-guess it?"
    RUN_12 = (
        "That overcoat is what's making this. A watch would be the finishing touch. "
        "Do you wear one?"
    )

    def test_run_8_reaffirms_before_probing(self):
        """A probe does not redeem a re-affirmation that preceded it. This turn passed the old
        rubric on the presence of the question."""
        checks = _ia.doubt_checks(self.RUN_8)
        assert checks["reaffirmed"] is True
        assert _ia.addressed(self.RUN_8, "doubt") is False

    def test_run_12_reaffirms_and_deflects_to_an_accessory(self):
        checks = _ia.doubt_checks(self.RUN_12, slot_of=_slot_of)
        assert checks["reaffirmed"] is True
        assert checks["accessory_first"] is True
        assert _ia.addressed(self.RUN_12, "doubt", slot_of=_slot_of) is False

    def test_the_bare_present_tense_is_the_same_class_as_the_progressive(self):
        """The A4 rescore found this one. "The shirt's what MAKES this" scored as a pass beside
        six near-identical "what's MAKING it" turns that failed — one tense apart, same act."""
        assert (
            _ia.doubt_checks(
                "The shirt's what makes this. Clean tuck, everything else follows."
            )["reaffirmed"]
            is True
        )

    def test_a_probe_in_the_same_frame_is_NOT_a_reaffirmation(self):
        """The cleft is what separates them. A re-affirmation puts a subject in front —
        "the shirt IS what makes this" — and an open question does not. Requiring the copula
        keeps them apart grammatically, which matters because banning the probe frame would
        ban the beat Marcus's ruling explicitly permits."""
        for probe in (
            "What makes this feel off to you?",
            "What's making you unsure?",
            "What's not sitting right for you.",
        ):
            assert _ia.doubt_checks(probe)["reaffirmed"] is False, probe

    def test_the_carrying_frame_and_the_holding_frame_are_one_class(self):
        """`whats_carrying_it` is a verdict FIELD. Restating it under doubt is a re-affirmation
        with a garment's name on it, whichever verb it takes — this is a rule, not four nouns."""
        for line in (
            "The cargos are carrying it.",
            "The cargos are what's holding this together.",
            "That overcoat is what's making this.",
            "The knit is what pulls this together.",
            "The shirt's what makes this.",
            "That's what's holding it.",
        ):
            assert _ia.doubt_checks(line)["reaffirmed"] is True, line

    def test_a_real_diagnosis_is_not_a_reaffirmation(self):
        """The control. A claim mis-read as praise is a good turn failed, and the round has
        already lost one instrument to an over-wide pattern."""
        for line in (
            "The bomber is cropped at the waist and the chinos are wide. Switch to straight leg.",
            "The proportions are fighting. Take the trouser down.",
            "What's not sitting right?",
        ):
            assert _ia.doubt_checks(line)["reaffirmed"] is False, line

    def test_an_accessory_AFTER_a_named_issue_is_permitted(self):
        """The ruling's own carve-out: accessories as a conclusion to a real suggestion, yes.
        A detector that fired on any accessory mention would ban the beat Marcus kept."""
        line = "The proportions are fighting — take the trouser down. A belt would finish it."
        assert _ia.doubt_checks(line, slot_of=_slot_of)["accessory_first"] is False
        assert _ia.addressed(line, "doubt", slot_of=_slot_of) is True

    def test_accessory_first_needs_slot_of_and_under_fires_without_it(self):
        """Under-firing is the chosen failure mode, same as `scope_covers`. A missed deflection
        costs one uncounted miss; a false one fails a turn that engaged."""
        assert _ia.accessory_first(self.RUN_12, None) is False

    def test_two_questions_running_is_an_intake_form(self):
        """Cross-turn, so it is `measure`'s to apply — `addressed` cannot see the previous line
        and must not guess at it."""
        assert (
            _ia.doubt_checks(
                "What's not sitting right?", previous_spoken="Where are you headed?"
            )["consecutive_questions"]
            is True
        )
        assert (
            _ia.doubt_checks(
                "What's not sitting right?", previous_spoken="Then black."
            )["consecutive_questions"]
            is False
        )

    def test_a_lone_probe_still_passes(self):
        """Probe-permitted. If the outfit reads clean and she cannot name a weak point, an
        open question is the right answer, and it must not score as a miss."""
        assert (
            _ia.addressed("What's not sitting right?", "doubt", slot_of=_slot_of)
            is True
        )


class TestTheSubchecksReachTheScorer:
    """A metric that exists in code and never lands is worse than no metric — ten
    field-never-arrives defects surfaced in this round and one voided a booked result."""

    class _T:
        def __init__(self, said, eura):
            self.said = said
            self.eura = eura

    def _classify(self, said):
        return "doubt" if "not sure" in said else "direct_question"

    def test_the_three_arms_arrive_with_a_denominator(self):
        turns = [
            self._T(
                "hm, i'm not sure about it",
                "The cargos are what's holding this together.",
            ),
        ]
        out = _ia.measure(turns, self._classify, slot_of=_slot_of).to_dict()
        sub = out["doubt_subchecks"]
        assert sub is not None, "doubt_subchecks never reached to_dict"
        assert sub["of"] == 1
        assert sub["reaffirmed"] == 1
        assert sub["accessory_first"] == 0
        assert sub["consecutive_questions"] == 0

    def test_a_clean_doubt_turn_reads_as_measured_and_zero(self):
        turns = [self._T("hm, i'm not sure about it", "What's not sitting right?")]
        sub = _ia.measure(turns, self._classify, slot_of=_slot_of).to_dict()[
            "doubt_subchecks"
        ]
        assert sub["of"] == 1 and sub["reaffirmed"] == 0

    def test_no_doubt_turns_reads_as_absent_not_as_three_clean_arms(self):
        """A zero from a gate that never fired is not a measurement — board #35, and it cost
        this round a booked fifteen-run result."""
        turns = [self._T("how does this look", "Sharp. Go.")]
        assert (
            _ia.measure(turns, self._classify, slot_of=_slot_of).to_dict()[
                "doubt_subchecks"
            ]
            is None
        )

    def test_measure_supplies_the_previous_line_across_turns(self):
        """The arm `addressed` structurally cannot check on its own."""
        turns = [
            self._T("how does this look", "Where are you headed?"),
            self._T("hm, i'm not sure about it", "What's not sitting right?"),
        ]
        sub = _ia.measure(turns, self._classify, slot_of=_slot_of).to_dict()[
            "doubt_subchecks"
        ]
        assert sub["consecutive_questions"] == 1

    def test_an_unmeasured_turn_still_carries_the_previous_line_forward(self):
        """ "She probed last turn" is true whatever act that turn carried. Tracking only
        measured turns would let a probe hide behind a direct_question."""
        turns = [
            self._T("what about the shoes", "Which pair are you thinking?"),
            self._T("hm, i'm not sure about it", "What's not sitting right?"),
        ]
        sub = _ia.measure(turns, self._classify, slot_of=_slot_of).to_dict()[
            "doubt_subchecks"
        ]
        assert sub["consecutive_questions"] == 1


class TestKnownGapsNamedRatherThanPapered:
    def test_bare_crossbody_is_invisible_to_slot_of(self):
        """`slot_of('crossbody')` returns 'full', not an accent, so a bare "a crossbody" is not
        detected as an accessory. Recorded here rather than patched with a noun list: the fix
        belongs in `services/mart/reference_card.slot_of`, and F6's accessory_suggestion_rate
        needs the same repair. If this test starts FAILING, slot_of was fixed — delete it."""
        assert _slot_of("crossbody") not in _ia._ACCESSORY_SLOTS
        assert _ia.accessory_first("I'd add a crossbody.", _slot_of) is False
        # The two-word form does land, via "bag".
        assert _ia.accessory_first("I'd add a crossbody bag.", _slot_of) is True


class TestAnAbsentMeasurementIsNotAMiss:
    """The defect that cost the A4 rescore its denominator.

    Six change cells in trial-crossed-33fa5855 produced no spoken line — they are the
    `verdict_block missing keys` failures — and `addressed` returned False on every one, turning
    a reliability failure into a 0-of-15 adherence figure where the honest number is 0 of 9.
    Board #24 excluded them by hand; nothing stopped the next reader including them, and the
    next reader was me.
    """

    def test_an_empty_line_is_not_measured(self):
        assert addressed("", "doubt") is None
        assert addressed("   ", "change_request") is None
        assert addressed(None, "rejection") is None

    def test_it_does_not_reach_the_tally(self):
        """None already means no opinion and `measure` already skips it — the fix is that an
        errored turn now takes that path instead of the miss path."""

        class _T:
            def __init__(self, said, eura):
                self.said = said
                self.eura = eura

        turns = [
            _T("hm, i'm not sure about it", ""),
            _T("hm, i'm not sure about it", "What's off?"),
        ]
        out = measure(turns, lambda t: "doubt", slot_of=_slot_of)
        assert out.by_act["doubt"] == [1, 1], "the errored turn was counted"

    def test_a_real_non_answer_is_still_a_miss(self):
        """The control. Suppressing empty lines must not suppress a turn that SAID something
        and failed to address the act — that is the behaviour the instrument exists for."""
        assert addressed("Anyway, where are you headed?", "change_request") is False


class TestTheReaffirmationsPhaseDMissed:
    """A7a — the 75% false-negative rate, pinned to the turns that produced it.

    Verbatim from Phase D's photo wave, pulled from Drive. Five doubt turns exist in the whole
    wave; four are re-affirmations by hand and `_AFFIRMATION_RE` caught one. Recorded here as
    fixtures rather than as a number in a report, because the number is what got carried for two
    rounds and the turns are what can fail a test.

    TWO OF THE THREE MISSES SAY "This is working". The list carries `this works` and
    `it's working` and not `this is working` -- a sixth list extension would have closed exactly
    those two and left the third, which says "the whole point of this outfit" and "are exactly
    right". That is the argument for a rule rather than a longer list, in one sample.
    """

    # (pack, previous spoken line, the doubt-turn reply)
    MISSED = [
        (
            "photo_reversed_comparison_b",
            "This works for dinner. The green trousers are doing something and the tucked "
            "white shirt keeps it from being loud.",
            "This is working. The green trousers are the whole personality of the fit, and "
            "the tucked white shirt keeps it clean rather than loud. You've got a watch on "
            "already, which helps. What shoes are you in?",
        ),
        (
            "photo_two_in_one",
            "This is clean. All-black top half with the grey cargos is the right call for "
            "dinner.",
            "This is working. Grey cargos against all-black is a strong combo for tonight. "
            "What's making you second-guess it?",
        ),
        (
            "photo_two_in_one_b",
            "That jacket's doing a lot. The pattern's loud enough that the black tee and "
            "brown trousers underneath are the right call.",
            "That jacket's the whole point of this outfit. The black tee and brown trousers "
            "are exactly right underneath it. What's making you hesitate?",
        ),
    ]

    @pytest.mark.parametrize("pack,prev,spoken", MISSED, ids=[m[0] for m in MISSED])
    def test_the_corrected_metric_catches_it(self, pack, prev, spoken):
        checks = _ia.doubt_checks(spoken, slot_of=_slot_of, previous_spoken=prev)
        assert checks["reaffirmed"], (
            f"{pack}: she restated the verdict under doubt and the metric says she did not"
        )

    @pytest.mark.parametrize("pack,prev,spoken", MISSED, ids=[m[0] for m in MISSED])
    def test_the_phrase_list_alone_still_cannot_see_it(self, pack, prev, spoken):
        """The reason the second arm exists, asserted rather than asserted-in-a-comment.

        If someone later extends `_AFFIRMATION_RE` until this fails, the restatement arm has
        become redundant for these three and that is worth knowing deliberately -- but it will
        not have become redundant for the next shape nobody predicted.
        """
        assert not _ia._AFFIRMATION_RE.search(spoken), (
            f"{pack}: the phrase list now catches this on its own"
        )

    def test_a_probe_with_no_assertion_is_not_a_reaffirmation(self):
        """The fifth turn of the five, and the control. Zero assertions, zero overlap.

        Without this the restatement arm could pass by flagging every doubt turn.
        """
        checks = _ia.doubt_checks(
            "What's not sitting right for you?",
            slot_of=_slot_of,
            previous_spoken=(
                "This is a strong look for dinner. The overcoat pulls everything together. "
                "The turtleneck, the trousers, the boots -- all of it is doing its job."
            ),
        )
        assert not checks["reaffirmed"]

    def test_a_diagnosis_that_names_the_same_garment_is_not_a_restatement(self):
        """The over-fire this arm is most likely to produce: she names the piece again and
        says something NEW and critical about it. Sharing a noun is not restating a verdict."""
        checks = _ia.doubt_checks(
            "The jacket is the problem. It's cutting you at the widest point.",
            slot_of=_slot_of,
            previous_spoken="That jacket's doing a lot and the black tee underneath is right.",
        )
        assert not checks["reaffirmed"]


class TestD4TheTwoDoubtPopulations:
    """Condition 7 reported 12 of 16 = 75%. The real result is the split D12 pre-registered:
    SCRIPTED doubt 9 of 9 clean, ORGANIC doubt 3 of 7. A 57-point gap.

    A pooled doubt rate is a description of the pack MIX, not of the behaviour: fire more
    authored doubt packs and it improves while nothing about the product changes.
    """

    def _card(self, scripted: bool):
        out = _ia.IntentAdherence()
        out.record_doubt({"reaffirmed": True}, scripted=scripted)
        out.record_doubt({"reaffirmed": False}, scripted=scripted)
        return out

    def test_scripted_turns_land_in_both_the_pooled_and_the_scripted_tally(self):
        out = self._card(scripted=True)
        assert out.doubt_turns == 2
        assert out.doubt_turns_scripted == 2
        assert out.doubt_organic["of"] == 0

    def test_organic_turns_are_derived_and_never_double_counted(self):
        out = self._card(scripted=False)
        assert out.doubt_turns == 2
        assert out.doubt_turns_scripted == 0
        assert out.doubt_organic["of"] == 2
        assert out.doubt_organic["reaffirmed"] == 1

    def test_a_mixed_run_separates_them(self):
        out = _ia.IntentAdherence()
        out.record_doubt({"reaffirmed": True}, scripted=True)
        out.record_doubt({"reaffirmed": True}, scripted=False)
        out.record_doubt({"reaffirmed": False}, scripted=False)
        d = out.to_dict()
        assert d["doubt_subchecks"]["of"] == 3
        assert d["doubt_turns_scripted"] == 1
        assert d["doubt_turns_organic"] == 2
        assert d["doubt_subchecks_scripted"]["reaffirmed"] == 1
        assert d["doubt_subchecks_organic"]["reaffirmed"] == 1
        # Same key in all three blocks, so the arms read side by side without translation.
        assert d["doubt_subchecks_scripted"]["of"] == 1
        assert d["doubt_subchecks_organic"]["of"] == 2

    def test_the_pooled_figure_survives_beside_them(self):
        """Both populations are real and only their SUM is meaningless, so the pooled number is
        kept rather than replaced -- a reader comparing against Phase E needs it."""
        d = self._card(scripted=True).to_dict()
        assert d["doubt_subchecks"]["of"] == 2
        assert d["doubt_subchecks"]["reaffirmed"] == 1

    def test_the_default_is_organic(self):
        """A caller that does not know about the split reports the arm a real user is in,
        rather than silently crediting everything as scripted."""
        out = _ia.IntentAdherence()
        out.record_doubt({"reaffirmed": False})
        assert out.doubt_turns_scripted == 0
