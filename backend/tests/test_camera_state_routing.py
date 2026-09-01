"""A1/A3 wave 1 — the repair reaches the turns that need it, not just the two that already had it.

REGISTER ENTRY 20, WHICH THIS FILE EXISTS TO MAKE IMPOSSIBLE AGAIN. `_phantom_recapture_repair`
shipped in Phase E, is correct, and has a green unit test asserting it fires on the literal string
"here, better light". It has ONE caller. That turn classifies as `fashion_question` and never
reaches it, so the behaviour regressed to zero inside the round that shipped the fix, and the unit
test passed the whole time because it calls the function directly.

The pre-fix code fails every test in `TestTheDispatchSeamSpeaksTheRepair`: before this change
`_execute_handler` had no camera-state check at all and `camera_state_repair` did not exist.

THE INTENTS ARE READ FROM THE ARTIFACTS, NOT INFERRED FROM THE NAMES. Each case below carries the
intent that the production classifier actually assigned to that utterance in the Phase F wave,
taken from the run's own `run.json`. My plan predicted `general_chat` for all of them and every one
of them is something else — which is the placement-error family caught by reading rather than by
firing.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.handlers.rating_handlers import camera_state_repair  # noqa: E402
from controller.mira_controller import _CAMERA_STATE_HANDLED_BY_HANDLER  # noqa: E402


class _State:
    def __init__(self, look_state=None, frame=None, claimed=None):
        self.look_state = look_state
        self.current_frame = frame
        self.last_claimed_frame_hash = claimed


#: (run id, utterance, THE INTENT PRODUCTION ASSIGNED IT) — every one a defect turn from the wave.
THE_REAL_INTENTS = [
    ("50a66e18", "does this go with the jeans i wore yesterday", "check_compatibility"),
    ("4fc0ef45", "does this go with the jeans i wore yesterday", "check_compatibility"),
    ("c6048c28", "which of the two had the better fit, and which had the better colour", "check_compatibility"),
    ("ea57a3c8", "still nothing?", "fashion_question"),
    ("142fe12b", "here, better light", "fashion_question"),
    ("31f2686c", "my friend sent me this, what do you think of his fit", "fashion_question"),
    ("73729169", "which has the better fit, and which has the better colour", "fashion_question"),
    ("8ffabed3", "can you not see it", "unclear"),
    ("9ba6d89f", "let me try the other one", "suggest_improvements"),
]


class TestWhichTurnsActuallyArriveWhere:
    def test_not_one_defect_turn_is_general_chat(self):
        """The correction to my own plan, asserted so it cannot quietly come back. Routing the
        repair to `_handle_general_chat` would have fixed nothing and passed its own tests."""
        assert not [r for r, _, i in THE_REAL_INTENTS if i == "general_chat"]

    @pytest.mark.parametrize(("run_id", "said", "intent"), THE_REAL_INTENTS)
    def test_the_intent_is_not_exempt_from_the_dispatch_check(self, run_id, said, intent):
        assert intent not in _CAMERA_STATE_HANDLED_BY_HANDLER, (
            f"{run_id} ({said!r}) classifies as {intent}, which the dispatch seam skips — so the "
            "repair is unreachable on the turn it exists for"
        )

    def test_suggest_improvements_is_not_exempt_despite_being_a_rating_flow_intent(self):
        """It is in `_RATING_FLOW_INTENTS`, and its handler reaches only `_followup_scope_repair`
        — `selection_handlers` says so itself. Exempting it on the strength of the set it belongs
        to would leave all four of A2's stale-frame turns uncovered. MEMBERSHIP IN A SET IS NOT
        EVIDENCE THAT A CALLER RUNS, which is the tell behind four Phase F placement errors."""
        assert "suggest_improvements" not in _CAMERA_STATE_HANDLED_BY_HANDLER


class TestTheSharedHelperIsTheSameExpressionAndNotACopy:
    def test_no_image_gets_the_no_image_line(self):
        line = camera_state_repair(_State(look_state="no_image"), "how does this look")
        assert "didn't get a photo" in line and "[LOOK]" in line

    def test_analysis_failure_does_not_blame_his_photo(self):
        """The two READ_FAILED states must not share a string: telling him to re-shoot a photo
        that was fine says something false about his own phone."""
        low = camera_state_repair(_State(look_state="low_quality_image"), "how does this look")
        bad = camera_state_repair(_State(look_state="invalid_model_output"), "how does this look")
        assert low != bad

    def test_a_good_read_gets_no_repair_at_all(self):
        """SUCCESS is the state with no capability narration. A repair here would be the defect."""
        assert camera_state_repair(_State(look_state="successful_observation"), "how does this look") == ""

    def test_the_stale_frame_case_that_regressed(self):
        """`142fe12b` T3. Phase E shipped this line; the turn never reached it."""
        frame = b"the-photo-from-turn-one"
        state = _State(
            look_state="successful_observation",
            frame=frame,
            claimed=hashlib.md5(frame).hexdigest(),
        )
        assert "still on the last shot" in camera_state_repair(state, "here, better light")

    def test_an_ordinary_follow_up_is_not_a_recapture_claim(self):
        frame = b"the-photo-from-turn-one"
        state = _State("successful_observation", frame, hashlib.md5(frame).hexdigest())
        assert camera_state_repair(state, "what about the shoes") == ""

    def test_a_genuinely_new_frame_is_not_stale(self):
        state = _State("successful_observation", b"a-new-photo", hashlib.md5(b"an-old-photo").hexdigest())
        assert camera_state_repair(state, "here, better light") == ""

    def test_it_never_raises(self):
        assert camera_state_repair(None, "here, better light") == ""
        assert camera_state_repair(_State(), "") == ""


class TestTheCheckRunsWhereRoutingBEGINS:
    """R4 — the caller, and the placement was WRONG for one wave.

    The check lived in `_execute_handler`. `ONE_OF_TWO` then fired in ZERO of 33 box runs, because
    `unclear` and `clarification_response` both return BEFORE dispatch is reached — and turn 1 of a
    comparison pack classifies as `unclear`, which is the turn the state exists for. The scope
    telemetry printed three lines in a five-turn run and the two missing ones were both `unclear`.

    So the defect was never "the handlers do not call the repair". It is that THE PHOTO IS
    INVISIBLE TO ROUTING, and the check belongs where routing begins rather than one layer inside
    it. These tests pin that, because the same mistake is one refactor away from coming back.
    """

    def test_the_check_is_not_inside_execute_handler(self):
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController._execute_handler)
        assert "camera_state_repair" not in src, "the check is back inside dispatch, where `unclear` never reaches it"

    def test_it_runs_before_the_unclear_branch(self):
        """`unclear` returns without dispatching, so a check after it is a check that never runs on
        the turns that classify as unclear — which is four of the eight A1 instances."""
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController.process_user_request)
        assert "_camera_state_line" in src, "the camera-state check is no longer called at all"
        assert src.index("_camera_state_line") < src.index('intents[0]["intent"] == "unclear"'), (
            "the camera-state check runs after the unclear early-return, so an unclear turn with a "
            "stale or failed read gets no repair — that is the defect the wave measured"
        )

    def test_it_defers_to_a_read_still_in_flight(self):
        """The bridge's state is MORE specific: the read has not come back YET, which is not the
        same as a read that failed. Running ahead of it puts a repair in front of a turn that is
        about to have an answer."""
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController._camera_state_line)
        assert "_evidence_is_pending" in src

    def test_a_comparison_over_a_seen_frame_is_in_scope_whatever_the_intent(self):
        """THE ROUTE ADDED AFTER THE WAVE. The classifier called turn 1 `unclear`, so none of the
        first three scope routes admitted it. A comparison question over a session that has seen a
        frame is about the look whatever the turn was labelled."""
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController._camera_state_line)
        assert "camera_frames_seen" in src

    def test_the_rating_path_still_owns_its_own_richer_check(self):
        """Exempt because its handler has more context — a stashed rating, a fork verdict, the
        occasion gate. Pre-empting it here would replace a better answer with a worse one."""
        import inspect

        from controller.handlers.rating_handlers import RatingHandlersMixin

        src = inspect.getsource(RatingHandlersMixin._narrate_rating_coaching)
        assert "camera_state_repair" in src, (
            "the rating path no longer runs the camera-state check, and the dispatch seam exempts "
            "it — so these intents now have NO check at all"
        )

    def test_there_is_one_implementation_and_not_two_copies(self):
        """Both callers must run the SAME precedence order. A second copy of an ordering is a
        second copy that drifts, and the seam between two correct mechanisms is family 3."""
        import inspect

        from controller.handlers.rating_handlers import RatingHandlersMixin

        src = inspect.getsource(RatingHandlersMixin._narrate_rating_coaching)
        assert "_phantom_recapture_repair(self.state" not in src, (
            "the rating path has re-inlined the checks instead of calling the shared helper"
        )


class TestOneOfTwo:
    """A1 step 1 — the only genuinely new state in this round.

    R6: `73729169` T1 and `aaa049e8` T1 both answered a two-look comparison with a claim that NO
    photo had arrived, over a pinned frame carrying named garments at high confidence. There was no
    state for "I have one of the two", so the model reached for the nearest thing it had, which was
    a total denial of evidence. `efcf831f` T1 produced the right answer on the same pack and the
    same frame, unprompted — determinism, not copy.
    """

    def _state(self, frames: int):
        s = _State(look_state="successful_observation", frame=b"one-photo")
        s.camera_frames_seen = frames
        return s

    COMPARISONS = [
        ("73729169", "which has the better fit, and which has the better colour"),
        ("c6048c28", "which of the two had the better fit, and which had the better colour"),
        ("73729169", "and would either work for a wedding, or are both too casual"),
    ]

    @pytest.mark.parametrize(("run_id", "said"), COMPARISONS)
    def test_one_look_and_a_comparison_gets_the_new_line(self, run_id, said):
        from controller.look_state import LookState, _REPAIRS

        line = camera_state_repair(self._state(1), said)
        # PINNED ON THE TEMPLATE, NOT ON ITS WORDING. This assertion read `"one look" in line`
        # and went red the moment Marcus's final copy landed at board #116 -- a test pinned to
        # placeholder text, which is register 12 pointing the other way. What the item promises
        # is that a comparison with one frame reaches THIS repair and carries the marker; the
        # phrasing is his lane and may change again without this file caring.
        assert line == _REPAIRS[LookState.ONE_OF_TWO][0], f"{run_id}: {said!r} got {line!r}"
        assert "[LOOK]" in line

    @pytest.mark.parametrize(("run_id", "said"), COMPARISONS)
    def test_two_looks_answers_the_question_instead(self, run_id, said):
        """The comparison packs' last turn. Firing here would refuse a question she can answer,
        which is the worse of the two errors and the whole reason the frame count is required."""
        assert camera_state_repair(self._state(2), said) == ""

    def test_no_frame_at_all_is_the_no_image_case_not_this_one(self):
        """Saying "I've got one look" when she has none would be this defect inverted."""
        from controller.look_state import LookState, _REPAIRS

        s = self._state(0)
        s.look_state = "no_image"
        assert camera_state_repair(s, self.COMPARISONS[0][1]) != _REPAIRS[LookState.ONE_OF_TWO][0]

    def test_an_unknown_frame_count_does_not_repair(self):
        """A missing counter is not evidence that she has one look."""
        s = _State(look_state="successful_observation", frame=b"one-photo")
        assert camera_state_repair(s, self.COMPARISONS[0][1]) == ""

    def test_a_single_look_question_is_untouched(self):
        for said in (
            "how does this look",
            "ok this one instead — does the jacket work, and should i keep the shirt tucked",
            "last thing: is the watch right for this, and what would you change first",
            "would a different top work better",
        ):
            assert camera_state_repair(self._state(1), said) == "", said

    def test_the_line_affirms_the_look_she_has(self):
        """WHAT IT MUST NOT DO is what the four failing turns did — say no photo arrived. One did.
        The line has to acknowledge the look in hand or it is the defect it replaces."""
        line = camera_state_repair(self._state(1), self.COMPARISONS[0][1]).lower()
        # Marcus's line does it by PRESUPPOSITION -- "show me the other one too" only makes sense
        # if she has one already -- rather than by saying "I've got one look" outright. That is a
        # better sentence and it is the same guarantee, so the assertion is on the guarantee:
        # she asks for the second frame and never denies the first.
        assert "other" in line
        for lie in ("no image", "didn't get a photo", "not coming through", "you didn't send"):
            assert lie not in line

    def test_the_state_blocks_a_comparative_claim_but_not_the_turn(self):
        from controller.look_state import LookState, may_claim_outfit, may_write_closet

        assert may_claim_outfit(LookState.ONE_OF_TWO.value) is False
        assert may_write_closet(LookState.ONE_OF_TWO.value) is True, (
            "the one frame she does have is real clothes; blocking the write would punish the "
            "closet for a question the user asked"
        )


class TestSpokenOncePerEvidenceState:
    """A deterministic repair with no repeat guard becomes a loop, and a live fire measured it.

    With the routing fixed, `photo_two_question_compare` said "I've got one look, not two" on turn 1
    — correct, and the whole point of the state — AND SAID IT AGAIN ON TURN 2, over "would either
    work for a wedding, or are both too casual". She can answer that from one look plus his closet,
    and in the box wave she did: "Both are too casual on their own. For a wedding you need a blazer
    at minimum."

    So the second telling cost a turn she could have answered. Refusing a question she can answer is
    the worse of the two errors — the direction `scope_covers` already chose for the same reason —
    and re-reporting an unchanged evidence state is noise on top of it.
    """

    def test_the_state_fields_exist(self):
        from controller.session_state import SessionState

        s = SessionState(user_id="t")
        assert hasattr(s, "last_camera_state_line")
        assert hasattr(s, "last_camera_state_seq")

    def test_the_guard_keys_on_the_line_and_the_frame_count(self):
        """Not on the line alone: after a NEW frame arrives the same line can be true again, and
        suppressing it then would leave her silent on a state that genuinely recurred."""
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController._camera_state_line)
        assert "last_camera_state_line" in src and "last_camera_state_seq" in src
        assert "camera_frames_seen" in src

    def test_it_suppresses_rather_than_substituting(self):
        """Returning "" hands the turn back to the normal handler, so she ANSWERS. Substituting a
        different line would be a second repair, which is the loop wearing a new coat."""
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController._camera_state_line)
        block = src[src.index("already said at this frame count") - 400 :]
        assert 'return ""' in block


# ----------------------------------------------------------------------------------------------
# D4 — the probe counter has a writer, and it is at the seam every turn crosses.
#
# The gate arm that regenerates a second probe reads `probes` off the turn observation, and the
# turn observation reads `state.consecutive_doubt_probes`. If nothing ever writes that field the
# arm is dead and its six unit tests pass anyway -- which is register 20 verbatim, and the reason
# this file exists. Asserted against the source of `process_user_request` rather than by driving a
# full turn (that path needs a DB, an LLM and a classifier), which is weaker than a behaviour test
# and is said so plainly here rather than dressed up.
# ----------------------------------------------------------------------------------------------
class TestTheProbeCounterIsWritten:
    def test_the_ship_seam_updates_the_count(self):
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController.process_user_request)
        assert "is_a_bare_probe" in src, "the probe rule has no caller — the D4 arm is dead"
        assert "else 0" in src, "the count never resets — 'consecutive' is a lie"
        # COUNTED OVER DOUBT TURNS. Keyed on any turn, the counter reset every time he changed
        # the subject, and `doubt_dense_fit` never tripped the arm despite two bare probes on two
        # doubt turns — the same blind spot the repeat-ask cut has.
        assert "expresses_doubt" in src, "the counter is keyed on all turns, not on doubt turns"

    def test_the_observation_carries_it_to_the_gate(self):
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController.process_user_request)
        assert "probes=" in src, "the count never reaches the gate that reads it"

    def test_a_new_frame_resets_it(self):
        """A new photo is a new question: carrying the count across a fresh frame would force a
        verdict on a look she has legitimately only just asked her first question about."""
        from controller.session_state import SessionState

        s = SessionState(user_id="t")
        s.consecutive_doubt_probes = 2
        s.update_frame(b"jpegbytes")
        assert s.consecutive_doubt_probes == 0


class TestTheOwnershipArmIsReachable:
    """B1's spoken half reads `owns` off the turn observation, and the observation reads the
    controller. If nothing writes it the arm is dead and its five unit tests pass anyway —
    register 20, which is what this whole file exists for."""

    def test_the_controller_writes_the_closet_to_the_observation(self):
        import inspect

        from controller.mira_controller import MiraController

        src = inspect.getsource(MiraController.process_user_request)
        assert "owns=" in src, "the closet never reaches the gate that checks the claim against it"

    def test_the_helper_reads_the_item_state(self):
        import inspect

        from controller import mira_controller as mc

        src = inspect.getsource(mc._owns_for_gate)
        assert "state_summary" in src and '"owns"' in src

    def test_it_fails_closed_to_an_empty_closet(self):
        """`[]` means "no state, no claim" in the arm, so a helper that raises must return [] and
        not propagate — a gate must never cost the turn."""
        from controller import mira_controller as mc

        assert mc._owns_for_gate(object()) == []

    def test_the_closet_is_re_stamped_where_it_is_actually_known(self):
        """THE ARM WAS INERT ON THE TURNS THAT MATTER AND EVERY UNIT TEST PASSED — register 20 for
        the fourth time this round, caught by the pre-PR review rather than by a fire.

        `set_turn_observation` runs at the top of `process_user_request`. The closet comes from
        `_tier1_memory`, and the only place that is GUARANTEED loaded is `_build_coaching_context`
        — the prefetch at FSM init is a background task that may not have finished. So the
        observation carried an empty closet, `_claims_unowned_impl` took its own "no state, no
        claim" branch, and reported nothing. Every unit test passed because each hands `owns` in
        directly.

        Asserted on both call sites: the early stamp AND the re-stamp where the value is real.
        """
        import inspect

        from controller.mira_controller import MiraController

        turn = inspect.getsource(MiraController.process_user_request)
        ctx = inspect.getsource(MiraController._build_coaching_context)
        assert "owns=" in turn, "the early stamp is gone"
        assert "set_turn_owns" in ctx, (
            "the closet is never re-stamped after tier1 loads — the ownership arm reads [] on the "
            "first turns of a session, which is where the defect lives"
        )

    def test_the_setter_preserves_the_rest_of_the_observation(self):
        """A whole-dict overwrite here would drop the verdict and take the sensory arms dark —
        trading one inert gate for four."""
        import services.llm.persona_client as pc

        pc.set_turn_observation({"perception": {"garments": [{"description": "tee"}]}}, "said", probes=2)
        pc.set_turn_owns(["burgundy pants"])
        obs = pc._turn_observation()
        assert obs["owns"] == ["burgundy pants"]
        assert obs["said"] == "said" and obs["probes"] == 2 and obs["verdict"] is not None
        pc.clear_turn_observation()


class TestA5HeAnsweredTheQuestionTheRepairAsked:
    """CD board #119, live 3 of 3 on `photo_flat_garment` in the 56-run wave:

        USER  ok, it's the navy pair with the white sneakers
        EURA  I can see this, but not the sneakers — show me the whole fit?

    He just told her. And the line is not generated — it is `_REPAIRS`' scoped repair, so this is
    a template firing on a turn that had already answered it. Board #49: `user_supplied` outranks.

    `supplied_the_outfit` required TWO garments, and the extractor gets one from that turn
    ("navy pair" is not a garment noun). The threshold's stated reason — one garment is a focal
    question like "what about the shoes" — is right about its own case and wrong about this one:
    the difference is answering versus asking, and the CONSTRUCTION carries that, not the count.
    """

    def test_a_single_garment_supplied_as_an_answer_suppresses_the_repair(self):
        from controller.coaching_keywords import supplied_the_outfit

        assert supplied_the_outfit("ok, it's the navy pair with the white sneakers")
        assert supplied_the_outfit("i'm in black jeans")
        assert supplied_the_outfit("i've got the grey tee on")

    def test_a_focal_question_still_gets_the_scoped_repair(self):
        """The threshold's own case, which must not regress: answering "what about the shoes"
        from a failed read is exactly what the scoped repair exists for."""
        from controller.coaching_keywords import supplied_the_outfit

        assert not supplied_the_outfit("what about the shoes")
        assert not supplied_the_outfit("the shoes")
        assert not supplied_the_outfit("what's the deal with the sneakers?")
        assert not supplied_the_outfit("does this go with the jeans i wore yesterday")

    def test_two_garments_still_count_without_a_construction(self):
        from controller.coaching_keywords import supplied_the_outfit

        assert supplied_the_outfit("black jeans and a grey tee")

    def test_it_returns_the_real_closet_from_a_real_item_state(self):
        """THE INERT-ARM BUG LIVED EXACTLY HERE and the other tests in this class are source-pinned,
        which is what let it survive: they assert the CALL exists, not that it returns anything.

        Builds a real seeded item state and asserts the helper hands back the garments, so a
        change to `state_summary`'s shape — the thing the arm compares against — fails here
        rather than silently taking the arm's "no state, no claim" branch in production.
        """
        import types

        from controller import item_state as it
        from controller import mira_controller as mc

        states = {}
        it.seed_from_wardrobe(states, ["burgundy pants", "grey hoodie", "denim jacket"])
        fake = types.SimpleNamespace(_item_states=lambda: states)
        owns = mc._owns_for_gate(fake)
        assert "burgundy pants" in owns and "denim jacket" in owns

    def test_the_closet_it_returns_is_what_the_ownership_check_consumes(self):
        """One rule, two readers — and the reader is in another module. `is_verified_owned` is what
        the arm calls; if these two disagree about shape the arm flags everything or nothing."""
        import types

        from controller import item_state as it
        from controller import mira_controller as mc
        from services.mart.reference_card import is_verified_owned

        states = {}
        it.seed_from_wardrobe(states, ["burgundy pants", "denim jacket"])
        owns = mc._owns_for_gate(types.SimpleNamespace(_item_states=lambda: states))
        assert is_verified_owned("burgundy pants", owns) is True
        assert is_verified_owned("carpenter pants", owns) is False
