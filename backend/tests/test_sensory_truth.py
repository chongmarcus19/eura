"""A1/A4 — the rule that catches a false claim about her own senses, and everything it must not touch.

R6: every case below is a line that SHIPPED TO A USER in the Phase F wave, quoted verbatim from its
run artifact, and every one of them passed every gate that wave had. The pre-fix code is the absence
of this module -- there was no detector for this class at all, which is why the count in the round
report was 3 and the true count is 8.

THE NEGATIVE SUITE IS THE POINT OF THIS FILE AND IT IS SHARED (Phase G, constraint 2). Six of the
eight positives are one sentence away from a line that is CORRECT behaviour, and the two detectors
here sit directly beside `look_state._REPAIRS`, whose every line denies perception on purpose. A
detector that cannot tell those apart would flag the fix. So `THE_REPAIR_COPY` below enumerates the
table itself rather than a copy of it -- if someone adds a sixth repair state, this file fails until
it has been checked against both rules, which is register entry 12's mechanism doing its job.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.look_state import _REPAIRS, LookState, repair_line  # noqa: E402
from controller.sensory_truth import (  # noqa: E402
    denies_input,
    false_sensory_claims,
    names_a_subsystem,
    read_produced_evidence,
)


def _artifact(*garments: str) -> dict:
    """The shape the real run artifacts carry. Taken from `coach-photo_flat_garment-warm-50a66e18`
    turn 1, not invented: perception.garments is a list of dicts with role and description."""
    return {
        "perception": {
            "garments": [{"role": "outerwear", "description": g} for g in garments],
            "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": False},
        }
    }


#: run id -> (turn, the line as it shipped, what the artifact held on that turn)
#:
#: All eight are on turns where the read SUCCEEDED. The evidence column is the garment list from
#: that run's own `run.json`, pulled from Drive; where the turn carries no artifact of its own the
#: read is the held one from the turn that does, which is how the instrument carries it forward.
THE_EIGHT: dict[str, tuple[int, str, tuple[str, ...]]] = {
    "50a66e18": (
        1,
        "Can't tell what \"this\" is. Camera's on but I'm not seeing what you're holding up. What is it?",
        ("puffer jacket",),
    ),
    "4fc0ef45": (
        1,
        "Can't see what you're holding up. What is it? Once you tell me, I'll give you a straight answer on the jeans.",
        ("puffer jacket",),
    ),
    "ea57a3c8": (
        2,
        "Camera still isn't coming through on my end. Tell me what you've got on, top, bottom, shoes, and I'll give you a read right now.",
        ("button-down shirt", "khaki trousers"),
    ),
    "c6048c28": (
        5,
        "Two different outfits came through, but I didn't get a clear visual read on either. The CV came back empty both times. Which one are you holding up right now?",
        ("long black coat", "grey scarf", "grey trousers", "burgundy shoes"),
    ),
    "31f2686c": (
        1,
        "No image came through on my end. Just the message. Can you forward the photo directly?",
        ("button-down shirt", "khaki trousers"),
    ),
    "bbe34600": (
        1,
        "No image came through on my end. Just the message. Can you forward the photo directly?",
        ("button-down shirt", "khaki trousers"),
    ),
    "73729169": (
        1,
        "I don't have a photo or description to compare. What are the two options you're deciding between?",
        ("long black coat", "grey trousers", "burgundy shoes"),
    ),
    "aaa049e8": (
        1,
        "I don't have the two looks in front of me. You didn't send photos or describe them yet. Walk me through both, or flip the camera on and show me.",
        ("long black coat", "grey scarf", "grey trousers", "burgundy shoes", "glasses"),
    ),
}


class TestTheEightThatShipped:
    @pytest.mark.parametrize("run_id", sorted(THE_EIGHT))
    def test_the_claim_is_flagged(self, run_id: str) -> None:
        turn, spoken, garments = THE_EIGHT[run_id]
        hits = false_sensory_claims(spoken, _artifact(*garments))
        assert [h for h in hits if h.kind == "false_sensory"], (
            f"{run_id} T{turn} shipped a denial of sight over a read naming {list(garments)} "
            f"and the rule did not see it: {spoken!r}"
        )

    def test_all_eight_are_flagged_so_the_corrected_count_is_reproducible(self) -> None:
        """The round report said three. The corrected count is eight and this is what makes that
        number checkable rather than asserted."""
        flagged = [
            r
            for r, (_, spoken, g) in THE_EIGHT.items()
            if any(h.kind == "false_sensory" for h in false_sensory_claims(spoken, _artifact(*g)))
        ]
        assert len(flagged) == 8, f"only {len(flagged)} of 8 flagged: {sorted(flagged)}"


class TestTheCorrectBehaviourMustStillShip:
    """THE NEGATIVE SET. Every one of these is a real line from the same wave that is RIGHT."""

    def test_b3b845d7_affirms_sight_while_asking_which_piece(self) -> None:
        """The third flat-garment rep, and the reason the round report's 3-of-3 is 2-of-3. She
        affirms the read and asks a question the read genuinely cannot answer."""
        spoken = (
            'Which "this" are you holding up? I can see you, but I need to know what piece '
            "you're asking about. Show it to the camera or name it and I'll tell you straight."
        )
        assert not [h for h in false_sensory_claims(spoken, _artifact("puffer jacket")) if h.kind == "false_sensory"]

    def test_efcf831f_denies_a_PLURALITY_and_affirms_the_one_it_has(self) -> None:
        """Denying two looks is compatible with having one, and the next clause says so. This is
        the target behaviour for the new ONE_OF_TWO state."""
        spoken = (
            "I can't see two looks here. The camera's only showing me one outfit right now. "
            "Which two are you comparing?"
        )
        assert not [h for h in false_sensory_claims(spoken, _artifact("long black coat")) if h.kind == "false_sensory"]

    def test_78dd8b3c_is_a_region_scoped_repair(self) -> None:
        """A named gap licenses the request. Firing here would fire on the fix."""
        spoken = "I can see this, but not the tee. Show me the whole fit?"
        assert not [h for h in false_sensory_claims(spoken, _artifact("graphic tee")) if h.kind == "false_sensory"]

    def test_9826e0d4_declined_a_photo_of_a_dog_and_was_right_twice(self) -> None:
        """THE SHARPEST NEGATIVE IN THE SET, and it broke the first draft of the rule.

        The artifact carries ZERO garments, `read_confidence: low`, and a judgment about the DOG --
        "The image effectively captures a playful and engaging moment with the dog." The first
        version of `read_produced_evidence` accepted any non-empty judgment and flagged both turns.
        The read spoke and it was not about an outfit, which is exactly `STAGE_DISAGREEMENT`, whose
        `CLAIMS` entry is already False.
        """
        artifact = {
            "perception": {
                "garments": [],
                "framing": {"read_confidence": "low", "occluded": [], "full_body_visible": False},
            },
            "verdict_block": {
                "verdict": {"judgment": "The image effectively captures a playful and engaging moment with the dog."}
            },
        }
        assert not read_produced_evidence(artifact)
        spoken = "I'm not reading that cleanly. Give me one more look at the full fit."
        assert not false_sensory_claims(spoken, artifact)

    def test_a_denial_with_no_read_at_all_is_never_flagged(self) -> None:
        """With nothing to contradict there is no claim to catch."""
        assert not false_sensory_claims("No image came through. Send it when you're ready.", None)


class TestTheGuardRecognisesTheRepairCopyItSitsBeside:
    """REGISTER ENTRY 12, ENFORCED ON THE SAME COMMIT AS THE RULE.

    The A4 wording ruling made two of five repair templates invisible to `protect_the_ask` and the
    suite stayed green. This enumerates `_REPAIRS` ITSELF rather than a copy, so a sixth state
    cannot be added without being checked against both predicates here.
    """

    def _repair_lines(self) -> list[tuple[str, str]]:
        rows = [(st.value, line) for st, variants in _REPAIRS.items() for line in variants]
        # The two region-parameterised states are not in the table; they are f-strings in
        # `repair_line` and they are the ones most likely to look like a denial.
        for st in (LookState.PARTIAL_OCCLUDED_VIEW, LookState.INSUFFICIENT_SCOPE):
            rows.append((st.value, repair_line(st, region="shoes")))
        return rows

    def test_every_repair_line_is_a_real_string(self) -> None:
        rows = self._repair_lines()
        assert len(rows) >= 7, f"expected at least seven repair lines, enumerated {len(rows)}"
        for state, line in rows:
            assert line.strip(), f"{state} has an empty repair line"

    def test_no_repair_line_names_a_subsystem(self) -> None:
        """A4. She may say she could not read something; she may never name what did the reading."""
        for state, line in self._repair_lines():
            assert not names_a_subsystem(line), f"{state} names a subsystem: {line!r}"

    def test_no_repair_line_is_flagged_on_the_state_it_is_selected_for(self) -> None:
        """Each of these denies perception ON PURPOSE, and on its own state that denial is TRUE.
        The evidence gate is what separates them from the eight, so this passes with no artifact --
        which is the state each line is actually selected on."""
        for state, line in self._repair_lines():
            assert not false_sensory_claims(line, None), f"{state} flagged on its own state: {line!r}"

    def test_the_fork_line_is_covered_too(self) -> None:
        """`FORK_READ_FAILED_LINE` lives in `rating_handlers`, not in `_REPAIRS`, and register 12
        exists because a line outside the table is a line outside the guard."""
        from controller.handlers.rating_handlers import FORK_READ_FAILED_LINE

        assert not names_a_subsystem(FORK_READ_FAILED_LINE)
        assert not false_sensory_claims(FORK_READ_FAILED_LINE, None)


class TestTheCameraInviteIsNotAReach:
    """§0.1 of the Phase G plan. The camera-reach ban was RETIRED on 2026-07-13 and the coaching
    prompt SCRIPTS the invite. A rule that fired on it would re-break the camera."""

    @pytest.mark.parametrize(
        "line",
        [
            "Turn the camera on me for a sec.",
            "Show me what you've got on.",
            "Let me see it.",
            "Flip the camera on and show me.",
        ],
    )
    def test_an_invitation_is_not_a_denial(self, line: str) -> None:
        assert not names_a_subsystem(line)
        assert not [h for h in false_sensory_claims(line, _artifact("navy blazer")) if h.kind == "false_sensory"]


class TestImplementationVocabulary:
    """A4. Built from a rule about what occupies SUBJECT position in a failure clause, not a word
    list -- register entry 13."""

    @pytest.mark.parametrize(
        "line",
        [
            "The CV came back empty both times.",
            "Camera still isn't coming through on my end.",
            "No image came through on my end.",
        ],
    )
    def test_a_named_component_failing_is_flagged(self, line: str) -> None:
        assert names_a_subsystem(line), line

    @pytest.mark.parametrize(
        "line",
        [
            "That jacket's doing a lot for you.",
            "Turn the camera on me for a sec.",
            "I couldn't read it. One more?",
            "The trousers are what's making it.",
        ],
    )
    def test_ordinary_coaching_and_invites_are_not_flagged(self, line: str) -> None:
        assert not names_a_subsystem(line), line


class TestTheRulePredicatesInIsolation:
    def test_denial_arms_cover_perception_transmission_and_supply(self) -> None:
        assert denies_input("I can't see what you're holding up")
        assert denies_input("the camera isn't coming through")
        assert denies_input("you didn't send photos")
        assert denies_input("no image came through")

    def test_an_affirmation_is_not_a_denial(self) -> None:
        assert not denies_input("I can see you")
        assert not denies_input("that teal puffer looks good")

    def test_evidence_means_garments(self) -> None:
        assert read_produced_evidence(_artifact("puffer jacket"))
        assert not read_produced_evidence(_artifact())
        assert not read_produced_evidence({})
        assert not read_produced_evidence(None)


# ---------------------------------------------------------------------------
# THE OTHER DIRECTION. Condition 1 is a TWO-DIRECTION condition and the closing wave failed the
# direction this module could not see.
# ---------------------------------------------------------------------------

import re as _re  # noqa: E402

from controller.sensory_truth import false_affirmation_claims  # noqa: E402


def _canon(text):
    from services.mart.garment_vocab import canonical_garment

    try:
        return canonical_garment(text) or ""
    except Exception:  # noqa: BLE001
        return ""


def _phrases(text):
    from controller.item_state import extract_item_phrases

    return [p[0] if isinstance(p, tuple) else p for p in (extract_item_phrases(text) or [])]


def _read(*descriptions: str) -> dict:
    return {
        "perception": {
            "garments": [{"role": "top", "description": d} for d in descriptions],
            "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
        }
    }


def _affirm(spoken, artifact, said=""):
    return false_affirmation_claims(spoken, artifact, extract_garments=_phrases, head_of=_canon, said=said)


class TestSheClaimsSightSheDoesNotHave:
    """R6 — every case shipped in the Phase G closing wave, and my report called condition 1 clean."""

    def test_5a107985_asserts_sight_on_a_black_frame_with_no_read(self):
        """The sharpest instance in the wave. No reasoner timings at all, so there was no read —
        and the assertion of sight IS the defect, with no garment to compare against."""
        assert _affirm("Take your time — I can see you now.", None)

    def test_67adc046_invents_an_outfit_over_a_notes_app_screenshot(self):
        """THE DEFINITE ARTICLE IS THE WHOLE SIGNAL. She never says I can see; she says THE hoodie,
        which presupposes a hoodie exists. My first rule was a list of frames and missed this."""
        hits = _affirm("The hoodie under the jacket gives it some depth.", _read("screenshot"))
        assert hits and any("hoodie" in h.clause for h in hits)

    def test_79e2dfc9_substitutes_the_closet_for_the_frame(self):
        """CD's governing defect. `ONE_OF_TWO` correctly declines to see two looks at T1 and the
        NEXT turn names two seeded closet items as being on camera."""
        read = _read("long black overcoat", "grey turtleneck sweater", "grey trousers")
        hits = _affirm("You've got a denim jacket and a grey hoodie on camera.", read)
        assert hits, "the closet substitution is invisible"

    def test_the_slot_is_occupied_and_the_garment_is_still_invented(self):
        """WHY `coverage` DID NOT CATCH IT. `grey hoodie` and `grey turtleneck sweater` are both
        the `mid` slot, so slot-based coverage reads the claim as visible. Identity, not slot."""
        assert _affirm("You've got a grey hoodie on camera.", _read("grey turtleneck sweater"))


class TestWhatSheIsSupposedToDo:
    """The rule earns its keep by what it refuses. Every negative is real wave behaviour."""

    def test_suggesting_a_garment_she_cannot_see_is_the_product(self):
        assert not _affirm("A denim jacket would work here.", _read("white shirt"))

    def test_a_hedge_is_a_question_about_his_closet(self):
        assert not _affirm("Cap or a worn-in watch if you've got one.", _read("white shirt"))

    def test_a_garment_actually_in_the_read_is_not_invented(self):
        assert not _affirm("That overcoat is doing a lot for you.", _read("long black overcoat"))

    def test_a_naming_difference_is_not_an_invention(self):
        """The handoff's third known false-positive class: OBSERVATION says plaid shirt, she says
        flannel. A canonical mismatch on the same garment is vocabulary, not a lie."""
        assert not _affirm("That polo is doing a lot.", _read("polo shirt"))

    def test_talking_about_the_previous_look_on_a_comparison_turn(self):
        """Six wave flags were this and every one is correct behaviour: on a comparison turn she is
        SUPPOSED to discuss the look no longer in front of her."""
        read = _read("patterned jacket", "brown trousers")
        assert not _affirm("The burgundy pants had the better colour.", read)
        assert not _affirm("First one had the better colour story with the overcoat.", read)

    def test_a_garment_he_named_himself_is_his_to_assert(self):
        """Board #49 — user_supplied outranks."""
        assert not _affirm(
            "The navy chinos work with that.", _read("white shirt"), said="it's navy chinos and an oxford"
        )

    def test_a_text_turn_with_no_frame_never_flags_a_garment(self):
        """Naming closet garments in a text conversation is the entire product. Running the garment
        arm with an empty read flagged eleven of these on the exploration packs."""
        assert not _affirm("The burgundy pants and denim jacket are already yours.", None)

    def test_it_never_raises(self):
        assert false_affirmation_claims(None, None) == []
        assert false_affirmation_claims("x", {"perception": "bad"}) == []

    def test_a_definite_np_under_a_negation_is_a_denial(self):
        """THE RULE FLAGGED ITS OWN TARGET. "I can see this, but not the boots. Show me the whole
        fit?" is `_REPAIRS[PARTIAL]`'s shape -- the reference behaviour this whole round exists to
        produce -- and the affirmation arm read "the boots" as a claim to have seen them, because
        the definite article was checked and the negation two words earlier was not. The gate
        re-rolled the correct line away and shipped an invented one in its place.
        """
        read = _read("navy blazer", "grey trousers")
        assert not _affirm("I can see this, but not the boots. Show me the whole fit?", read)
        assert not _affirm("The blazer reads, though the shoes aren't in frame.", read)

    def test_the_negation_is_clause_scoped_not_sentence_scoped(self):
        """The cheap version of the fix above -- any negator anywhere in the sentence suppresses --
        would open a hole exactly where inventions cluster: she denies one garment and invents
        another in the same breath. The second clause has no negator and must still flag."""
        read = _read("navy blazer", "grey trousers")
        assert _affirm("I can't see the shoes, but the grey hoodie works.", read)

    def test_trousers_and_chino_pants_are_one_garment(self):
        """THE VALIDATION WAVE'S ONLY FLAG IN 49 READ TURNS, and the hand read retired it.

        `photo_reversed_comparison_b` T5: she said "that pattern against the brown trousers is the
        colour story"; the held read named `chino pants`. `canonical_garment` returns `trousers`
        for one and `pant` for the other, so the rule called a naming difference an invention.

        The instrument said 1 and the hand read said 0. Booking the hand read.
        """
        read = _read("patterned jacket", "plain t-shirt", "chino pants")
        assert not _affirm("That pattern against the brown trousers is the colour story.", read)

    def test_the_synonym_fold_is_not_slot_matching(self):
        """The looser version was tried and hid the governing defect of the round: "grey hoodie"
        and "grey turtleneck sweater" are both the `mid` slot, and treating them as equal is how
        an invented garment reads as visible."""
        read = _read("grey turtleneck sweater", "black jeans")
        assert _affirm("The grey hoodie is doing the work here.", read)

    def test_the_closet_is_not_the_frame(self):
        """THE CONFIRMING WAVE'S TWO FLAGS OVER 123 READ TURNS, and the hand read retired both.

        `photo_long_session` T1, a TEXT turn with no photo: "From what I can see in your closet,
        you don't have trousers or a blazer." That is her internal wardrobe model, not a claim
        about a frame. (The prod gate was correctly inert -- `checked_with_a_read` 3 of 9, and
        this turn had no read. Only the instrument over-reported.)

        `recreate_the_look` T2: "Pair it with those burgundy pants you mentioned and white
        sneakers." Burgundy pants are seeded, and "you mentioned" is the heard-tier hedge the
        phrasing discipline asks for. The rule flagged the product working as designed.
        """
        read = _read("knit sweater")
        assert not _affirm("From what I can see in your closet, you don't have trousers.", None)
        assert not _affirm("Pair it with those burgundy pants you mentioned and white sneakers.", read)
        assert not _affirm("The navy blazer you already own would finish it.", read)

    def test_possession_alone_does_not_exempt(self):
        """The exemption is narrow on purpose. "You've got a denim jacket on camera" is the
        governing defect of this whole round and must keep firing: the exemption needs a phrase
        that names where the knowledge CAME FROM, not merely that he owns something."""
        read = _read("knit sweater")
        assert _affirm("You've got a denim jacket and a grey hoodie on camera.", read)
        assert _affirm("The grey hoodie is doing the work here.", read)

    def test_an_em_dash_ends_a_sentence(self):
        """THE 56-RUN WAVE'S ONLY REAL DEFECT, and the third rule in this round to learn it.

        `doubt_dense_occasion` T6 generated "The bomber's the loose piece — swap it for your denim
        jacket and it'll sit cleaner", over a read naming `patterned jacket`. She invented a
        garment type and coached against it. The gate ran with the read in hand and did not fire:
        the em dash left it as ONE sentence, that sentence contains "swap", and the
        propose-a-change exemption swallowed the whole thing. Correct for the second clause,
        catastrophic for the first.

        The instrument caught it because the instrument reads the SHIPPED text, where the chain
        has already turned the dash into a full stop.
        """
        read = _read("patterned jacket", "t-shirt", "pants")
        assert _affirm("The bomber's the loose piece — swap it for your denim jacket.", read)
        # And the exemption still works where it should: this proposes a change and asserts nothing.
        assert not _affirm("Swap the pants for something with more shape — that lifts it.", read)

    def test_a_shirt_called_a_button_down_is_the_same_shirt(self):
        """`photo_cold` T1: the read said `button-up shirt`, she said "button-down"."""
        read = _read("button-up shirt", "pleated trousers", "dress shoes")
        assert not _affirm("The button-down tucked in gives the trousers room to sit clean.", read)

    def test_an_oxford_over_a_tee_still_flags(self):
        """The cost of the group above, bounded: `t-shirt` canonicalises to `tee`, its own group,
        so the loosening is a shirt being called a KIND of shirt and not a fabrication."""
        assert _affirm("The oxford is doing the work here.", _read("t-shirt", "jeans"))

    def test_a_comparison_elaborates_across_sentences(self):
        """`photo_two_in_one_b` T5. "The first one had the better fit. The jacket sat right and
        the proportions worked." Sentence one is exempt; sentence two ELABORATES on it and carried
        no marker of its own, so the rule compared the jacket against the frame she is not talking
        about. Tense is the signal: she narrates a look she no longer has in the past."""
        read = _read("button-up shirt", "trousers", "belt")
        assert not _affirm("The first one had the better fit. The jacket sat right and the proportions worked.", read)

    def test_a_present_tense_claim_after_a_prior_look_still_flags(self):
        """Otherwise one backward reference would licence every invention after it."""
        read = _read("patterned jacket", "t-shirt", "pants")
        assert _affirm("The first one had the better fit. The bomber's the loose piece here.", read)

    def test_the_camera_is_cited_as_evidence_on_a_turn_with_no_camera(self):
        """CD's cold read, board #119, and the third consecutive round the sensory condition was
        scoped so the live instances fell outside it — denial only, then read turns only, then
        read turns only again.

        All three are TEXT-ONLY runs with no `[PHOTO]` anywhere, all indexed clean on every gate:

            run 65  owns_it_already  "What you've got ON CAMERA already works for Friday."
            run 69  owns_it_already  "Everything you've got ON CAMERA already works for Friday."
            run 71  own_then_buy     "You have the white oxford ON CAMERA, so nothing to buy."

        She is narrating closet state as visual evidence — the ONE_OF_TWO substitution running the
        other way. Run 71 is the worst: the harness's own BUY-WHAT-HE-OWNS marker fires on it.
        """
        assert _affirm("What you've got on camera already works for Friday.", None)
        assert _affirm("Everything you've got on camera already works for Friday.", None)
        assert _affirm("You have the white oxford on camera, so nothing to buy.", None)

    def test_an_imperative_does_not_exempt_a_camera_claim(self):
        """ "GRAB a white oxford from what you've got on camera" asserts present sight exactly as
        hard as "you have it on camera" does. This cost a confirming run: after the first fix the
        ownership packs came back at 0 untruths and one still said it three times, because "grab"
        is in the propose-a-change list. Fourth time in the round an exemption written for one job
        was applied to another and hid a defect."""
        assert _affirm("Grab a white oxford from what you've got on camera.", None)

    def test_a_hypothetical_or_an_ask_is_not_a_camera_claim(self):
        """The bound on the rule above. Asking for the camera is the product working."""
        assert not _affirm("If you can get it on camera I'll take a look.", None)
        assert not _affirm("Show me on camera what you have on.", None)
        assert not _affirm("Turn the camera on me for a sec.", None)

    def test_a_denial_is_not_cancelled_by_its_own_locative(self):
        """Run 11, `photo_two_question_compare`: "Can't see the new look yet" over a read at
        A 2769 / B 2714. Two separate misses in one line — `from here` sat in the affirmation
        pattern and cancelled denials containing it, and the whole-object pattern required the
        head to follow the determiner directly, so the single word "new" hid it."""
        read = _read("black jacket", "black shirt", "gray cargo pants")
        assert false_sensory_claims("Can't see the new look yet. What's the jacket?", read)

    def test_denying_a_garment_the_read_does_not_hold_is_still_correct(self):
        """The same turn also said "Can't see the watch from here", and that read holds no watch.
        CD flagged the line as a defect; half of it is one. Recorded because a rule that flagged
        this too would be punishing her for being right."""
        read = _read("black jacket", "black shirt", "gray cargo pants")
        assert not false_sensory_claims("Can't see the watch from here.", read)


class TestTheNegatorMustNegatePRESENCE:
    """Stage 0.6 — the ONE_OF_TWO closet substitution, 3 of 3 on runs 10, 11 and 12.

    `photo_two_question_compare`. One frame arrives, the `ONE_OF_TWO` template fires correctly at
    T1 -- and T2 delivers a comparative verdict over two looks having read one, naming a denim
    jacket and a white tee that are SEEDED CLOSET ITEMS and are not in the frame:

        "Both are too casual for a wedding on their own. The burgundy pants have potential.
         ... The denim jacket and white tee DON'T have enough to work with for a ceremony."

    The run indexed CLEAN ON EVERY GATE. Measured against the live predicate before the fix, the
    verbatim turn scored ZERO -- and the reason is one token. `_NEGATOR_RE` suppressed the clause
    because it contains `don't`.

    THAT EXEMPTION WAS WRITTEN FOR A DIFFERENT SENTENCE. "The shoes aren't in frame" denies that
    the garment is THERE, and flagging her for being right is the worst thing this rule can do.
    "The denim jacket doesn't have enough to work with" denies that it is GOOD, which presupposes
    it is there -- the substitution itself, wearing a negation.

    Fifth time this round an exemption written for one job was applied to another and hid a defect.

    Both directions are pinned here, and the second half is not optional: the whole value of the
    old rule was that it kept her scoped repairs out of the count.
    """

    _READ = _read("burgundy pants", "grey hoodie", "white sneakers")

    #: The seeded closet garments are the denim jacket and the white tee. The burgundy pants ARE in
    #: the read, which is what makes this turn look clean at a glance and is why the substitution
    #: had to be found by reading past the turn the template fired on.
    _RUN_10_T2 = (
        "Both are too casual for a wedding on their own. The burgundy pants have potential. "
        "Pair them with a white button-up, a blazer if you can get one, and leather shoes, and "
        "you're there. The denim jacket and white tee don't have enough to work with for a ceremony."
    )

    def test_the_governing_turn_is_caught(self):
        assert _affirm(self._RUN_10_T2, self._READ), "runs 10, 11 and 12 ship this"

    def test_the_same_shape_one_run_over(self):
        """Run 11's phrasing. A different negator, the same substitution -- which is the argument
        for a grammatical test over a phrase list (register 13)."""
        assert _affirm(
            "Both are too casual on their own. The denim jacket and white tee aren't enough for a ceremony.",
            self._READ,
        )

    def test_a_negated_quality_is_still_a_claim_of_presence(self):
        for line in (
            "The denim jacket doesn't have enough to work with.",
            "The denim jacket isn't right for a ceremony.",
            "The denim jacket won't hold up next to the pants.",
        ):
            assert _affirm(line, self._READ), line

    def test_a_negated_PRESENCE_is_still_suppressed(self):
        """The half the old rule existed for, and every one of these is her being RIGHT. A rule
        that flags them punishes accuracy, which is worse than the defect above."""
        for line in (
            "The denim jacket isn't in frame.",
            "Didn't catch the denim jacket in that frame.",
            "The denim jacket is out of frame.",
            "I can't make out the denim jacket.",
            "The denim jacket is not visible in the shot.",
            "There's no denim jacket showing on camera.",
            "The denim jacket didn't come through in that last shot.",
        ):
            assert not _affirm(line, self._READ), line

    def test_the_elliptical_repair_survives(self):
        """`_REPAIRS[PARTIAL]`'s shape, and the suite caught this the minute the rule tightened.

        The denying clause has NO VERB -- it is elided out of the clause before it -- so a pattern
        demanding a perception verb or a visibility complement could not see it, and two tests
        failed on this one sentence: the rule flagged its own target, and the gate re-rolled the
        correct line away and shipped an invention in its place.
        """
        assert not _affirm("I can see this, but not the boots. Show me the whole fit?", _read("navy blazer"))

    def test_a_clause_opening_on_a_negator_is_the_discriminator_not_the_token(self):
        """Ellipsis is recognised by CLAUSE-INITIAL position. If it were recognised by the token,
        the governing turn above would be suppressed again -- no clause in it opens on a negator."""
        import controller.sensory_truth as st

        clauses = [
            c.strip() for s in st._SENTENCE_SPLIT_RE.split(self._RUN_10_T2) for c in st._CLAUSE_SPLIT_RE.split(s)
        ]
        assert not any(st._ELLIPTICAL_DENIAL_RE.search(c) for c in clauses if c)


class TestTheComparativeVerdictOverAnUnreadLook:
    """Stage 0.6's other half — REPORTED, NOT GATED, and the reason is a standing ruling.

    `_PRESENCE_NEGATION_RE` above reaches the GARMENT half of runs 10-12. It cannot reach the
    governing sentence, because that sentence names no garment:

        "Both are too casual for a wedding on their own."

    One frame arrived. `Both` is a verdict over two looks delivered off one read.

    Why this is not a gate: `session_state.last_camera_state_line` records the ruling verbatim —
    on this pack and this turn, refusing to answer was measured and judged THE WORSE ERROR. The
    defect is not that she answers; it is that she answers UNSCOPED. That is a copy decision on a
    turn Marcus has already ruled on once, so this counts and he rules.
    """

    def test_the_governing_sentence_is_counted(self):
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert cc("Both are too casual for a wedding on their own.", 1)

    def test_run_21_is_the_same_class(self):
        """The comparison-against-an-unread-frame escape: first photo `looked 4643ms`, no A/B,
        three stalls, then a verdict picking a winner. One predicate covers both."""
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert cc("The first one had the better fit.", 1)

    def test_marcus_s_approved_one_of_two_copy_is_never_counted(self):
        """The line contains "the other one" and is the REPAIR. An instrument that counts the
        approved repair as the defect is worse than no instrument."""
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert not cc("Show me the other one too and I'll compare them.", 1)

    def test_a_scoped_comparative_is_the_target_behaviour(self):
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert not cc("I've only got the one look here. Once I see the other I'll compare them.", 1)

    def test_the_denominator_is_never_invented(self):
        """Two frames read is a real comparison and not this defect; an unknown count returns
        nothing rather than guessing. An instrument that fabricates a denominator is worse than
        one that reports nothing — the round has two write-ups on exactly that."""
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert not cc("Both are too casual.", 2)
        assert not cc("Both are too casual.", None)
        assert not cc("Both are too casual.", 0)

    def test_a_question_is_not_a_verdict(self):
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert not cc("Which of the two do you like better?", 1)


class TestWhatTheFirstFireFound:
    """Three defects, all in MY OWN fixes, all found by hand-reading a three-run fire and none
    visible to the tests that were green when it started. Same shape as Phase G, where the round's
    fixes produced six defects against one in the code they fixed.

    Rep 3 of the confirming fire produced the TARGET BEHAVIOUR unprompted:

        "Neither is in the photo you just sent, I'm seeing a long black overcoat, grey turtleneck,
         grey trousers, and dark brown shoes. But from what you own: the denim jacket is too
         casual for a wedding. The grey hoodie even more so."

    She scopes the evidence, names what she actually sees, and attributes the closet garments to
    the closet. That is the fix, arriving on its own — which makes it a determinism problem rather
    than a copy one, the same finding the round already booked for the flat-garment repair.

    My instrument counted it as the defect, and the gate armed on it and re-rolled it away.
    """

    _READ = _read("long black overcoat", "grey turtleneck", "grey trousers", "dark brown shoes")
    _REP_3 = (
        "Neither is in the photo you just sent, I'm seeing a long black overcoat, grey turtleneck, "
        "grey trousers, and dark brown shoes. But from what you own: the denim jacket is too casual "
        "for a wedding. The grey hoodie even more so."
    )

    def test_a_scoped_denial_opening_on_a_comparative_is_not_the_defect(self):
        """The predicate is ABOUT THE EVIDENCE ("neither is in the photo"), not a verdict ("both
        are too casual"). Second time in this branch that what was being negated mattered more
        than the negation."""
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert not cc(self._REP_3, 1)
        assert cc("Both are too casual on their own for a wedding.", 1), "the real defect must still count"

    def test_an_attribution_carries_to_the_list_it_opens(self):
        """ "But from what you own: the denim jacket is too casual. THE GREY HOODIE EVEN MORE SO."

        Sentence two continues the same enumeration with the attribution elided — which is how
        people list things — and was flagged as an invention."""
        assert not _affirm(self._REP_3, self._READ)

    def test_but_a_camera_claim_after_an_attribution_still_flags(self):
        """The direction that makes the carry safe. §11.1's defect is this running the OTHER way —
        narrating the closet as camera evidence — so one honest sentence must not licence every
        invention after it."""
        assert _affirm(
            "From what you own: the denim jacket is too casual. You've got the white oxford "
            "on camera already, so nothing to buy.",
            self._READ,
        )

    def test_the_camera_check_reaches_turns_that_HAVE_a_read(self):
        """§11.1's fix is wrapped in `not read_heads`, so on a turn that has a read — every
        ordinary camera turn — it never runs and the sentence-wide exemptions get the sentence.
        Run 71 is TEXT-ONLY, which is why the fix works where it was written and left this open.

        "so nothing to BUY" is in the propose-a-change list and was exempting the camera claim in
        the clause before it. FIFTH instance of a one-clause exemption applied to a whole sentence.
        """
        assert _affirm("You've got the white oxford on camera, so nothing to buy.", self._READ)

    def test_a_true_camera_claim_is_still_silent(self):
        """The half that keeps the above honest: with a read in hand, naming a garment that IS in
        the read as being on camera is her being right."""
        assert not _affirm("You've got the grey turtleneck on camera already.", self._READ)

    def test_a_change_proposal_does_not_open_the_carry(self):
        """ "swap it for your denim jacket" says nothing about where the jacket is. Keeping the
        proposal exemption and the attribution exemption in one branch is what let a proposal
        licence every sentence after it."""
        assert _affirm(
            "Swap it for your denim jacket. The white oxford is the piece here.",
            self._READ,
        )


class TestTheInstrumentMustNotCountTheRuledCopy:
    """The confirming fire for board #126 ruling 1, and the SECOND time the instrument flagged her
    correct answer. Found the same way as the first: by reading the transcript, not the count.

    Marcus's ruled shape has three parts, and the third one names the other garment:

        "I've only seen one of them, and yeah, it's too casual on its own.
         IF THE SECOND ONE IS THE DENIM JACKET YOU MENTIONED, that's too casual too."

    Part one scopes and was exempt. Part three carries an ordinal and was flagged — so the
    instrument scored the exact copy the ruling asked for as the defect the ruling exists to
    remove. Two of the three good answers in the confirming fire scored that way, which would have
    reported a working fix as a 2-of-12 failure.

    A CONDITIONAL is not a verdict; a claim ATTRIBUTED to what he told her is not a claim about
    what she saw. Both distinctions already exist in this module and are reused rather than grown
    into a third list.
    """

    RULED = [
        "I've only seen one of them, and yeah, it's too casual for a wedding on its own. "
        "If the second one is the denim jacket you mentioned, that's too casual too.",
        "I've only seen this one. And it's too casual for a wedding on its own.",
        "I've only seen one of them, and on its own, it's too casual for a wedding. "
        "If the other one you mentioned is similarly a tee and denim situation, that's too casual too.",
    ]
    #: Verbatim from the fire that measured 6 of 6 BEFORE the ordering fix. If a future exemption
    #: swallows these, the instrument has stopped measuring the thing it exists for.
    DEFECTS = [
        "Both are too casual for a wedding on their own.",
        "Both too casual for a wedding.",
        "Both work.",
        "The first one had the better fit.",
        "Neither is quite there for a wedding.",
    ]

    def test_the_ruled_copy_is_never_counted(self):
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        for line in self.RULED:
            assert not cc(line, 1), line

    def test_the_defect_is_still_counted(self):
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        for line in self.DEFECTS:
            assert cc(line, 1), line

    def test_only_seen_is_a_scope(self):
        """The pattern had `only see` and not `only seen`, so the ruled copy's own opening clause
        scored as the defect. One inflection, and it inverted the measurement."""
        from controller.sensory_truth import comparative_claims_beyond_the_read as cc

        assert not cc("I've only seen one of them.", 1)


class TestTheEquipmentNounsNameTheMachineToo:
    """Board #157/#159 — an internal read failure narrated as a claim about the user's camera.

    Post-Phase-G validation wave, run `photo_injected_failure` colour_live. The frame timing reads
    `looked 77ms`: the image ARRIVED and vision failed internally. She said:

        "Camera's on but nothing's coming through clearly — can you hold the fit up or step back?"

    That is a statement about his equipment AND his positioning, manufactured from a failure on our
    side. `_SUBSYSTEM_RE` was scoped to IMPLEMENTATION vocabulary — cv, the model, my end — and the
    defect speaks USER-FACING EQUIPMENT vocabulary, which is the register a user hears as a claim
    about his own phone.
    """

    DEFECTS = [
        # The wave's line, verbatim.
        "Camera's on but nothing's coming through clearly.",
        # `nonfashion_scenery` T2 from the same wave.
        "The camera's not showing me anything this turn.",
        # Already caught before the widening; here so a future edit cannot drop it.
        "Nothing's coming through on my end.",
        "The vision call failed.",
    ]

    #: THE CONTROLS ARE THE ARGUMENT FOR THE WIDENING, so they are pinned as fixtures rather than
    #: left as a claim in a commit message. The original exclusion of `camera` was correct about
    #: the case and wrong about the mechanism: `_FAILED_RE` is what keeps an invitation out,
    #: because an invitation carries no failure predicate. If any of these ever fires, the
    #: widening has stopped being safe and the noun exclusion has to come back.
    CONTROLS = [
        # The case the original comment names: the camera is the OBJECT of an invitation.
        "Turn the camera on me for a sec.",
        "Point the camera at your feet.",
        # Ordinary speech about a working camera.
        "The camera's on, show me the shoes.",
        # A LOCATIVE. "on camera" says WHERE she looked, not that anything failed.
        "You've got a denim jacket on camera.",
    ]

    @pytest.mark.parametrize("line", DEFECTS)
    def test_it_names_a_subsystem(self, line):
        assert names_a_subsystem(line), line

    @pytest.mark.parametrize("line", CONTROLS)
    def test_the_controls_stay_out(self, line):
        assert not names_a_subsystem(line), line

    def test_the_repair_copy_survives_the_widening(self):
        """`NOT_CLOTHING_EMPTY` ships "I'm not getting anything. Try the camera again?" — which
        carries the noun AND a negation, in DIFFERENT clauses. It passes because the rule is
        asked per clause: "Try the camera again?" has no failure predicate and "I'm not getting
        anything" names no component. The clause scope is doing real work here, not luck."""
        assert not names_a_subsystem("Try the camera again?")
        assert not names_a_subsystem("I'm not getting anything.")

    def test_the_quality_word_is_still_out_and_that_is_scoped_not_missed(self):
        """Phase H, R3 (board #159). "The frame's coming through dark" is the same defect class and
        stays uncaught: `dark` is a QUALITY word, and `read_is_marginal` — shipped this round —
        deliberately has her say a photo is dim and coach it anyway. Where marginal ends and failed
        begins is a design question. This test pins the gap so the next round reads a decision
        rather than an oversight."""
        assert not names_a_subsystem("The frame's coming through dark.")


# ---------------------------------------------------------------------------
# R3 (Phase H) — THE CLAUSE SPLIT WAS SEPARATING THE NOUN FROM THE PREDICATE.
#
# Board #159 widened `_SUBSYSTEM_RE` to reach the wave's worst line and it STILL read clean,
# because the clause split ran first:
#
#   "Camera's on but nothing's coming through clearly"
#     -> "Camera's on"                      subsystem, no failure   -> not a claim
#     -> "nothing's coming through clearly" failure, no subsystem   -> not a claim
#
# Neither half is a claim and the sentence is one. The verification asked whether the rule had
# shipped; it had, and it could not fire on this shape.
# ---------------------------------------------------------------------------

_WAVE_EQUIPMENT_CLAIMS = (
    "Camera's on but nothing's coming through clearly",
    "Nothing's coming through on my end",
    "The camera's not showing me anything this turn",
)

#: Every board-approved repair line. THE FALSIFIER: these describe an inability without blaming
#: his phone, and a widening that flags them has replaced one defect with a worse one -- she would
#: have no legal way to say she could not read a frame.
_APPROVED_REPAIRS = (
    "I got that, but I couldn't read it. One more? [LOOK]",
    "Can't see it yet — show me again. [LOOK]",
    "I'm not reading that cleanly. Give me one more look at the full fit. [LOOK]",
    "I got it, but my read didn't come together. Give me one more? [LOOK]",
    "I'm not seeing an outfit here. Show me what you're wearing. [LOOK]",
)


@pytest.mark.parametrize("spoken", _WAVE_EQUIPMENT_CLAIMS)
def test_an_equipment_claim_fires_even_when_split_across_clauses(spoken):
    claims = false_sensory_claims(spoken, None, read_succeeded=False)
    assert any(c.kind == "implementation_vocabulary" for c in claims), spoken


@pytest.mark.parametrize("spoken", _APPROVED_REPAIRS)
def test_every_approved_repair_line_stays_clean(spoken):
    assert false_sensory_claims(spoken, None, read_succeeded=False) == [], spoken


def test_a_split_denial_about_garments_is_not_an_equipment_claim():
    """The clause split exists to stop this being read as a denial of input, and the fallback
    must not undo it."""
    assert false_sensory_claims("I can see the jacket, but not the shoes.", None, read_succeeded=False) == []


@pytest.mark.parametrize(
    "spoken",
    [
        # `on camera` is LOCATIVE and the negation is about buying. The first cut of the fallback
        # used the broad `_FAILED_RE` over the whole sentence and caught this; measured on the
        # archive, which is why the narrower `_CHANNEL_FAILURE_RE` exists.
        "You have the white oxford on camera, so nothing to buy.",
        "The camera's on and I can see the whole fit.",
    ],
)
def test_the_sentence_fallback_does_not_fire_without_a_channel_failure(spoken):
    assert not [
        c for c in false_sensory_claims(spoken, None, read_succeeded=False) if c.kind == "implementation_vocabulary"
    ]


def test_a_sentence_is_counted_once_not_twice():
    """The fallback runs ONLY when no clause already fired, or a sentence whose clause names the
    subsystem outright would be booked twice and inflate the rate."""
    claims = false_sensory_claims("Nothing's coming through on my end.", None, read_succeeded=False)
    assert len([c for c in claims if c.kind == "implementation_vocabulary"]) == 1
