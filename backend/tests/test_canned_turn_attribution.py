"""W0.3 — a canned apology must be attributable from the turn record alone.

THE ROUND THIS COMES FROM. 8 of 142 sweep runs shipped "I'm having a temporary hiccup", 5 of them
on turn 1, and the report could not name the cause of a single one — so cold-pool and
prompt-cache-miss stayed hypotheses nobody could test.

WHY THE EXISTING INSTRUMENT DID NOT ANSWER IT, and this is the finding. `_note_canned_turn` has
written `controller_error` since R1, but it writes it through `turn_record.note`, and `begin_turn`
is called in exactly two places: `api/routes/hume.py` (prod voice) and `visual_qa_service`. The MCP
door opens none — and the MCP door is what the entire coaching sweep runs on. Measured directly: a
forced handler exception through `send_message` reaches `_note_canned_turn` with
`turn_record.current()` returning None. The instrument was wired to a sink the harness does not
have, and every harness cell has read "no errors recorded" ever since.

So the fix is a second sink on the controller instance, which does not depend on the observability
stack being armed. Prod keeps the turn-record note; the DB queries that read it keep working.

THE TIMEOUT PATH IS DELIBERATELY NOT IN THIS POPULATION. `_execute_handler` catches its own
`TimeoutError` and RETURNS a different sentence ("Sorry, that's taking longer than expected"), so it
never reaches the controller's except arm. Conflating the two would put a slow-but-working handler
in the same bucket as a crash, which is the misdiagnosis the sweep report already made once.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


class _Ctl:
    """The method under test, unbound from the controller's import graph."""

    def __init__(self):
        self._last_canned_turn = {}

    from controller.eura_controller import EuraController as _MC

    _note_canned_turn = _MC._note_canned_turn


class TestTheCauseIsOnTheInstance:
    def test_a_handler_failure_names_site_type_and_intent(self):
        ctl = _Ctl()
        ctl._note_canned_turn("handler:small_talk", RuntimeError("boom"))
        got = ctl._last_canned_turn
        assert got["controller_error_site"] == "handler:small_talk"
        assert got["controller_error_type"] == "RuntimeError"
        assert got["controller_error_intent"] == "small_talk"
        # R1's original string is unchanged in shape — the structured fields are additions.
        assert got["controller_error"].startswith("handler:small_talk: RuntimeError: boom")

    def test_the_empty_response_path_has_no_exception_and_says_so(self):
        """`empty_responses` is the silent branch: no exception, and it must still attribute."""
        ctl = _Ctl()
        ctl._note_canned_turn("empty_responses", None)
        got = ctl._last_canned_turn
        assert got["controller_error_site"] == "empty_responses"
        assert got["controller_error_type"] is None
        assert got["controller_error_intent"] is None

    def test_reached_model_is_the_split_the_turn_1_probe_needs(self):
        """False when the turn failed BEFORE the model call. Absent llm leg, absent timings."""
        ctl = _Ctl()
        ctl._note_canned_turn("handler:general_chat", ValueError("x"))
        got = ctl._last_canned_turn
        assert got["controller_error_reached_model"] is False
        assert got["controller_error_model_ms"] is None
        assert got["controller_error_cache_read"] is None

    def test_telemetry_never_raises(self):
        """A turn that has already failed does not get to fail twice."""
        ctl = _Ctl()
        ctl._note_canned_turn(None, RuntimeError("boom"))  # type: ignore[arg-type]
        # No assertion on content — the contract is only that it did not raise.


class TestTheAttributionDoesNotOutliveItsTurn:
    def test_a_stale_attribution_would_book_a_good_turn_as_a_failed_one(self):
        """The controller is POOLED per (user_id, modality), so this is a real hazard.

        `process_user_request` blanks the field at the top of every turn, beside
        `reset_rewrite_capture` and for the same reason — the stale-read failure that made that
        call necessary is the same failure one field over.
        """
        import re

        src = Path(__file__).parent.parent.joinpath("controller/eura_controller.py").read_text()
        blank = re.search(r"^\s*self\._last_canned_turn = \{\}\s*$", src, re.M)
        assert blank, "process_user_request must blank _last_canned_turn at the top of the turn"
        assert src.index("reset_rewrite_capture()") < blank.start(), (
            "the blank belongs with the other per-turn resets, not after the turn has run"
        )


class TestTheTimeoutPathIsADifferentPopulation:
    def test_the_two_sentences_are_distinct(self):
        """If these ever converge, every attribution built on the split becomes wrong."""
        from controller.response_formatter import format_error_response

        src = Path(__file__).parent.parent.joinpath("controller/eura_controller.py").read_text()
        assert "Sorry, that's taking longer than expected." in src
        assert format_error_response("api_error") == (
            "I'm having a temporary hiccup. Can you try that again in a moment?"
        )
        assert "taking longer" not in format_error_response("api_error")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
