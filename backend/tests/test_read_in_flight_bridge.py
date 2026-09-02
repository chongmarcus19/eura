"""A2's residual — a frame is in hand, the read has not landed, and she answers anyway.

Ruled by Marcus at board #94: routing, not waiting. Ten seconds of dead air bought to clean up a
measurement would be a product regression, and she already has the right move -- a template
bridge with no LLM call. It was simply unreachable without `camera_active`.

THE CAUSAL CHAIN, verified before this was written rather than reasoned from branch names:

    no camera_mode -> camera_active False -> the parallel block never runs -> no bridge
    -> sequential path -> modality defaults to voice -> `_text_fork` False -> no wait
    -> she answers with nothing, and the read lands ~10s later

Three independent runs of `photo_flat_garment`: verdict_active False at prompt build,
reasoner_ms ~10s, spoke ~7-10s.
"""

from __future__ import annotations

import pytest

from controller.handlers.rating_handlers import RatingHandlersMixin


class _State:
    def __init__(self, frame=b"x", verdict_hash=None):
        self.current_frame = frame
        self._vh = verdict_hash

    def get_verdict_frame_hash(self):
        return self._vh


class _H(RatingHandlersMixin):
    def __init__(self, frame=b"x", verdict_hash=None, frame_hash="abc"):
        self.state = _State(frame, verdict_hash)
        self._fh = frame_hash

    def _frame_hash(self, frame_data=None):
        return self._fh


class TestTheInFlightPredicate:
    def test_a_frame_with_no_read_is_in_flight(self):
        """`photo_flat_garment` T1: the frame is in hand and the reasoner has not answered."""
        assert _H(verdict_hash=None)._read_is_in_flight() is True

    def test_a_read_stamped_for_this_frame_is_not_in_flight(self):
        """The read landed. Nothing pending, so she must answer rather than bridge."""
        assert _H(verdict_hash="abc", frame_hash="abc")._read_is_in_flight() is False

    def test_a_read_for_a_DIFFERENT_frame_is_still_in_flight(self):
        """A verdict from an earlier photo does not answer this one. Requiring the hashes to
        AGREE rather than merely to exist is what stops a stale read passing for a fresh one."""
        assert _H(verdict_hash="old", frame_hash="new")._read_is_in_flight() is True

    def test_a_text_turn_with_no_frame_is_never_in_flight(self):
        """Most turns. Nothing arrived, so nothing is pending, and J7 still applies."""
        assert _H(frame=None)._read_is_in_flight() is False

    def test_it_never_raises(self):
        class _Broken(RatingHandlersMixin):
            state = None

        assert _Broken()._read_is_in_flight() is False

    def test_it_delegates_to_the_one_implementation(self):
        """`_evidence_is_pending` was written in Phase E for this exact distinction. A second
        copy of it would drift, which is the argument that put `utterance_address` and
        `observation_use` in `controller` rather than in two places."""
        calls = []

        class _WithController(_H):
            def _evidence_is_pending(self):
                calls.append(1)
                return True

        assert _WithController()._read_is_in_flight() is True
        assert calls == [1]


class TestTheBridgeIsReachedWithoutCameraActive:
    """The whole point: the bridge existed and `camera_active` gated it. 22 of 108 packs use the
    prod frame door, so on the other 86 the mechanism was unreachable."""

    def test_the_bridge_templates_do_not_ask_what_the_photo_shows(self):
        """The bridge is the RIGHT answer here precisely because it asks nothing about the
        garment -- it buys a beat and the next turn delivers the read."""
        import inspect

        src = inspect.getsource(RatingHandlersMixin._camera_partial_read_warm)
        for ask in ("what are you", "tell me what", "holding up", "what's this"):
            assert ask not in src.lower()

    def test_the_route_sits_before_dispatch_not_inside_a_handler(self):
        """THE CORRECTION, AND IT IS THE THIRD TIME THIS ROUND. The route first went into
        `_rate_or_analyze_outfit`. It never ran: `photo_flat_garment` T1 -- "does this go with
        the jeans I wore yesterday" -- classifies as `check_compatibility` and never reaches
        that handler. A read-in-flight turn is defined by the FRAME, not by which intent the
        classifier picked, so the guard belongs where every turn passes."""
        import inspect

        from controller import mira_controller

        src = inspect.getsource(mira_controller)
        # PINNED ON THE PROPERTY, NOT THE SYNTAX -- AND THIS IS THE THIRD TEST THIS ROUND TO NEED
        # THAT CORRECTION. It used to index on the literal "_evidence_is_pending()\n                )"
        # and went red the moment a fourth condition joined the predicate. What it protects is that
        # the guard is assembled BEFORE dispatch out of the frame-state and the intent set; the
        # exact spelling of the conjunction is not the property.
        i = src.index("_pending_read = (")
        window = src[i : i + 900]
        assert "_READ_DEPENDENT_INTENTS" in window
        assert 'self.modality != "text"' in window
        assert "_evidence_is_pending()" in window
        assert src.index("_pending_read = (") < src.index("handlers.get(intent")

    def test_check_compatibility_is_read_dependent(self):
        """The intent that broke the first attempt. It is NOT in `_RATING_FLOW_INTENTS`, which
        is precisely why scoping the route to that set missed its own target turn."""
        from controller.mira_controller import (
            _RATING_FLOW_INTENTS,
            _READ_DEPENDENT_INTENTS,
        )

        assert "check_compatibility" in _READ_DEPENDENT_INTENTS
        assert "check_compatibility" not in _RATING_FLOW_INTENTS
        assert _RATING_FLOW_INTENTS <= _READ_DEPENDENT_INTENTS

    def test_a_shop_turn_is_not_bridged(self):
        """A holding line in front of a turn that was already answerable is a regression."""
        from controller.mira_controller import _READ_DEPENDENT_INTENTS

        for intent in ("shop_for_item", "fashion_question", "general_chat"):
            assert intent not in _READ_DEPENDENT_INTENTS


class TestExplicitPhotoHandoffIsSingleTurn:
    """Selecting a photo is the whole user turn, like attaching one in text mode."""

    @pytest.mark.parametrize(
        "utterance",
        (
            "Here — take a look at this.",
            "Here - take a look at this.",
            "Here take a look at this!",
        ),
    )
    def test_private_phone_prompt_is_recognized(self, utterance):
        from controller.mira_controller import _is_explicit_photo_handoff

        assert _is_explicit_photo_handoff(utterance) is True

    def test_generic_human_look_request_keeps_the_live_camera_contract(self):
        from controller.mira_controller import _is_explicit_photo_handoff

        assert _is_explicit_photo_handoff("Can you take a look at this jacket?") is False

    def test_explicit_handoff_joins_the_text_read_before_the_bridge(self):
        """The private photo turn must wait for the definitive read, not append another condition
        to the holding-line predicate and accidentally remain a two-beat interaction."""
        import inspect

        from controller import mira_controller

        src = inspect.getsource(mira_controller)
        wait_at = src.index("_photo_read_ready = await self._await_text_verdict(")
        bridge_at = src.index("_pending_read = (", wait_at)
        assert wait_at < bridge_at
        assert "if not _photo_read_ready:" in src[wait_at:bridge_at]


class TestTheBridgeDoesNotInventAnOccasion:
    def test_a_default_occasion_is_not_spoken_back_to_him(self):
        """`_resolve_occasion` falls back to "casual", which is NOT a user signal. Rendering it
        gives "Got it, casual." on a turn where he never said that -- the bridge telling him
        something about himself he did not say. The read-in-flight route reaches this on turns
        with no occasion at all."""
        import inspect

        src = inspect.getsource(RatingHandlersMixin._camera_partial_read_warm)
        assert 'if not occasion or occasion in ("casual", "nothing specific")' in src
        assert '"Let me take a closer look."' in src


class TestCheckCompatibilityDeliversTheRead:
    """THE REAL A2 MECHANISM ON THE FLAT-GARMENT PACK, and it is not the race I first reported.

    `photo_flat_garment` T1: the verdict was STAMPED and the hashes MATCHED. `verdict_active` was
    False for one reason only -- `check_compatibility` was not in `_READ_DELIVERY_INTENTS`. So
    she held a read naming a teal puffer, the prompt never carried it, and she asked the user
    what he was holding up.

    "Does this go with the jeans I wore yesterday" cannot be answered without the read. It was
    the one photo intent missing from the list.
    """

    def test_check_compatibility_is_a_read_delivery_intent(self):
        from prompts.eura_coaching_system import _READ_DELIVERY_INTENTS

        assert "check_compatibility" in _READ_DELIVERY_INTENTS

    def test_the_frame_hash_check_still_gates_it(self):
        """The list is not what prevents board #2's C1/C2 -- the hash equality is. A turn with no
        frame of its own must still fail, or one photo puts every later turn on the reasoned
        prompt again."""
        from prompts.eura_coaching_system import is_read_delivery

        ctx = {
            "_primary_intent": "check_compatibility",
            "verdict": {"perception": {"garments": [{"description": "puffer"}]}},
            "verdict_frame_hash": "abc",
            "current_frame_hash": None,
        }
        assert is_read_delivery(ctx) is False

    def test_a_matching_frame_on_this_intent_now_delivers(self):
        from prompts.eura_coaching_system import is_read_delivery

        ctx = {
            "_primary_intent": "check_compatibility",
            "verdict": {"perception": {"garments": [{"description": "puffer"}]}},
            "verdict_frame_hash": "abc",
            "current_frame_hash": "abc",
        }
        assert is_read_delivery(ctx) is True

    def test_a_text_intent_is_still_excluded(self):
        from prompts.eura_coaching_system import _READ_DELIVERY_INTENTS

        for intent in ("general_chat", "fashion_question", "shop_for_item"):
            assert intent not in _READ_DELIVERY_INTENTS
