"""The TEXT door's photo attach goes through the same seam as voice, minus Camera Mode (board #483).

The bug this closes: text called a bare `set_frame`, so a verdict computed for a PREVIOUS photo
stayed in session state. The fork narrator's staleness guard keys on the OCCASION, not the frame,
so with EURA_COACHING_FORK_ENABLED on, a newly attached text photo could be answered with the
previous photo's read — and the text path never re-warms, so it would not self-correct.

Pure, no network/DB.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import api.routes.conversation as conversation_route
from controller.camera_transport import receive_invocation_frame


def _controller(*, set_frame_raises=False):
    # NOTE the `**_` on set_frame below (and in the other four files that double this seam): the
    # production signature has grown twice now — frame_hash on set_verdict (#484), provenance on
    # set_frame (#497) — and each time every partial double broke at once, in tests about something
    # else entirely. These doubles care about WHICH frame lands, not how it was described, so they
    # absorb additions rather than re-breaking on each one.
    calls: dict = {"camera": [], "frame": [], "events": [], "verdict": [], "prewarm": 0}

    def set_camera(on):
        calls["camera"].append(on)

    def set_frame(b, **_):
        calls["frame"].append(b)
        if set_frame_raises:
            raise RuntimeError("boom")

    def prewarm():
        calls["prewarm"] += 1

    state = SimpleNamespace(
        record_camera_event=lambda e: calls["events"].append(e),
        set_verdict=lambda v: calls["verdict"].append(v),
    )
    return SimpleNamespace(
        set_camera=set_camera,
        set_frame=set_frame,
        state=state,
        prewarm_reasoner_from_frame=prewarm,
    ), calls


def test_text_attach_supersedes_the_stale_verdict():
    """THE FIX: clear the previous photo's verdict when a new photo lands on the text door.

    This test used to be called ..._and_prewarms and asserted `prewarm == 1`, with a docstring saying
    "photo B's read is on its way for the next message". Board #496 caught both as false for the
    shipped route: the text door passes prewarm=False, because the text RATING TURN runs the fork
    synchronously and a background run would duplicate a ~42s pipeline. The assertion passed only by
    exercising a default the text door never uses. The prewarm default is covered by the voice test
    below; the text door's real wiring is pinned by test_text_route_uses_the_seam_not_a_bare_set_frame.
    """
    controller, calls = _controller()
    assert receive_invocation_frame(controller, b"photo-B", camera_mode=False, prewarm=False) is True
    assert calls["verdict"] == [None]  # photo A's read can no longer be voiced for photo B
    assert calls["prewarm"] == 0  # the turn computes its own verdict — no background duplicate
    assert calls["frame"] == [b"photo-B"]


def test_text_attach_does_not_enter_camera_mode_or_touch_the_camera_trail():
    """Camera Mode would route the rating path to the parallel/partial arm, whose reply is a
    DEFERRAL — fine in voice where she speaks again a beat later, a non-answer in request/response
    text. The 'shown' event records that she asked and a camera answered; on text neither happened."""
    controller, calls = _controller()
    receive_invocation_frame(controller, b"photo", camera_mode=False)
    assert calls["camera"] == []
    assert calls["events"] == []


def test_voice_path_is_unchanged():
    """camera_mode defaults True: the voice door keeps Camera Mode, the camera trail, the supersede
    and the prewarm, in that order."""
    controller, calls = _controller()
    assert receive_invocation_frame(controller, b"photo") is True
    assert calls["camera"] == [True]
    assert calls["events"] == ["shown"]
    assert calls["verdict"] == [None]
    assert calls["prewarm"] == 1


def test_failed_set_frame_on_text_does_not_back_out_of_a_mode_it_never_entered():
    """The Camera-Mode-with-no-photo combination is the one the rating path cannot survive; the
    back-out exists for that. On text there is nothing to back out of, and the frame still fails
    closed (False, no prewarm for a photo that never landed)."""
    controller, calls = _controller(set_frame_raises=True)
    assert receive_invocation_frame(controller, b"photo", camera_mode=False) is False
    assert calls["camera"] == []  # no enter, and no spurious set_camera(False)
    assert calls["prewarm"] == 0


def test_empty_frame_is_a_no_op():
    controller, calls = _controller()
    assert receive_invocation_frame(controller, b"", camera_mode=False) is False
    assert calls["verdict"] == [] and calls["prewarm"] == 0


def test_text_route_uses_the_seam_not_a_bare_set_frame():
    """Regression on the drift this seam exists to prevent (the eura_mcp / closet_ingest split that
    silently lost speculative scoring). If someone reinstates a bare set_frame here, the stale-verdict
    hole reopens and nothing else would fail."""
    src = inspect.getsource(conversation_route)
    # Asserted argument-by-argument rather than as one call string: the call is multi-line now that
    # it carries three flags, and an exact-string match would break on formatting while saying
    # nothing about behaviour.
    assert "receive_invocation_frame(" in src
    assert "camera_mode=False" in src  # no Camera Mode: text must not take the partial/deferral arm
    assert "prewarm=False" in src  # the turn computes its own verdict; no duplicate background run
    assert 'provenance="attachment"' in src  # recorded for observability (#497 R1)
    assert "controller.set_frame(image_bytes)" not in src


# ------------------------------------------------------------------------------------------------
# Frame identity (board #484 Q1) — closing the CLASS, not just the text-door instance
# ------------------------------------------------------------------------------------------------
from controller.handlers.rating_handlers import _verdict_matches_frame  # noqa: E402
from controller.session_state import SessionState  # noqa: E402


def test_verdict_for_another_photo_is_refused():
    """The occasion guard cannot see photo identity — same occasion, different outfit reads as fresh
    to it. This is the check that catches it."""
    assert _verdict_matches_frame("hash-A", "hash-B") is False
    assert _verdict_matches_frame("hash-A", "hash-A") is True


def test_unknown_fingerprint_fails_OPEN_deliberately():
    """The eura_mcp harness seam, inject_verdict and the Visual-QA MMS reroute write verdicts with no
    frame. Treating 'no fingerprint' as 'wrong photo' would silently switch those paths to prod and
    the harness would keep looking green while measuring the wrong arm. Every real prewarm stamps a
    hash, so the reachable class is closed; an unstamped verdict is a KNOWN gap, not a hidden one."""
    assert _verdict_matches_frame(None, "hash-A") is True
    assert _verdict_matches_frame("hash-A", None) is True
    assert _verdict_matches_frame(None, None) is True
    assert _verdict_matches_frame("", "hash-A") is True


def test_state_stores_and_clears_the_fingerprint_with_the_verdict():
    state = SessionState(user_id="u", session_id="s")
    state.set_verdict({"derived": {"disposition": "yes"}}, frame_hash="hash-A")
    assert state.get_verdict_frame_hash() == "hash-A"
    # Clearing the verdict clears its photo — a cleared verdict has no frame.
    state.set_verdict(None)
    assert state.get_verdict_frame_hash() is None
    # ...and a session timeout takes both.
    state.set_verdict({"derived": {"disposition": "yes"}}, frame_hash="hash-B")
    state.clear_temporary_state()
    assert state.get_verdict() is None and state.get_verdict_frame_hash() is None


def test_narrator_gate_consults_frame_identity():
    """Regression on the wiring: the check has to be AT the gate, not merely defined."""
    import controller.handlers.rating_handlers as rh

    src = inspect.getsource(rh.RatingHandlersMixin._narrate_rating_coaching)
    assert "_verdict_matches_frame(" in src
    assert "verdict_frame_hash" in src
