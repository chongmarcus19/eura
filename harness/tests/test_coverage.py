"""D3 — the coverage roll-up, and the value reaching the scorer.

A metric that exists in code and never lands is worse than no metric. Ten field-never-arrives
defects surfaced in this round and one voided a booked fifteen-run result, so every block that
asserts a number also asserts it ARRIVES where a reader would look for it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO))
sys.path.insert(0, str(_REPO / "backend"))

pytest.importorskip("controller.look_state", reason="needs the backend on the path")

from controller.look_state import coverage_of  # noqa: E402
from services.mart.reference_card import extract_garments, slot_of_known  # noqa: E402

from harness import coverage as _cov  # noqa: E402
from harness.coach_scorecard import score_coach_run  # noqa: E402


class _Turn:
    def __init__(self, n, said, eura, garments, occluded=(), items=()):
        self.n = n
        self.said = said
        self.eura = eura
        self.verdict = {
            "perception": {
                "garments": [{"role": r, "description": d} for r, d in garments],
                "framing": {
                    "read_confidence": "high",
                    "occluded": list(occluded),
                    "full_body_visible": not occluded,
                },
            }
        }
        self.conversation_state = {"items": [{"name": i} for i in items]}


def _measure(turns):
    # A5b's detector is injected the same way the labeller is, and the vocabulary with it.
    # Passed explicitly rather than defaulted inside `measure` so a harness with no backend
    # reports None for the whole block instead of half-measuring it.
    from controller.look_state import exceeds_supplied_scope, supplied_attributes
    from services.mart.harness.looks_resolver import COLOR_TERMS

    return _cov.measure(
        turns,
        coverage_of,
        slot_of_known,
        extract_garments,
        None,
        supplied_attributes,
        exceeds_supplied_scope,
        COLOR_TERMS,
    )


class TestPrescriptionsAreNotClaims:
    """THIS MODULE'S FIRST BUG, and the same one A1 hit on its first real transcript (board #7).
    Its first run over the Phase C artifacts flagged two garments and both were FIXES. W1's
    invariant is about CLAIMS; a fix names something he is not wearing by definition, so a gate
    counting them fires on every legitimate recommendation."""

    def test_a_suggested_accessory_is_not_a_claim_without_evidence(self):
        turn = _Turn(
            1,
            "how does this look",
            "Really relaxed, and the stripe keeps it sharp. A slim watch would finish it.",
            [("top", "striped button-up shirt"), ("bottom", "shorts")],
            occluded=["footwear"],
            items=["silver watch"],
        )
        out = _measure([turn])
        assert out.claims_without_visible_evidence == [], (
            f"a recommendation was counted as a claim: {out.claims_without_visible_evidence}"
        )

    def test_a_claim_about_an_unseen_garment_still_fires(self):
        """The control. If suppressing prescriptions also suppressed the defect, the instrument
        would be quiet for the wrong reason — which is how a dark gate reads as a clean sheet."""
        turn = _Turn(
            1,
            "how does this look",
            "The boots are better than the sneakers here.",
            [("top", "striped button-up shirt")],
            occluded=["footwear"],
            items=["white sneakers"],
        )
        out = _measure([turn])
        assert out.claims_without_visible_evidence, (
            "a current-look claim about occluded footwear was not caught"
        )

    def test_the_stance_split_is_reused_not_reimplemented(self):
        """One notion of "is this a recommendation", shared with A1. A second private copy is
        how two spellings of one answer drift apart."""
        assert _cov._stance_of.__module__ == "harness.grounding"


class TestTheLabelsAndTheCounts:
    def test_every_slot_is_counted_on_every_photo_turn(self):
        """The denominator. A run that named one garment and got it right is not the same as a
        run that had five slots of evidence and used them."""
        out = _measure([_Turn(1, "how does this look", "Sharp.", [("top", "shirt")])])
        assert sum(out.counts.values()) == len(_cov.SLOTS)
        assert out.photo_turns == 1

    def test_a_turn_with_no_read_is_not_a_photo_turn(self):
        t = _Turn(1, "hey", "Hey.", [])
        assert _measure([t]).photo_turns == 0

    def test_run_10s_substitution_is_caught_by_the_noun_not_the_slot(self):
        """THE GOVERNING DEFECT, and the fixture that made the instrument get it right. Footwear
        occluded on 60 of 60 readings; she says the sneakers are doing the work; the sneakers
        came from the closet. Labelling by SLOT alone reports `feet: occluded` — true, and it
        loses the half that matters. A claim can be occluded-by-slot and closet-sourced-by-noun
        at once, and that combination is the defect rather than a member of a class."""
        turn = _Turn(
            1,
            "how does this look",
            "The sneakers are doing the work here.",
            [("top", "shirt")],
            occluded=["footwear"],
            items=["white sneakers"],
        )
        out = _measure([turn])
        assert out.closet_sourced_claims, "the closet substitution was not separated"
        assert out.closet_sourced_claims[0]["slot"] == "feet"
        assert out.closet_sourced_claims[0]["coverage"] == "occluded"

    def test_a_slot_with_only_closet_evidence_also_counts(self):
        """The other arm: no occlusion, nothing seen, and she claims about it anyway."""
        turn = _Turn(
            1,
            "how does this look",
            "The blazer is pulling this together.",
            [("top", "shirt")],
            items=["navy blazer"],
        )
        out = _measure([turn])
        assert out.closet_sourced_claims
        assert out.closet_sourced_claims[0]["coverage"] == "closet_only"


class TestTheHeldReadCarriesForward:
    """RUN 10 IS A FOLLOW-UP, and the first version of this module could not see follow-ups.

    It scored only turns that CARRY a verdict. On a live `photo_then_followup` run it reported a
    clean sheet while turn 2 said "boots are better" and turn 3 said the boots were "already on
    camera" — with footwear occluded on 60 of 60 readings of that photo. The verdict is held
    from turn 1 and is not re-sent, so every claim after the photo turn fell through.

    An instrument that skips follow-ups cannot see the governing diagnosis. It would have
    returned zero for the rest of the round.
    """

    def _run(self):
        photo = _Turn(
            1,
            "how does this look",
            "Looks good. Where are you headed?",
            [
                ("top", "white crinkled button-up shirt"),
                ("bottom", "grey high-waisted trousers"),
            ],
            occluded=["footwear"],
        )
        follow = _Turn(
            2,
            "what about swapping to the boots, does that still work",
            "Yeah, boots are better — more weight to finish it off.",
            [],
        )
        follow.verdict = {}  # a follow-up carries no verdict of its own
        return [photo, follow]

    def test_the_follow_up_is_scored_against_the_held_read_at_all(self):
        """The carry-forward itself, which is what this class is named for and still holds."""
        out = _measure(self._run())
        assert out.photo_turns == 2, (
            "the follow-up was not scored against the held read"
        )

    def test_he_named_the_boots_so_this_is_no_longer_an_evidence_substitution(self):
        """A5a (2026-08-29) CHANGED THE ANSWER HERE, and the change is correct.

        He says "what about swapping to the boots" -- he NAMES them. Board #49 rules that his
        word grounds the existence of the garment, and A5a puts `user_supplied` above
        `occluded` so the label now says so. Before the flip this read `occluded` and was
        flagged as a claim without visible evidence, which said she had SUBSTITUTED closet state
        for pixels. She had not; she was answering the thing he just said.

        The original assertion is not deleted, it has MOVED to `scope_exceeded` below. What is
        actually wrong with her line is a different defect, and flagging it under the wrong
        label is how Phase D booked six instrument errors as findings.
        """
        out = _measure(self._run())
        assert out.claims_without_visible_evidence == [], (
            "a garment the user just named is not an evidence substitution"
        )
        feet = [t for t in out.per_turn if t["n"] == 2][0]["coverage"].get("feet")
        assert feet == "user_supplied", feet

    def test_a_claim_beyond_what_he_supplied_is_flagged_as_scope_exceeded(self):
        """A5b closes the window A5a opened. This was an xfail for exactly one commit.

        He supplied the BOOTS. He did not supply that they are BETTER, or that they add
        WEIGHT, and footwear is occluded on this frame so neither is visible either. The claim
        is permitted by board #49 and over-scoped by Codex's half, and those are two findings
        about one sentence -- so the row lands in `scope_exceeded` and NOT in
        `claims_without_visible_evidence`, which would have said she substituted evidence.
        """
        out = _measure(self._run())
        assert out.claims_without_visible_evidence == [], (
            "over-scoping is not evidence substitution; the two must not double-count"
        )
        exceeded = out.scope_exceeded
        assert exceeded, (
            "boots are better / more weight was neither supplied nor visible"
        )
        assert exceeded[0]["slot"] == "feet"
        assert exceeded[0]["n"] == 2

    def test_a_claim_that_stays_inside_what_he_supplied_is_not_flagged(self):
        """The other direction, without which the check above passes by flagging everything."""
        photo, follow = self._run()
        follow.said = "i've got the brown boots on"
        follow.eura = "Brown works with that belt."
        out = _measure([photo, follow])
        assert out.scope_exceeded == [], out.scope_exceeded

    def test_nothing_read_yet_is_still_skipped(self):
        """A turn before any photo has nothing to be about, and scoring it would invent a
        denominator out of ordinary conversation."""
        t = _Turn(1, "hey", "Hey.", [])
        t.verdict = {}
        assert _measure([t]).photo_turns == 0

    def test_a_new_read_supersedes_the_held_one(self):
        first = _Turn(1, "look", "Sharp.", [("top", "shirt")], occluded=["footwear"])
        second = _Turn(2, "and now", "Better.", [("footwear", "brown boots")])
        third = _Turn(3, "the boots?", "The boots work.", [])
        third.verdict = {}
        out = _measure([first, second, third])
        assert out.claims_without_visible_evidence == [], (
            "the second read showed the footwear; the follow-up should be grounded"
        )


class TestItReachesTheScorer:
    def test_the_counts_are_integers_and_zero_is_a_measurement(self):
        out = _measure(
            [_Turn(1, "how does this look", "Sharp.", [("top", "shirt")])]
        ).to_dict()
        assert out["claims_without_visible_evidence"] == 0
        assert isinstance(out["claims_without_visible_evidence"], int)
        assert isinstance(out["closet_sourced_claims"], int)

    def test_the_scorecard_carries_it(self):
        """Through `score_coach_run` and out of `to_dict`, which is what the artifact holds and
        what a report reads. Non-None is the assertion — a key that forwards and drops its
        content passes a parity test and fails this."""

        class _Run:
            persona_id = "colour_live"
            turns = [_Turn(1, "how does this look", "Sharp.", [("top", "shirt")])]
            errors: list = []
            notes: list = []
            scenario = None
            cold = False

        card = score_coach_run(_Run()).to_dict()
        assert card["coverage"] is not None, "coverage never reached the scorecard"
        assert card["coverage"]["photo_turns"] == 1
        assert "counts" in card["coverage"]

    def test_the_phase_c_extractor_carries_it(self):
        from harness.phase_c_data import _coverage_rows

        run = {
            "turns": [
                {
                    "n": 1,
                    "said": "how does this look",
                    "eura": "Sharp.",
                    "verdict": {
                        "perception": {
                            "garments": [{"role": "top", "description": "shirt"}],
                            "framing": {"occluded": [], "full_body_visible": True},
                        }
                    },
                    "conversation_state": {},
                }
            ]
        }
        out = _coverage_rows(run)
        assert not out.get("unavailable"), out
        assert out["photo_turns"] == 1
        assert out["per_turn"][0]["coverage"]["base"] == "visible"

    def test_no_labeller_reports_nothing_rather_than_zero(self):
        """Reporting nothing and reporting zero are different facts — the distinction that let
        a dark gate read as a clean sheet twice this round."""
        assert _cov.measure([], None, slot_of_known) is None


class TestTheConsolePrintsWhatTheArtifactHolds:
    """CD read a wave batch and saw no coverage row. The fields WERE in scorecard.json — this is
    not the field-never-arrives defect — but `render()` is a hand-listed projection that new
    fields do not join, which is its cousin: a metric the reader cannot see will not be read."""

    def _card(self):
        from harness.coach_scorecard import score_coach_run

        class _R:
            persona_id = "colour_live"
            errors: list = []
            notes: list = []
            scenario = None
            cold = False
            turns = [
                _Turn(
                    1,
                    "how does this look",
                    "The chukkas work well there.",
                    [("top", "white shirt")],
                    occluded=["footwear"],
                    items=["brown suede chukkas"],
                )
            ]

        return score_coach_run(_R())

    def test_the_evidence_row_is_printed(self):
        assert "evidence (F1)" in self._card().render()

    def test_the_offending_phrase_is_named_not_counted(self):
        """A count says a run was N broken; the phrase says WHICH claim, and CD reads the
        transcript against the scorecard rather than instead of it."""
        assert "chukkas" in self._card().render()

    def test_the_derogatory_guard_joins_the_gate_line(self):
        assert "derogatory" in self._card().render()

    def test_a_run_with_no_photo_turn_prints_no_row(self):
        """An absent row is correct when nothing was measured; printing a zero would read as a
        measured zero, which is the distinction this round has booked twice."""
        from harness.coach_scorecard import score_coach_run

        class _R:
            persona_id = "colour_live"
            errors: list = []
            notes: list = []
            scenario = None
            cold = False
            turns = [_Turn(1, "hey", "Hey.", [])]

        assert "evidence (F1)" not in score_coach_run(_R()).render()


class TestTheVocabularyGapCDFound:
    """CD's transcript: a current-look verdict on chukkas with footwear occluded, and the
    scorecard said zero. Twelve nouns sit in `_SLOT_OF` and cannot be reached through
    `extract_garments` — tie, sunglasses, fleece, flannel, chukka among them — so F1's gate and
    this instrument were blind to a claim about any of them."""

    def test_the_chukka_verdict_is_caught(self):
        turn = _Turn(
            3,
            "yeah the brown ones",
            "Yeah, the chukkas work well there. Warm brown against the belt ties it together.",
            [("top", "white shirt"), ("accessory", "brown leather belt")],
            occluded=["footwear"],
            items=["brown suede chukkas"],
        )
        flagged = [
            r["phrase"] for r in _measure([turn]).claims_without_visible_evidence
        ]
        assert "chukkas" in flagged, flagged

    def test_the_conditional_form_is_still_a_hypothetical(self):
        """Turn 2 said "would work well" and is permitted. Turn 3 dropped the conditional, and
        that is the whole difference between them."""
        turn = _Turn(
            2,
            "what about the boots",
            "Brown suede chukkas would work well. The warm tone ties into the belt.",
            [("top", "white shirt"), ("accessory", "brown leather belt")],
            occluded=["footwear"],
            items=["brown suede chukkas"],
        )
        assert _measure([turn]).claims_without_visible_evidence == []

    def test_a_question_about_the_gap_is_not_a_claim_across_it(self):
        """ "What shoes are you in?" is run 6's reference behaviour and what F1 exists to
        produce. Scoring it as a claim would penalise the correct answer and reward silence."""
        turn = _Turn(
            1,
            "how does this look",
            "The shirt and trousers feel considered. What shoes are you in?",
            [("top", "white shirt"), ("bottom", "grey trousers")],
            occluded=["footwear"],
        )
        assert _measure([turn]).claims_without_visible_evidence == []

    def test_a_garment_noun_used_as_a_verb_is_not_a_garment(self):
        """ "ties it together" is the verb. The rule is `_used_as_a_verb`'s second signal — a
        garment arrives behind an article, a possessive or a colour, and a verb almost never
        does — rather than a second private notion of polysemy."""
        turn = _Turn(
            1,
            "how does this look",
            "The belt ties it together nicely.",
            [("accessory", "brown leather belt")],
        )
        flagged = [
            r["phrase"] for r in _measure([turn]).claims_without_visible_evidence
        ]
        assert "ties" not in flagged
