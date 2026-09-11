"""Round 2 (P6a) — "try again" implies a new frame only in a session that has held one.

`implies_a_new_frame("try again")` is True on purpose: after a bad capture it means recapture
(`test_phantom_recapture`). But prod 2026-09-10 logged `new_frame=True about=True` on a TEXT
"Try again" after a shop timeout, in a session where the camera never opened — the look-state
scope was reasoning about a photo that did not exist.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import implies_a_new_frame  # noqa: E402

_SRC = Path(__file__).parent.parent.joinpath("controller/mira_controller.py").read_text()


def test_the_phrase_test_is_unchanged():
    assert implies_a_new_frame("try again") is True


def test_the_scope_requires_a_frame_this_session():
    assert "_new_frame = implies_a_new_frame(user_input) and self._frames_seen_count() > 0" in _SRC


def test_the_scope_and_its_log_line_read_the_same_value():
    """The log is what prod was read from — it must report what the scope decided."""
    scope = _SRC[_SRC.index("_new_frame = implies_a_new_frame(user_input)") :]
    block = scope[: scope.index("THE FOURTH ROUTE")]
    assert "or _new_frame" in block
    assert "implies_a_new_frame(user_input)," not in block
    assert "                _new_frame," in block
