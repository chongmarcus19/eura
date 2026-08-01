"""R1 + R3 (fable review board #496, CD rulings #497).

R1 — the 30-second frame-staleness timer is GONE on both doors. A captured frame is that outfit
until he shows a new one or the session ends.
R3 — the deep-read cache must match the occasion THIS TURN is asking about, not the first occasion
of the session.

Pure, no LLM/DB.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta
from types import SimpleNamespace

from controller.handlers.rating_handlers import RatingHandlersMixin
from controller.session_state import SessionState


# ---------------------------------------------------------------------------------------------
# R1 — frame lifetime
# ---------------------------------------------------------------------------------------------
def test_an_hour_old_frame_is_still_that_outfit():
    """THE FIX. On text, turn 1 now waits ~45s for the fork, so under the old 30s rule EVERY later
    rating turn was blind-coached — she asked him to send a photo of the outfit she had read one
    message earlier, with the frame and the verdict both sitting in state."""
    state = SessionState(user_id="u", session_id="s")
    state.set_frame(b"photo", provenance="attachment")
    state.frame_timestamp = datetime.now() - timedelta(hours=1)
    assert state.is_frame_stale() is False


def test_no_frame_is_the_only_stale():
    state = SessionState(user_id="u", session_id="s")
    assert state.is_frame_stale() is True
    state.set_frame(b"photo")
    assert state.is_frame_stale() is False


def test_a_new_photo_and_session_end_are_the_real_invalidations():
    """Both are explicit signals. A clock never was one."""
    state = SessionState(user_id="u", session_id="s")
    state.set_frame(b"photo-A", provenance="camera")
    state.set_frame(b"photo-B", provenance="attachment")
    assert state.current_frame == b"photo-B"  # replaced, not aged out
    assert state.frame_provenance == "attachment"
    state.clear_temporary_state()
    assert state.is_frame_stale() is True and state.frame_provenance is None


def test_provenance_is_recorded_but_does_not_gate_lifetime():
    """CD #497: record provenance, and let BOTH doors keep the frame the same way. It is what makes
    a wrong-photo incident readable afterwards, not a second staleness rule."""
    cam = SessionState(user_id="u", session_id="s")
    cam.set_frame(b"p", provenance="camera")
    txt = SessionState(user_id="u", session_id="s")
    txt.set_frame(b"p", provenance="attachment")
    cam.frame_timestamp = txt.frame_timestamp = datetime.now() - timedelta(minutes=20)
    assert cam.is_frame_stale() == txt.is_frame_stale() == False  # noqa: E712 — the symmetry IS the point
    assert (cam.frame_provenance, txt.frame_provenance) == ("camera", "attachment")


def test_is_frame_stale_no_longer_takes_a_max_age():
    """The parameter is gone, not defaulted — a caller passing a window would otherwise think it
    still meant something."""
    sig = inspect.signature(SessionState.is_frame_stale)
    assert list(sig.parameters) == ["self"]


def test_the_text_door_records_its_provenance():
    import api.routes.conversation as conversation_route

    src = inspect.getsource(conversation_route)
    assert 'provenance="attachment"' in src


# ---------------------------------------------------------------------------------------------
# R3 — the occasion cache
# ---------------------------------------------------------------------------------------------
def _me(*, stashed_occasion, fsm_occasion, frame=b"jpg"):
    return SimpleNamespace(
        _frame_hash=lambda f=None: "H",
        _current_occasion=lambda: fsm_occasion,
        _vision_cache={},
        state=SimpleNamespace(
            current_frame=frame,
            last_rating={"frame_data": frame, "_scored_occasion": stashed_occasion, "score": 8},
        ),
    )


def test_a_new_occasion_on_the_same_photo_misses_the_cache():
    """Turn 1 "rate this for brunch" stashes brunch and pins fsm.occasion=brunch forever. Turn 2
    "how about for the wedding?" used to compare brunch-against-brunch, hit the cache, and narrate
    the BRUNCH-scored read under "Occasion context: wedding"."""
    me = _me(stashed_occasion="brunch", fsm_occasion="brunch")
    assert RatingHandlersMixin._has_fresh_deep_read(me, for_occasion="wedding") is False
    # ...and the same turn under the old comparison would have wrongly hit:
    assert RatingHandlersMixin._has_fresh_deep_read(me) is True


def test_the_same_occasion_still_hits():
    me = _me(stashed_occasion="brunch", fsm_occasion="brunch")
    assert RatingHandlersMixin._has_fresh_deep_read(me, for_occasion="brunch") is True


def test_legacy_untagged_stash_is_still_accepted():
    me = _me(stashed_occasion=None, fsm_occasion="brunch")
    assert RatingHandlersMixin._has_fresh_deep_read(me, for_occasion="wedding") is True


def test_the_rating_turn_passes_its_resolved_occasion():
    """The whole fix is inert unless the call site hands over THIS turn's occasion."""
    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    assert "_has_fresh_deep_read(for_occasion=occasion)" in src
