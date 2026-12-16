"""End-to-end behaviour for the two live-path changes of the camera round.

WHY THIS FILE EXISTS ALONGSIDE test_look_state AND test_speech_act_lead. Those two test the
PREDICATES — `classify_look`, `compute_lead`, `_look_repair` — in isolation, and they pass
whether or not anything calls them. What neither covers is the wiring: that the narrator
actually returns the repair instead of a verdict, and that the act actually reaches the
prompt. Both are early returns and argument passes, which is exactly the class of change
that unit-tests green and ships dead.

The third thing here is the one that would be embarrassing in production: the repair lines
carry a literal `[LOOK]`, and `eura_controller._take_camera_marker` says in its own
docstring that "a missed strip has her literally saying 'bracket LOOK' out loud". A repair
that reaches the user with the marker intact is a worse bug than the one W1 fixes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import (  # noqa: E402
    asked_to_look_without_marker,
    cut_camera_invite,
    strip_camera_invocation,
)
from controller.handlers.rating_handlers import camera_state_repair  # noqa: F401
from controller.handlers.rating_handlers import (  # noqa: E402
    _build_fork_rating_user_msg,
    _look_repair,
    _scope_repair,
)
from controller.look_state import LookState, repair_line  # noqa: E402
from controller.session_state import SessionState  # noqa: E402

_BREAK = [{"id": "b1", "mechanic": "proportion", "what": "the chinos are wide", "severity": "minor"}]
_FIX = [{"rank": 1, "fix": "switch to a straight leg"}]


def _verdict(disposition="yes"):
    return {
        "derived": {"disposition": disposition},
        "subject": {"occasion": None},
        "verdict_block": {
            "verdict": {"judgment": "clean lines"},
            "whats_carrying_it": "the polo",
            "breaks": _BREAK,
        },
        "fit_block": {"fixes": _FIX},
    }


def _session(look_state=None, garments=None):
    s = SessionState(session_id="s", user_id="u")
    s.update_frame(b"photo")
    if garments is not None:
        s.set_verdict(
            {"perception": {"garments": garments, "framing": {}}},
            frame_hash="h",
        )
    s.look_state = look_state
    return s


class TestTheRepairSurvivesTheCameraMarkerPipeline:
    """`_take_camera_marker`'s docstring: "a missed strip has her literally saying 'bracket
    LOOK' out loud — and the flag it sets is what the transport turns into an
    open-the-camera signal, so a missed strip ALSO means she asks to see and no camera
    opens." Both halves are asserted here for every repair line."""

    @pytest.mark.parametrize("state", list(LookState))
    def test_the_marker_is_recognised_and_stripped(self, state):
        line = repair_line(state, region="shoes")
        if not line:
            return
        cleaned, invoked = strip_camera_invocation(line)
        assert invoked is True, f"{state.value}: the marker was not recognised"
        assert "[LOOK]" not in cleaned
        assert "LOOK" not in cleaned

    @pytest.mark.parametrize("state", list(LookState))
    def test_she_is_never_silenced_when_the_invite_budget_is_spent(self, state):
        """The budget path CUTS the asking sentence. `cut_camera_invite` returns the text
        unchanged when the invite IS the whole turn — silence being worse than a
        suppressed-but-spoken invite — and every repair line is a whole turn. Asserted
        rather than assumed, because a repair that becomes an empty string is silence on a
        failed look, which is the failure W1 exists to prevent."""
        line = repair_line(state, region="shoes")
        if not line:
            return
        cleaned, _ = strip_camera_invocation(line)
        assert cut_camera_invite(cleaned).strip(), f"{state.value}: the repair was cut to nothing"

    def test_a_repair_that_survives_a_spent_budget_is_a_known_void_ask(self):
        """KNOWN AND ACCEPTED, pinned so it is a decision rather than a surprise. When the
        invite budget is spent/declined/locked/closed the marker is stripped and no camera
        opens, so two of the repair lines become an ask into a void — the thing
        `asked_to_look_without_marker` logs as a CAMERA_MISS.

        It is strictly better than the defect it replaces (a fabricated verdict) and she is
        never silenced, but whether a REPAIR should spend the A10 one-invite budget is a
        product ruling, not CC's call. This test pins today's behaviour so the ruling has a
        fixture to flip."""
        cleaned, _ = strip_camera_invocation(repair_line(LookState.LOW_QUALITY_IMAGE))
        assert asked_to_look_without_marker(cut_camera_invite(cleaned), False) is True


class TestTheNarratorGateActuallyGates:
    """W1's whole point: a look with no valid observation returns a repair rather than
    falling through to the prod scorer, which never raises and maps an error to a confident
    negative."""

    @pytest.mark.parametrize(
        "state",
        [
            LookState.INVALID_MODEL_OUTPUT,
            LookState.LOW_QUALITY_IMAGE,
            LookState.STAGE_DISAGREEMENT,
        ],
    )
    def test_every_failed_state_produces_a_repair(self, state):
        assert _look_repair(_session(state.value))

    @pytest.mark.parametrize(
        "state", [LookState.SUCCESSFUL_OBSERVATION, LookState.PARTIAL_OCCLUDED_VIEW, LookState.INSUFFICIENT_SCOPE]
    )
    def test_a_valid_look_is_never_gated(self, state):
        """The negative control. A gate that fired on a good read would replace every
        working coaching turn with "show me again"."""
        assert _look_repair(_session(state.value)) == ""

    def test_a_look_in_flight_is_not_gated(self):
        """`look_state` is None between the frame landing and the reasoner finishing. Gating
        there would interrupt every photo turn that arrives before the prewarm completes —
        which, on the ordering question A2 exists to answer, may be most of them."""
        assert _look_repair(_session(None)) == ""

    def test_the_gate_is_reached_before_the_verdict_is_voiced(self):
        """Structural, because the alternative is a 300-line async call with a live LLM. The
        repair return must sit ABOVE the `_fork_msg` assembly in the narrator, or a failed
        look still gets a verdict built for it."""
        import inspect

        from controller.handlers.rating_handlers import RatingHandlersMixin

        src = inspect.getsource(RatingHandlersMixin._narrate_rating_coaching)
        # F7 (2026-08-28) — the gate is now a THREE-WAY chain: the look repair, then the
        # phantom-recapture check, then the scope repair. The assertion moved from the exact
        # assignment text to the chain's opening, because pinning one arm's spelling made this
        # test fail when a second arm was added beside it — and the property it exists for,
        # that the gate runs BEFORE the verdict message is built, was never in question.
        #
        # PHASE G, WAVE 1 — AND THE SAME FRAGILITY BIT AGAIN, ONE LAYER UP. The comment above
        # moved this assertion off one arm's spelling and onto the chain's opening text, and the
        # chain has now been EXTRACTED to `camera_state_repair` so the dispatch seam can call the
        # same precedence order instead of copying it. `_repair = (` no longer exists here.
        #
        # So the assertion moves once more, onto the property and off the syntax entirely: the
        # gate runs before the verdict message is built, and the arms are asserted where they now
        # live rather than where they used to be inlined.
        gate = src.index("_repair = camera_state_repair(")
        build = src.index("_fork_msg = _build_fork_rating_user_msg(")
        assert gate < build, "the W1 gate runs after the verdict message is built"

        chain = inspect.getsource(camera_state_repair)
        assert "_look_repair(" in chain
        assert "_phantom_recapture_repair(" in chain
        assert "_scope_repair(" in chain


class TestScopeIsPerQuestionNotPerFrame:
    def test_an_unseen_region_repairs(self):
        s = _session(LookState.SUCCESSFUL_OBSERVATION.value, garments=[{"role": "top", "description": "jersey"}])
        assert "shoes" in _scope_repair(s, "does this work with the shoes")

    def test_a_seen_region_does_not(self):
        s = _session(LookState.SUCCESSFUL_OBSERVATION.value, garments=[{"role": "feet", "description": "brown boots"}])
        assert _scope_repair(s, "and the boots?") == ""

    def test_an_empty_read_never_narrows_scope(self):
        """`scope_covers` returns True when there is nothing to check. A frame whose garment
        list is empty must not make every question out of scope — that state is already
        owned by LOW_QUALITY_IMAGE and would double-repair."""
        s = _session(LookState.SUCCESSFUL_OBSERVATION.value, garments=[])
        assert _scope_repair(s, "does this work with the shoes") == ""


class TestTheActReachesThePrompt:
    """W2's wiring. `compute_lead` is tested directly elsewhere; what is untested is that
    the builder passes the user's words to it at all — which was the entire defect."""

    def _msg(self, user_input):
        return _build_fork_rating_user_msg(_verdict(), user_input, "casual", False, False)

    def test_a_focal_query_names_the_garment_in_the_prompt(self):
        msg = self._msg("and the shoes?")
        assert "the shoes" in msg
        assert "he asked about that one thing" in msg

    def test_a_change_request_demands_a_change(self):
        assert "Name ONE" in self._msg("what would you change")

    def test_an_occasion_scoped_turn_carries_the_occasion(self):
        assert "brunch" in self._msg("would you change anything for brunch specifically")

    def test_a_plain_question_still_leads_from_the_artifact(self):
        """The backward-compatibility claim: a turn with no act behaves exactly as before,
        leading with the worst break."""
        assert "the chinos are wide" in self._msg("how does this look")

    def test_the_one_judgment_rule_shipped_and_the_old_one_did_not(self):
        msg = self._msg("how does this look")
        assert "ONE JUDGMENT, not one detail" in msg
        assert "Say ONE thing about the outfit" not in msg
