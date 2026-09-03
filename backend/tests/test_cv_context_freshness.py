"""cv_context freshness (camera-into-voice Phase 2).

A camera read feeds coaching only while it's fresh: past CV_CONTEXT_MAX_AGE_SECONDS Eura stops
referencing it (so a look she saw early isn't styled against a whole session later). A new
invocation frame resets the clock; session timeout clears it entirely.
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.session_state import CV_CONTEXT_MAX_AGE_SECONDS, SessionState

_READ = {"items": ["navy blazer", "white tee"], "closet_matches": ["navy blazer"], "cold_identified": False}


def _state():
    return SessionState(session_id="s1", user_id="u1")


def test_unset_cv_context_is_none():
    assert _state().get_fresh_cv_context() is None


def test_fresh_cv_context_is_returned():
    s = _state()
    s.set_cv_context(_READ)
    assert s.get_fresh_cv_context() == _READ


def test_stale_cv_context_reads_as_none():
    s = _state()
    s.set_cv_context(_READ)
    # push the capture time just past the window
    s.cv_context_timestamp = datetime.now() - timedelta(seconds=CV_CONTEXT_MAX_AGE_SECONDS + 5)
    assert s.get_fresh_cv_context() is None, "a look seen long ago must not be fed to coaching"


def test_new_frame_resets_the_freshness_clock():
    s = _state()
    s.set_cv_context(_READ)
    s.cv_context_timestamp = datetime.now() - timedelta(seconds=CV_CONTEXT_MAX_AGE_SECONDS + 5)  # gone stale
    fresh = {"items": ["olive overshirt"], "closet_matches": [], "cold_identified": True}
    s.set_cv_context(fresh)  # a new invocation frame
    assert s.get_fresh_cv_context() == fresh


def test_new_frame_invalidates_the_previous_photos_context_immediately():
    s = _state()
    s.set_cv_context(_READ)

    s.update_frame(b"second-photo", provenance="library")

    assert s.latest_cv_context is None
    assert s.cv_context_timestamp is None
    assert s.get_fresh_cv_context() is None


def test_clear_temporary_state_wipes_cv_context():
    s = _state()
    s.set_cv_context(_READ)
    s.clear_temporary_state()
    assert s.latest_cv_context is None
    assert s.cv_context_timestamp is None
    assert s.get_fresh_cv_context() is None
