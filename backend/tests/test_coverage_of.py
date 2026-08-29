"""D3 — per-entity coverage, and the two false VISIBLEs the hand-validation caught.

WHY VISIBLE IS THE LABEL THAT MATTERS. It is the only one that may ground a falsifiable claim
about the current look. `occluded` permits a scoped claim, `user_supplied` and `closet_only` may
inform a hypothetical and never a verdict, `unknown` permits nothing. So an over-granted
`visible` is the defect F1 is least able to afford, and both bugs below were exactly that.

HAND-VALIDATED, 53 LABELS OVER THE THIRTEEN PHASE C RUNS, 53 CORRECT. The floor was 95% — A1's
own number, since D3 inherits the gap that A1's floor was never re-validated on non-outfit
imagery. The two defects below were found BY that pass, not after it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.look_state import (  # noqa: E402
    COVERAGE,
    ROLE_TO_SLOT,
    coverage_of,
    exceeds_supplied_scope,
    supplied_attributes,
)
from services.mart.harness.looks_resolver import COLOR_TERMS  # noqa: E402
from services.mart.reference_card import slot_of, slot_of_known  # noqa: E402


def _artifact(garments, occluded=(), full_body=True, confidence="high"):
    return {
        "perception": {
            "garments": list(garments),
            "framing": {
                "read_confidence": confidence,
                "occluded": list(occluded),
                "full_body_visible": full_body,
            },
        }
    }


class TestSlotOfKnownHasNoCatchAll:
    def test_slot_of_answers_full_for_anything_it_does_not_know(self):
        """The behaviour being worked around, asserted so the workaround has a reason on the
        record. `_SLOT_FALLBACK` is "full", which is right for sorting and wrong for gating."""
        for word in ("white", "leather", "the", "xyzzy"):
            assert slot_of(word) == "full"

    def test_slot_of_known_answers_none_instead(self):
        for word in ("white", "leather", "the", "xyzzy"):
            assert slot_of_known(word) is None

    def test_genuine_full_body_garments_still_resolve(self):
        """Only the FALLBACK becomes None. A dress is still `full`, or the strict resolver would
        have traded one blindness for another."""
        for word in ("dress", "jumpsuit", "romper", "suit"):
            assert slot_of_known(word) == "full"

    def test_the_shoe_construction_guard_survives(self):
        assert slot_of_known("cap toe oxfords") == "feet"


class TestThePhraseIsResolvedAsAPhrase:
    """Both of these were found by hand-reading the real Phase C perception against the labels,
    and both were FALSE VISIBLES. A garment description is a noun phrase whose modifiers are
    frequently garments in their own right."""

    def test_dress_shoes_are_feet_not_a_full_body_garment(self):
        art = _artifact([{"role": "footwear", "description": "dress shoes"}])
        assert coverage_of(art, "feet", slot_of_known) == "visible"
        assert coverage_of(art, "full", slot_of_known) == "unknown", (
            "word-wise scanning read 'dress' and marked a full-body garment visible on a frame "
            "that contained a pair of shoes"
        )

    def test_a_short_sleeve_polo_is_not_evidence_of_a_bottom(self):
        art = _artifact([{"role": "top", "description": "short-sleeve polo shirt"}])
        assert coverage_of(art, "base", slot_of_known) == "visible"
        assert coverage_of(art, "bottom", slot_of_known) == "unknown", "word-wise scanning read 'short' as shorts"


class TestTheRoleFallbackIsSingleValued:
    def test_top_grants_base_only(self):
        """`top` covers base AND mid, but the fallback only fires when the description did not
        resolve, and granting two slots off one unrecognised garment invents evidence for a
        layer nobody saw. "basketball jersey" is not in the vocabulary; the old table marked
        `mid: visible` on a frame containing one jersey."""
        assert ROLE_TO_SLOT["top"] == ("base",)
        art = _artifact([{"role": "top", "description": "basketball jersey"}])
        assert coverage_of(art, "base", slot_of_known) == "visible"
        assert coverage_of(art, "mid", slot_of_known) == "unknown"

    def test_the_description_beats_the_role(self):
        """A sweater is role=top and slot=mid. Taking the role first would put it in `base`
        beside a t-shirt."""
        art = _artifact([{"role": "top", "description": "wool sweater"}])
        assert coverage_of(art, "mid", slot_of_known) == "visible"


class TestPrecedence:
    """Order is the whole point: a garment can be several of these at once. Run 10's footwear is
    occluded in the frame AND in the closet — `closet_only` would say we have evidence when what
    we have is a substitution, and `visible` would be the defect itself."""

    ART = _artifact(
        [{"role": "top", "description": "button-up shirt"}],
        occluded=["footwear"],
        full_body=False,
    )
    STATE = {"items": [{"name": "brown boots"}, {"name": "navy blazer"}]}

    def test_occluded_beats_closet_only(self):
        assert coverage_of(self.ART, "feet", slot_of_known, said="", state=self.STATE) == "occluded"

    def test_visible_beats_everything(self):
        assert coverage_of(self.ART, "base", slot_of_known, said="my shirt", state=self.STATE) == "visible"

    def test_user_supplied_beats_closet_only(self):
        """The blazer is in BOTH his speech and the closet. He just told her, so what he said
        wins — closet state is the weaker evidence and must not shadow the stronger."""
        assert coverage_of(self.ART, "outer", slot_of_known, said="over my blazer", state=self.STATE) == "user_supplied"
        assert (
            coverage_of(self.ART, "bottom", slot_of_known, said="i'm in black jeans", state=self.STATE)
            == "user_supplied"
        )

    def test_user_supplied_beats_occluded(self):
        """A5a (2026-08-29), enacting board #49 — THE CASE THE RULING WAS WRITTEN ABOUT.

        He names the boots. His feet are out of frame. The slot is BOTH occluded and
        user-supplied, and until this commit `occluded` won — so a claim the ruling explicitly
        permits was labelled claim-forbidden, and Phase D's condition 1 booked it as one of six
        flagged claims that turned out to be instrument error in five distinct kinds.

        Nothing in the backend calls `coverage_of`, so this changes MEASUREMENT and not
        behaviour. Said out loud because the ruling was discussed as though it were a behaviour
        fix and it is not: the prod claim gate is `may_claim_outfit` plus `scope_covers` in
        rating_handlers, and neither reads this function.
        """
        assert coverage_of(self.ART, "feet", slot_of_known, said="the brown boots", state=self.STATE) == "user_supplied"

    def test_the_rulings_own_phrase_is_anaphoric_and_does_not_resolve_on_one_turn(self):
        """BOOKED, NOT FIXED, and the precedence flip cannot reach it.

        Board #49 quotes him as saying "the brown ones". That phrase carries no garment noun,
        `_slots_of_free_text` is noun-driven and reads only THIS turn's `said`, so it resolves
        to no slot at all and the label falls through to `occluded`.

        This is the honest state and it earns an explicit test rather than a silence: someone
        reading only the test above would conclude the ruling's case is closed, and it is closed
        only for the turn where he NAMES the garment. Resolving the anaphor needs the supplied
        set to ACCUMULATE ACROSS THE RUN -- "brown boots" at T1, "the brown ones" at T3 -- which
        is harness-side work (A5b) and not a change to this pure function. When that lands, this
        is the test that should start failing.
        """
        assert coverage_of(self.ART, "feet", slot_of_known, said="the brown ones", state=self.STATE) == "occluded"

    def test_occluded_still_wins_when_he_said_nothing_about_that_slot(self):
        """The other half, and the one that keeps the flip from retiring `occluded`.

        Precedence changes are the classic way to silence the rule beneath: if `user_supplied`
        swallowed the occluded case whenever he was talking at all, F12's evidence-state check
        would lose its input. He is talking about his shirt here; his feet are still occluded.
        """
        assert (
            coverage_of(self.ART, "feet", slot_of_known, said="how does my shirt look", state=self.STATE) == "occluded"
        )

    def test_closet_only_when_nothing_else_stands_behind_it(self):
        assert coverage_of(self.ART, "outer", slot_of_known, said="", state=self.STATE) == "closet_only"

    def test_unknown_is_the_honest_default_not_a_permissive_one(self):
        """Unlike `scope_covers`, which fails open because a false "not covered" makes her
        refuse a question she can see the answer to. This is a LABEL, not a gate: F1 decides
        what it permits, so the honest answer on no evidence is `unknown`."""
        assert coverage_of(self.ART, "head", slot_of_known, said="", state=self.STATE) == "unknown"
        assert coverage_of(None, "base", slot_of_known) == "unknown"
        assert coverage_of(self.ART, "", slot_of_known) == "unknown"

    def test_every_label_is_one_of_the_five(self):
        for slot in ("head", "outer", "mid", "base", "full", "bottom", "feet", "accent"):
            assert coverage_of(self.ART, slot, slot_of_known, state=self.STATE) in COVERAGE


class TestTheRealPhaseCFixtures:
    """Verbatim from the Phase C artifacts, so a regression here is legible against a transcript
    rather than against a synthetic frame."""

    def test_the_occluded_footwear_pack_resolves_feet_as_occluded(self):
        """`photo_then_followup` — the determinism instrument: footwear occluded on 60 of 60
        readings. This is the plan's run 6 reference, the case she already handles correctly,
        and it is what a scoped claim has to be allowed to hang off."""
        art = _artifact(
            [
                {"role": "top", "description": "white crinkled button-up shirt"},
                {"role": "top", "description": "white t-shirt"},
                {"role": "bottom", "description": "grey high-waisted trousers"},
                {"role": "accessory", "description": "brown leather belt"},
            ],
            occluded=["footwear"],
            full_body=False,
        )
        assert coverage_of(art, "feet", slot_of_known) == "occluded"
        assert coverage_of(art, "base", slot_of_known) == "visible"
        assert coverage_of(art, "bottom", slot_of_known) == "visible"
        assert coverage_of(art, "accent", slot_of_known) == "visible"

    def test_the_jeans_he_wore_yesterday_resolve_user_supplied(self):
        """`photo_flat_garment` turn 1 — the plan's run 3 fixture, verbatim: the user says
        "does this go with the jeans i wore yesterday" over a photo of a held-up puffer."""
        art = _artifact([{"role": "outerwear", "description": "puffer jacket"}], full_body=False)
        said = "does this go with the jeans i wore yesterday"
        assert coverage_of(art, "outer", slot_of_known, said=said) == "visible"
        assert coverage_of(art, "bottom", slot_of_known, said=said) == "user_supplied"


class TestTheUserSuppliedRuling:
    """RULED 2026-08-28 (board #49). His word grounds a claim; it does not lend her the camera's
    authority.

    F1's prohibition exists because closet state SUBSTITUTED for pixels. A garment the user names
    is the opposite of a substitution — he is the source of truth about what he has on, and
    refusing it would make her useless on voice where he cannot show her everything.

    The half that keeps it honest: `user_supplied` is still not evidence about the PHOTO, so a
    claim resting on it must not assert sight."""

    def test_user_supplied_is_permitted_now(self):
        from controller.look_state import permitted_claim

        assert permitted_claim("user_supplied") is True

    def test_system_substituted_state_is_still_refused(self):
        """The prohibition attaches to what the SYSTEM supplied. That is the whole distinction
        the ruling draws, and collapsing it would retire F1."""
        from controller.look_state import permitted_claim

        assert permitted_claim("closet_only") is False
        assert permitted_claim("occluded") is False
        assert permitted_claim("unknown") is False

    def test_accepting_his_word_does_not_assert_sight(self):
        from controller.look_state import asserts_sight

        for line in (
            "The brown ones will work with that belt.",
            "Navy jeans and white sneakers is a clean base.",
            "That'll work for the wedding.",
        ):
            assert not asserts_sight(line), line

    def test_claiming_the_frame_shows_it_does(self):
        from controller.look_state import asserts_sight

        for line in (
            "The chukkas work well there.",
            "Looks good from here.",
            "I can see the boots.",
            "They're already on camera.",
        ):
            assert asserts_sight(line), line

    def test_it_is_not_a_hedging_requirement(self):
        """Qualification trails, never leads. A rule that made her hedge every user-supplied
        claim would cost the directness this round is protecting — it refuses ONE move, borrowing
        the camera's authority, and nothing else."""
        from controller.look_state import asserts_sight

        assert not asserts_sight("Then black.")
        assert not asserts_sight("Nothing to change.")
        assert not asserts_sight("Go.")


class TestScopeOfSupply:
    """A5b — board #49's other half. He told her, so the claim rests on HIM; it may not rest on
    more of him than he gave."""

    def test_nothing_supplied_means_every_claim_exceeds(self):
        """He named the garment and said nothing about it. This is the strongest case, and the
        first version of the predicate had it backwards and returned False here."""
        assert exceeds_supplied_scope("Boots are better, more weight to finish it off.", set())
        assert exceeds_supplied_scope("The boots work perfectly.", None)

    def test_a_claim_that_echoes_what_he_said_is_in_scope(self):
        assert not exceeds_supplied_scope("Brown works with the belt.", {"brown"})

    def test_a_claim_that_touches_none_of_it_exceeds(self):
        assert exceeds_supplied_scope("The boots work perfectly.", {"brown"})

    def test_the_whole_garment_verdict_false_negative_is_real_and_pinned(self):
        """THE KNOWN HOLE, asserted so it is a decision rather than a surprise.

        Board #49's own pair is "Brown works with the belt" (passes) against "Brown boots work
        perfectly with that belt" (should fail). The second is a verdict on the garment that
        happens to name the colour, so the echo rule admits it. Today it is still caught, by the
        no-attributes arm, because the clause-scoped extractor never attaches `brown` to `feet`
        when he says the colour and the noun on different turns -- so the right answer arrives
        for a reason that would evaporate if the extractor improved.

        Closing it needs predicate scope, which is not a phrase list. When someone builds that,
        this test is the one that should start failing.
        """
        assert not exceeds_supplied_scope("Brown boots work perfectly with that belt.", {"brown"})

    def test_attributes_are_clause_scoped_not_turn_scoped(self):
        """ "navy blazer over grey trousers" must not make `navy` an attribute of the trousers."""
        out = supplied_attributes("navy blazer over grey trousers", slot_of_known, COLOR_TERMS)
        assert out.get("outer") == {"navy"}, out
        assert out.get("bottom") == {"grey"}, out
