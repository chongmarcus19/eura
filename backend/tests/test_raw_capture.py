"""A4 — the model's own line, before the rewriter chain touched it.

WHY A SEPARATE FILE FROM THE PARITY TEST. `test_rewrite_snapshot_parity` proves every
key `_blank_capture()` declares survives the trip, and it proves it by stuffing list
fields with sentinels — non-list fields are skipped on the populated path by
construction. `resp_raw` is a STRING, so parity covers its presence and nothing at all
about its value. A key that arrives reliably None is the exact failure mode the plan
names: five times this year a metric has read a field that never arrived, and a field
that is always None reads as MEASURED-AND-EMPTY.

So this asserts the value reaches the reader with real content in it.

WHAT IT IS FOR. Phase 0 established `scrub_phrase_tics` collapsing two differently
worded model outputs into one identical string. Without the input, "she says the same
thing to every photo" is unattributable — a prompt defect if the model produced one
line twice, a rewriter defect if it produced two and the chain flattened them. Opposite
fixes. `stages` cannot settle it: a stage records its name and whether it fired, not the
text it consumed, and a turn where nothing fires records nothing at all.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller import response_rewriter as rw
from controller.response_rewriter import (
    _blank_capture,
    begin_rewrite_capture,
    reset_rewrite_capture,
    rewrite_capture,
)
from eura_mcp.diagnostics import rewrite_snapshot

_LINE = "The bomber is cropped at the waist and the chinos are wide. Switch to straight leg."


@pytest.fixture(autouse=True)
def _fresh_capture():
    """`LAST_REWRITE_CAPTURE` is a PROCESS GLOBAL — the module says so at its declaration.
    So a test that writes it leaves the next test reading the previous turn's capture,
    which is the same staleness `begin_rewrite_capture` exists to clear on the live path.
    Reset before and after, so "the chain never ran" means a fresh process and not
    whatever the test above happened to leave behind."""
    rw.LAST_REWRITE_CAPTURE = _blank_capture()
    yield
    rw.LAST_REWRITE_CAPTURE = _blank_capture()


class TestRawReachesTheReader:
    def test_begin_capture_keeps_the_string_not_only_its_length(self):
        """The write. `resp_chars_in` has always carried the length; this is the string."""
        begin_rewrite_capture(_LINE)
        cap = rewrite_capture()
        assert cap["resp_raw"] == _LINE
        assert cap["resp_chars_in"] == len(_LINE)

    def test_the_snapshot_forwards_it_with_real_content(self, monkeypatch):
        """The trip out to the MCP, asserted on the VALUE. A projection that forwards the
        key and drops the content passes the parity test and fails A4."""
        cap = _blank_capture()
        cap["captured"] = True
        cap["resp_raw"] = _LINE
        cap["resp_chars_in"] = len(_LINE)
        monkeypatch.setattr(rw, "rewrite_capture", lambda: cap)

        out = rewrite_snapshot()
        assert out["resp_raw"] == _LINE, f"resp_raw arrived as {out.get('resp_raw')!r}"

    def test_a_turn_that_never_reached_the_rewriter_reads_none_not_empty(self):
        """Absent and empty are different facts. None means the chain never ran; "" would
        mean the model returned nothing, which is a real and separately interesting event
        (I2 hypothesised zero-length generations). Conflating them would retire that
        distinction the same week it became measurable."""
        assert _blank_capture()["resp_raw"] is None
        assert rewrite_snapshot()["resp_raw"] is None

    def test_an_empty_generation_is_recorded_as_empty_not_as_absent(self):
        begin_rewrite_capture("")
        assert rewrite_capture()["resp_raw"] == ""
        assert rewrite_capture()["resp_chars_in"] == 0

    def test_a_none_response_stays_none(self):
        """`begin_rewrite_capture(None)` is reachable — the controller calls it with
        whatever the model handed back. `resp_chars_in` already coerces to 0; the string
        must NOT coerce to "", or a failed generation would read as an empty one."""
        begin_rewrite_capture(None)
        assert rewrite_capture()["resp_raw"] is None
        assert rewrite_capture()["resp_chars_in"] == 0


_PREVIOUS_TURN = "That works as it is — the overcoat is carrying it."


class TestTheCaptureDoesNotSurviveIntoTheNextTurn:
    """D1 (2026-08-28) — the tenth field-never-arrives defect of the round, wearing
    repetition's clothes.

    `begin_rewrite_capture` sets `captured=True` and nothing ever set it back. `_blank_capture()`
    was only called from inside it, one line before the flag flips. So the promise that a turn
    which never reached the rewriter reads `captured=False` held for the first turn of a process
    and no other.

    THE SYMPTOM WAS FINAL-TURN-SPECIFIC, WHICH IS WHY IT LOOKED LIKE REPETITION. Three paths in
    `process_user_request` return before the chain — the outcome acknowledgement, the severed
    clarification, the unclear-intent redirect — and those turns cluster at the end of a
    conversation. On any of them `[RAW]` carried the PREVIOUS turn's line beside THIS turn's
    shipped one, which reads exactly like the model emitting a verbatim duplicate.
    """

    def test_a_turn_that_early_returns_does_not_report_the_previous_turns_raw(self):
        """The defect, in two turns. Turn one reaches the chain; turn two does not."""
        begin_rewrite_capture(_PREVIOUS_TURN)
        assert rewrite_capture()["resp_raw"] == _PREVIOUS_TURN

        # Turn two starts. The controller blanks, then returns early — no
        # `begin_rewrite_capture`, because the chain was never reached.
        reset_rewrite_capture()

        cap = rewrite_capture()
        assert cap["captured"] is False
        assert cap["resp_raw"] is None, f"turn two reported turn one's line: {cap['resp_raw']!r}"

    def test_it_reaches_the_reader_that_way_too(self):
        """Not just the module global — the value the MCP hands the harness. A fix that
        corrects the dict and not the projection is the same class of defect one layer out."""
        begin_rewrite_capture(_PREVIOUS_TURN)
        reset_rewrite_capture()

        out = rewrite_snapshot()
        assert out["resp_raw"] is None
        assert out["captured"] is False

    def test_the_stages_go_with_it(self):
        """`resp_raw` is the field A4 reads, but `stages` is what a reader uses to attribute a
        change to a stage. A stale stage list on a turn that ran no stages attributes the
        previous turn's rewriting to this one."""
        begin_rewrite_capture(_PREVIOUS_TURN)
        rw.LAST_REWRITE_CAPTURE["stages"].append({"stage": "scrub_phrase_tics", "fired": True})

        reset_rewrite_capture()
        assert rewrite_capture()["stages"] == []

    def test_a_turn_that_DOES_reach_the_chain_still_captures(self):
        """The control. Blanking at the top of every turn must not cost the capture on the
        turns that do run — that would trade a stale value for no value, which is the trade
        `begin_rewrite_capture` made when it nulled `LAST_CALL_CAPTURE` at board #21."""
        reset_rewrite_capture()
        begin_rewrite_capture(_LINE)

        cap = rewrite_capture()
        assert cap["captured"] is True
        assert cap["resp_raw"] == _LINE

    def test_the_consumed_call_seq_is_NOT_reset(self):
        """`_LAST_CONSUMED_CALL_SEQ` is the cross-turn marker that tells a canned path its
        `LAST_CALL_CAPTURE` is stale. Clearing it here would let a turn that made no model call
        adopt the previous turn's `llm_resp_chars` and cache pair — the exact defect the
        sequence was added to close, re-opened by the fix for a different one."""
        rw._LAST_CONSUMED_CALL_SEQ = 41
        reset_rewrite_capture()
        assert rw._LAST_CONSUMED_CALL_SEQ == 41
