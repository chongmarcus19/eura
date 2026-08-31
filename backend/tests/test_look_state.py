"""W1 — evidence integrity. No valid observation, no claim about the current outfit.

THE FINDING. With the vision call returning empty she produced a confident comparative
verdict about clothes she never saw, sourced the garments from the seeded closet, and
carried it three turns with no hedge. The mechanism is three facts: `call_verdict_llm`
RAISES, `_fire_background_reasoner` SWALLOWS, and `score_outfit_from_photo` NEVER RAISES —
it returns `{"score": 0, "reasoning": "Error during analysis: ..."}`, which maps to a
confident negative. A failed read became an opinion because failure and not-yet were the
same absent verdict.

WHAT THE 27-PHOTO AUDIT CHANGED. The repair ALREADY EXISTS and fires one time in eight on
identical degraded photos — so this is a determinism problem, not a copy problem. And two
states the plan did not have: OBSERVATION and THE READ can disagree while both succeed,
and a look can succeed while not containing the thing he asked about.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.look_state import (
    LookState,
    classify_look,
    may_claim_outfit,
    may_write_closet,
    observation_self_reported_failure,
    repair_line,
    scope_covers,
)

_CAP = 30  # the coaching word cap


def _art(garments, *, occluded=None, full_body=True, judgment=""):
    art = {
        "perception": {
            "garments": list(garments),
            "framing": {"occluded": list(occluded or []), "full_body_visible": full_body},
        }
    }
    if judgment:
        art["verdict_block"] = {"verdict": {"judgment": judgment}}
    return art


_TOP = {"role": "top", "description": "navy polo"}


class TestClassification:
    def test_no_frame_is_not_a_failure(self):
        """Nothing arrived to fail. Distinct from a look that failed, because the repair for
        one is "show me" and for the other is nothing at all."""
        assert classify_look(has_frame=False) is LookState.NO_IMAGE

    def test_a_raised_reasoner_is_the_baseline_failure(self):
        assert classify_look(has_frame=True, reasoner_failed=True) is LookState.INVALID_MODEL_OUTPUT

    def test_a_photo_nothing_could_read_is_low_quality(self):
        """The degraded family: a frame arrived and no garment came back from either stage."""
        assert classify_look(has_frame=True, artifact=_art([])) is LookState.LOW_QUALITY_IMAGE

    def test_the_two_stages_disagreeing_is_its_own_state(self):
        """Twice in 43 audit cells OBSERVATION returned zero garments while THE READ — which
        is multimodal and looks at the photo itself — returned a confident judgment about a
        jacket. Both "succeeded". Nothing in run_ab asks whether they agree."""
        art = _art([], judgment="The jacket's bold pattern makes it a standout piece.")
        assert classify_look(has_frame=True, artifact=art) is LookState.STAGE_DISAGREEMENT

    def test_a_declined_read_is_not_a_disagreement(self):
        """THE READ CAN say it has nothing — one junk cell returned judgment "n/a". Reading
        that as a disagreement would turn correct behaviour into a defect."""
        art = _art([], judgment="n/a")
        assert classify_look(has_frame=True, artifact=art) is LookState.LOW_QUALITY_IMAGE

    def test_an_occluded_region_is_a_partial_view(self):
        art = _art([_TOP], occluded=["footwear"], full_body=False)
        assert classify_look(has_frame=True, artifact=art) is LookState.PARTIAL_OCCLUDED_VIEW

    def test_a_clean_read_is_a_clean_read(self):
        assert classify_look(has_frame=True, artifact=_art([_TOP])) is LookState.SUCCESSFUL_OBSERVATION

    def test_a_look_still_in_flight_is_not_a_failure(self):
        """A frame with no artifact and no raised error has not failed — it has not finished.
        Treated as NO_IMAGE for claims (she may not describe what nothing has read) and the
        prewarm supersedes it moments later."""
        assert classify_look(has_frame=True, artifact=None) is LookState.NO_IMAGE


class TestTheClaimsPolicy:
    @pytest.mark.parametrize(
        "state",
        [
            LookState.NO_IMAGE,
            LookState.INVALID_MODEL_OUTPUT,
            LookState.LOW_QUALITY_IMAGE,
            LookState.STAGE_DISAGREEMENT,
        ],
    )
    def test_no_valid_observation_means_no_claim(self, state):
        assert may_claim_outfit(state) is False

    @pytest.mark.parametrize(
        "state",
        [LookState.PARTIAL_OCCLUDED_VIEW, LookState.INSUFFICIENT_SCOPE, LookState.SUCCESSFUL_OBSERVATION],
    )
    def test_a_real_look_permits_a_claim(self, state):
        assert may_claim_outfit(state) is True

    def test_an_unknown_state_is_permissive(self):
        """A state nobody has reasoned about must not mute her — that would look exactly like
        the model going quiet, which is a worse failure than the one being fixed."""
        assert may_claim_outfit("something_nobody_wrote") is True
        assert may_claim_outfit(None) is True


class TestTheWritePolicy:
    """CD's gap, sharpened. `closet_ingest` runs a SECOND, INDEPENDENT CV read off the raw
    frame — SegFormer/u2net + FashionCLIP, not OBSERVATION — and it both writes closet_items
    and feeds cv_context into the coaching turn. The pollution runs both ways."""

    @pytest.mark.parametrize("state", [LookState.LOW_QUALITY_IMAGE, LookState.NO_IMAGE])
    def test_an_unreadable_frame_may_not_write(self, state):
        """Seen items land at high confidence and decay slowly, so a bad frame's rows are
        silent, cumulative, and outlive the session."""
        assert may_write_closet(state) is False

    def test_a_reasoner_parse_failure_still_permits_the_write(self):
        """A REASONER failure does not prove the SEGMENTER failed — they are different
        pipelines looking at the same pixels. Blocking here would punish one for the other."""
        assert may_write_closet(LookState.INVALID_MODEL_OUTPUT) is True

    def test_a_stage_disagreement_still_permits_the_write(self):
        """The argument is between two reasoner stages. The segmenter is a third, independent
        read and is not party to it."""
        assert may_write_closet(LookState.STAGE_DISAGREEMENT) is True

    def test_a_partial_view_still_permits_the_write(self):
        """The pixels were fine, the read was partial. A cropped body still contains real
        garments and the segmenter reads what it can see."""
        assert may_write_closet(LookState.PARTIAL_OCCLUDED_VIEW) is True

    def test_the_two_policies_are_genuinely_different(self):
        """If they agreed everywhere, one of them would be redundant — and the reason they do
        not is that saying something and recording something have different evidence bars."""
        assert may_claim_outfit(LookState.INVALID_MODEL_OUTPUT) != may_write_closet(LookState.INVALID_MODEL_OUTPUT)


class TestTheRepairCopy:
    @pytest.mark.parametrize(
        "state",
        [LookState.INVALID_MODEL_OUTPUT, LookState.LOW_QUALITY_IMAGE, LookState.STAGE_DISAGREEMENT],
    )
    def test_every_repair_carries_the_marker(self, state):
        """The camera-reach ban was RETIRED 2026-07-13 — she can open the camera. The live
        risk is the inverse: `asked_to_look_without_marker` logs a CAMERA_MISS when her words
        ask to see and no marker rides along. A repair that asks without [LOOK] IS that
        defect. The one line the audit already produced carries it."""
        assert "[LOOK]" in repair_line(state)

    @pytest.mark.parametrize("state", list(LookState))
    def test_every_repair_is_inside_the_coaching_cap(self, state):
        line = repair_line(state, region="shoes")
        assert len(line.split()) <= _CAP, f"{state.value}: {len(line.split())} words"

    def test_a_successful_look_owes_no_repair(self):
        assert repair_line(LookState.SUCCESSFUL_OBSERVATION) == ""

    def test_a_partial_view_names_the_region_it_could_not_see(self):
        """A generic "I couldn't see it" on a question about the shoes is barely better than
        the wrong answer."""
        assert "shoes" in repair_line(LookState.PARTIAL_OCCLUDED_VIEW, region="shoes")

    def test_a_partial_view_with_no_named_region_says_nothing(self):
        """She CAN see most of it. Volunteering a failure with nothing to attach it to would
        turn a good partial read into an apology."""
        assert repair_line(LookState.PARTIAL_OCCLUDED_VIEW) == ""

    def test_the_disagreement_line_does_not_diagnose_the_frame(self):
        """Both stages saw the photo and read it differently, so it may be perfectly sharp.
        Saying "blurry" would be a guess about the one thing we know we cannot judge."""
        assert "blurry" not in repair_line(LookState.STAGE_DISAGREEMENT).lower()

    def test_no_repair_line_reaches_for_the_camera_itself(self):
        """She asks the USER to show her. She never claims to open it herself."""
        for state in LookState:
            line = repair_line(state, region="shoes").lower()
            assert "i'll open" not in line and "let me turn" not in line


class TestScopeCovers:
    def _slot(self, phrase):
        return {"navy polo": "base", "brown boots": "feet"}.get(phrase, "")

    def test_a_look_that_contains_the_region_covers_it(self):
        art = _art([{"role": "feet", "description": "brown boots"}])
        assert scope_covers(art, "feet", self._slot) is True

    def test_a_look_that_does_not_contain_it_says_so(self):
        """The audit case: "does this work with what I have on" over a held-up garment. She
        answered "Yeah, this works" and THEN asked what it is with."""
        art = _art([{"role": "top", "description": "navy polo"}])
        assert scope_covers(art, "feet", self._slot) is False

    def test_nothing_to_check_means_covered(self):
        """UNDER-FIRING IS THE CHOSEN FAILURE MODE. A false "not covered" makes her refuse a
        question she can see the answer to, which is worse than a missed hedge by a distance."""
        assert scope_covers(_art([_TOP]), "", self._slot) is True
        assert scope_covers(_art([]), "feet", self._slot) is True
        assert scope_covers(_art([_TOP]), "feet", None) is True

    def test_an_exploding_slot_function_does_not_mute_her(self):
        def _boom(_):
            raise RuntimeError("boom")

        assert scope_covers(_art([_TOP]), "feet", _boom) is True


class TestTheSessionCarriesIt:
    def test_a_new_frame_clears_the_previous_verdict_on_readability(self):
        """A stale SUCCESSFUL_OBSERVATION would license claims about a photo nothing has read
        — the defect, one frame later."""
        from controller.session_state import SessionState

        s = SessionState(session_id="s", user_id="u")
        s.look_state = LookState.SUCCESSFUL_OBSERVATION.value
        s.update_frame(b"a new photo")
        assert s.look_state is None

    def test_clearing_temporary_state_clears_it(self):
        from controller.session_state import SessionState

        s = SessionState(session_id="s", user_id="u")
        s.update_frame(b"photo")
        s.look_state = LookState.LOW_QUALITY_IMAGE.value
        s.clear_temporary_state()
        assert s.look_state is None


class TestTheNarratorGate:
    def _state(self, look):
        from controller.session_state import SessionState

        s = SessionState(session_id="s", user_id="u")
        s.update_frame(b"photo")
        s.look_state = look
        return s

    def test_a_failed_look_produces_a_repair_instead_of_a_verdict(self):
        from controller.handlers.rating_handlers import _look_repair

        line = _look_repair(self._state(LookState.LOW_QUALITY_IMAGE.value))
        assert line and "[LOOK]" in line

    def test_a_good_look_produces_no_repair(self):
        from controller.handlers.rating_handlers import _look_repair

        assert _look_repair(self._state(LookState.SUCCESSFUL_OBSERVATION.value)) == ""

    def test_an_unclassified_look_produces_no_repair(self):
        """No look attempted is not a failed look, and interrupting a text turn with "show me
        again" would be its own defect."""
        from controller.handlers.rating_handlers import _look_repair

        assert _look_repair(self._state(None)) == ""

    def test_it_never_raises(self):
        from controller.handlers.rating_handlers import _look_repair

        class _Boom:
            @property
            def look_state(self):
                raise RuntimeError("boom")

        assert _look_repair(_Boom()) == ""


class TestTheIngestHonoursTheWritePolicy:
    """Reuses `test_closet_ingest`'s own fakes rather than building a second set — two
    doubles for one seam is how a fake drifts from the real client, which is exactly the
    defect that let three mart failures pass their tests (board #767)."""

    @staticmethod
    def _ingest(**kw):
        from controller import closet_ingest
        from tests.test_closet_ingest import _embed_from_sentinel, _FakeExt, _FakeSegmenter

        args = dict(
            user_id="u",
            segmenter=_FakeSegmenter([_FakeExt("top", [1.0, 0.0])]),
            embed_fn=_embed_from_sentinel,
            existing_fetch=lambda _u: [],
            insert_fn=lambda item: "id-1",
        )
        args.update(kw)
        return closet_ingest.ingest_frame("frame", **args)

    def test_a_refused_policy_writes_nothing_and_says_so(self):
        """ "Nothing was extracted" and "we extracted and declined to keep it" are different
        facts. A summary that conflated them would make the policy impossible to audit."""
        calls = []
        summary = self._ingest(insert_fn=lambda item: calls.append(item), should_persist=lambda: False)
        assert calls == []
        assert summary["withheld"] is True
        assert summary["inserted"] == 0

    def test_a_refused_policy_also_withholds_cv_context(self):
        """The half that reaches SPEECH. `_build_coaching_context` feeds cv_context.items into
        the coaching turn, so garments from an unreadable frame become garments she talks
        about — very plausibly the actual source of the "closet-sourced garments" finding.
        Blocking the write and leaking the context would fix only the quieter half."""
        summary = self._ingest(should_persist=lambda: False)
        assert summary["cv_context"] is None

    def test_an_exploding_policy_does_not_drop_a_good_frame(self):
        def _boom():
            raise RuntimeError("boom")

        summary = self._ingest(should_persist=_boom)
        assert not summary.get("withheld")
        assert summary["extracted"] >= 1


class TestObservationSelfReportsItsOwnFailure:
    """Board #8 ruling 1 — rule from evidence, not from n=2 blind.

    `framing.read_confidence` separates the 2026-08-27 audit PERFECTLY: across 43 graded
    cells, `low` occurs on exactly the three where OBSERVATION returned zero garments and
    nowhere else; all 31 `high` and 9 `medium` cells returned garments. No exceptions either
    way. So the disagreement is not a question of which stage to believe in general — the
    field that says which one to believe here already exists and nothing read it.

    Both disagreeing cells carry `low`, and on both THE READ was right, verified by opening
    the photos: IMG_3820 is a bold patterned sherpa fleece held up to the camera (THE READ:
    "bold patterned fleece outerwear"), and PS 10.53.08 is a marketplace grid of twelve
    hoodies (THE READ: "the COLLECTION showcases a RANGE of hoodies").

    Exposed as a PREDICATE, not wired into precedence: n=2 is not enough to rule, and the
    shipped fallback — refuse the claim, ask for another look — is safe in both directions.
    """

    def test_low_confidence_is_reported(self):
        assert observation_self_reported_failure(_art([], full_body=False) | {}) is False
        art = {"perception": {"garments": [], "framing": {"read_confidence": "low"}}}
        assert observation_self_reported_failure(art) is True

    @pytest.mark.parametrize("conf", ["high", "medium", "", None])
    def test_anything_else_is_not(self, conf):
        art = {"perception": {"garments": [], "framing": {"read_confidence": conf}}}
        assert observation_self_reported_failure(art) is False

    def test_it_does_not_change_the_state_machine(self):
        """Ruling 1 says do NOT set a precedence rule yet. A low-confidence silence with THE
        READ also silent is still an unreadable frame; only THE READ speaking makes it a
        disagreement."""
        silent = {"perception": {"garments": [], "framing": {"read_confidence": "low"}}}
        assert classify_look(has_frame=True, artifact=silent) is LookState.LOW_QUALITY_IMAGE

    def test_the_read_speaking_is_what_makes_it_a_disagreement(self):
        art = {
            "perception": {"garments": [], "framing": {"read_confidence": "low"}},
            "verdict_block": {"verdict": {"judgment": "The jacket's bold pattern stands out."}},
        }
        assert classify_look(has_frame=True, artifact=art) is LookState.STAGE_DISAGREEMENT


class TestTheRuledRepairCopy:
    """Board #8 ruling 2. The audit's own line ships; the three Codex drafts are retired."""

    RULED = "Can't see it yet — show me again. [LOOK]"

    def test_the_ruled_line_is_what_ships_for_an_unreadable_photo(self):
        """Board #8 ruling 2 ruled THIS LINE for the case it was written about: the pixels do
        not support a read."""
        assert repair_line(LookState.LOW_QUALITY_IMAGE) == self.RULED

    def test_an_analysis_failure_no_longer_borrows_that_line(self):
        """A4 (Phase E) — THE CONFLATION THE RULING DID NOT AUTHORISE.

        Both states shipped one string. Ruling 2 was about the low-quality line's copy defect
        ("turn the camera on me"), not about the two states sharing an answer. Marcus's Phase E
        plan requires five states and five lines, and "Can't see it yet, show me again" on an
        ANALYSIS failure tells him to re-shoot a photo that was fine.

        This is where the improvised false system states came from: two conflated states and one
        empty one leave the model to invent the difference, and it invented "Nothing's coming
        through on my end" for a photo that arrived.
        """
        assert repair_line(LookState.INVALID_MODEL_OUTPUT) != self.RULED
        assert repair_line(LookState.INVALID_MODEL_OUTPUT), "an analysis failure owes a repair"
        assert "[LOOK]" in repair_line(LookState.INVALID_MODEL_OUTPUT)

    def test_no_image_is_no_longer_silent(self):
        """It was "", so the turn fell through to `_coach_rating_blind` -- a free LLM call told
        it has no photo. That is the generator of the false system states, not a bystander."""
        assert repair_line(LookState.NO_IMAGE), "a missing photo owes a line, not a blind coach"

    def test_the_first_three_states_all_say_different_things(self):
        """Five states, five lines. Any two sharing a string is the defect A4 names."""
        lines = [
            repair_line(LookState.NO_IMAGE),
            repair_line(LookState.LOW_QUALITY_IMAGE),
            repair_line(LookState.INVALID_MODEL_OUTPUT),
        ]
        assert len(set(lines)) == 3, lines

    def test_no_repair_line_asserts_a_transmission_failure(self):
        """The exact defect: claiming the photo did not arrive when it did.

        `rating_handlers.FORK_READ_FAILED_LINE` still says this and is NOT covered here -- it is
        board-approved copy from #505 and changing it is Marcus's lane. This guards the table.
        """
        for state in LookState:
            line = repair_line(state, region="shoes").lower()
            for claim in ("come through", "coming through", "camera isn't on", "didn't receive"):
                assert claim not in line, f"{state.value}: {line!r} blames the transport"

    def test_the_rotation_is_deterministic_and_ships_with_one_variant(self):
        """The mechanism for Marcus's copy, behaviour-identical until he writes it.

        Five fixed strings on the turns a user hits repeatedly is how "have fun tonight" got
        into 12 of 12 runs. State selection stays deterministic; the surface does not have to
        be -- and INDEXED, never sampled, so a transcript still replays exactly.
        """
        for state in LookState:
            base = repair_line(state, region="shoes")
            for turn in range(5):
                assert repair_line(state, region="shoes", rotation=turn) == base
            assert repair_line(state, region="shoes", rotation=-1) == base

    def test_the_copy_defect_is_gone(self):
        """It shipped as "turn the camera on me", which reads as point the camera AT EURA."""
        for state in LookState:
            assert "camera on me" not in repair_line(state, region="shoes")

    def test_no_codex_draft_survives(self):
        drafted = ("too blurry", "hold still", "Tilt the camera down", "I didn't catch the outfit")
        for state in LookState:
            line = repair_line(state, region="shoes")
            for phrase in drafted:
                assert phrase not in line, f"{state.value} still carries a retired draft"


class TestInsufficientScopeIsReachable:
    """Approved in ruling 2 for the case A5 found: a SUCCESSFUL look at the wrong half of the
    question. Asked "does this work with what I have on" over a held-up garment she said
    "Yeah, this works" and THEN asked what it is with. Nothing is occluded and the frame is
    fine — the region asked about was never in it, which partial-occlusion does not cover."""

    def _state(self):
        from controller.session_state import SessionState

        s = SessionState(session_id="s", user_id="u")
        s.update_frame(b"photo")
        s.set_verdict(
            {"perception": {"garments": [{"role": "top", "description": "basketball jersey"}], "framing": {}}},
            frame_hash="h",
        )
        s.look_state = LookState.SUCCESSFUL_OBSERVATION.value
        return s

    def test_a_question_about_an_unseen_region_produces_a_repair(self):
        from controller.handlers.rating_handlers import _scope_repair

        line = _scope_repair(self._state(), "does this work with the shoes")
        assert "shoes" in line and "[LOOK]" in line

    def test_it_does_not_stamp_the_frame_scoped_state(self):
        """SCOPE IS A FACT ABOUT THE QUESTION, NOT THE FRAME. The same photo is in scope for
        "does the jacket work" and out of scope for "and the shoes?". Stamping it onto
        session state left `look_state` reporting INSUFFICIENT_SCOPE for every later reader
        of that frame — A1's scorer included — when it was only true of one turn."""
        from controller.handlers.rating_handlers import _scope_repair

        s = self._state()
        _scope_repair(s, "does this work with the shoes")
        assert s.look_state == LookState.SUCCESSFUL_OBSERVATION.value

    def test_a_later_in_scope_question_on_the_same_frame_is_unaffected(self):
        """The regression the stamp would have caused: one out-of-scope question must not
        make the whole frame read as out of scope."""
        from controller.handlers.rating_handlers import _scope_repair

        s = self._state()
        assert _scope_repair(s, "does this work with the shoes")
        assert _scope_repair(s, "does this jersey work") == ""

    def test_a_question_about_a_region_that_IS_in_frame_passes(self):
        from controller.handlers.rating_handlers import _scope_repair

        assert _scope_repair(self._state(), "does this jersey work") == ""

    def test_no_focal_garment_means_no_scope_to_fall_short_of(self):
        """Volunteering a limitation nobody asked about turns a good read into an apology."""
        from controller.handlers.rating_handlers import _scope_repair

        assert _scope_repair(self._state(), "how does this look") == ""

    def test_it_says_it_the_way_he_said_it(self):
        """`focal_target` canonicalises to the singular, and "not the SHOE" is not a sentence
        anyone says."""
        from controller.handlers.rating_handlers import _scope_repair

        assert "the shoes" in _scope_repair(self._state(), "does this work with the shoes")

    def test_a_failed_look_is_handled_upstream_not_here(self):
        """`_look_repair` owns the failure states. Two repairs on one turn would be two
        apologies."""
        from controller.handlers.rating_handlers import _scope_repair

        s = self._state()
        s.look_state = LookState.LOW_QUALITY_IMAGE.value
        assert _scope_repair(s, "does this work with the shoes") == ""
