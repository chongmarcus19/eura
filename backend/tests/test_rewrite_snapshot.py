"""I1/I2 — the rewriter's diagnostic channel.

The 2026-08-20 batch shipped six malformed lines and two empty spoken turns, and
the only record of what the post-processing chain had done was
`logger.info("[CLOSURE_DEFUSE] defused %d premature-close span(s)")` -- a COUNT,
readable only by whoever was attached to the process, naming neither the text nor
the pattern. Diagnosing it meant reading regex tables and reconstructing inputs by
hand. These tests pin the channel that replaces that, per the standing rule in
planning/DESIGN_LOG.md: a channel that cannot be read off the report is not
finished, and logging is not instrumenting.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import (  # noqa: E402
    begin_rewrite_capture,
    defuse_premature_closure,
    scrub_phrase_tics,
)
from eura_mcp import diagnostics  # noqa: E402


class TestRewriteSnapshot:
    def test_uncaptured_turn_reads_as_not_applicable(self):
        """`captured` is the sentinel, as in prompt_snapshot(): False means the chain
        never ran (early-return intent, cached duplicate) — not that nothing happened."""
        import controller.response_rewriter as rw

        rw.LAST_REWRITE_CAPTURE = rw._blank_capture()
        snap = diagnostics.rewrite_snapshot()
        assert snap["captured"] is False
        assert snap["stages"] == []

    def test_records_each_stage_with_its_patterns(self):
        begin_rewrite_capture("you're not trying too hard.")
        out = scrub_phrase_tics("you're not trying too hard.")
        snap = diagnostics.rewrite_snapshot()
        assert snap["captured"] is True
        entry = next(s for s in snap["stages"] if s["stage"] == "scrub_phrase_tics")
        assert entry["changed"] is True
        assert entry["before"] != entry["after"]
        assert entry["patterns_fired"], "a mutation nobody can attribute to a rule is not diagnosable"
        assert entry["rejected"] is None
        assert out.strip()

    def test_malformed_out_is_the_a1_gate_and_reads_the_final_text(self):
        begin_rewrite_capture("Navy blazer and dark denim.")
        scrub_phrase_tics("Navy blazer and dark denim.")
        assert diagnostics.rewrite_snapshot()["malformed_out"] is None

    def test_validity_fires_is_reported_separately_from_malformed_out(self):
        """They answer different questions. A fire means a stage was rolled back, so its
        banned phrase shipped. malformed_out means the turn went out broken anyway."""
        import controller.response_rewriter as rw

        begin_rewrite_capture("seed")
        rw._guard("synthetic", "Navy blazer and dark denim.", "Navy blazer and", ["synthetic"])
        snap = diagnostics.rewrite_snapshot()
        assert snap["validity_fires"] == 1
        assert snap["stages"][-1]["rejected"] == "dangling_clause"

    def test_stage_text_is_clipped_for_the_transcript(self):
        long_line = "Navy blazer, white oxford, dark denim, black chelsea boots. " * 40
        begin_rewrite_capture(long_line)
        scrub_phrase_tics(long_line)
        snap = diagnostics.rewrite_snapshot()
        for entry in snap["stages"]:
            assert len(entry["before"] or "") <= 401
            assert len(entry["after"] or "") <= 401

    def test_snapshot_never_raises(self):
        import controller.response_rewriter as rw

        rw.LAST_REWRITE_CAPTURE = {"captured": True, "stages": "not-a-list"}
        assert diagnostics.rewrite_snapshot()["captured"] in (True, False)

    def test_whole_chain_on_a_send_off_turn_reports_clean(self):
        """The A2 shape end to end: a turn whose entire text is a send-off used to
        defuse to "" and be recorded nowhere."""
        begin_rewrite_capture("Have fun tonight.")
        out = defuse_premature_closure("Have fun tonight.")
        snap = diagnostics.rewrite_snapshot()
        assert out.strip()
        assert snap["validity_fires"] == 0
        assert snap["malformed_out"] is None
        assert snap["resp_chars_out"] and snap["resp_chars_out"] > 0


class TestCaptureResetIsTotal:
    """Board #22 finding 7. `begin_rewrite_capture` reset its own dict and left
    `persona_client.LAST_CALL_CAPTURE` alone, so a turn that never reached the model
    reported the PREVIOUS turn's `llm_resp_chars`. The report read as if the call had
    happened — and this branch has already lost an afternoon to a diagnostic that
    looked plausible and was stale.

    Same PRESENT-vs-ZERO rule the rest of the channel follows: `None` means "did not
    happen", and it has to be REACHABLE. A field that can only ever hold the last true
    value is not a diagnostic.
    """

    # THE MECHANISM CHANGED AND THE PROPERTY DID NOT (board #19, 2026-08-28). These used to
    # assert that `begin_rewrite_capture` NULLS `persona_client.LAST_CALL_CAPTURE`. It no
    # longer does, because that clear destroyed the CURRENT turn's data too: this function
    # runs AFTER the coaching call (`response` is the model's output), so llm_resp_chars and
    # llm_finish_reason read None in every harness artifact from I2 until now, and A3's cache
    # pair came back n=0 for the same reason.
    #
    # The property these tests exist to protect is unchanged and is what they assert now: a
    # value from a previous turn must never be reported as this turn's. A per-call `seq`
    # separates the two — a capture carrying a seq nobody has consumed is this turn's; one
    # already consumed, or carrying none, is stale and is skipped.

    def test_a_stale_capture_is_not_imported(self):
        """The canned path: a turn with no coaching call at all. The previous turn's capture
        is still in the global and must not be picked up."""
        from controller.response_rewriter import begin_rewrite_capture, rewrite_capture
        from services.llm import persona_client

        persona_client.LAST_CALL_CAPTURE = {"seq": 1, "resp_chars": 812}
        begin_rewrite_capture("first turn")
        begin_rewrite_capture("second turn, no model call")
        assert rewrite_capture()["llm_resp_chars"] is None

    def test_a_stale_value_cannot_survive_into_the_next_turn(self):
        """The defect as it read on the report: a turn the model never saw, carrying a
        plausible character count from the turn before it."""
        from controller.response_rewriter import begin_rewrite_capture, rewrite_capture
        from services.llm import persona_client

        persona_client.LAST_CALL_CAPTURE = {"resp_chars": 812}  # no seq: pre-sequence shape
        begin_rewrite_capture("Navy blazer, dark denim.")
        assert rewrite_capture()["llm_resp_chars"] is None

    def test_this_turns_call_IS_reported(self):
        """THE CONTROL, and the bug that was live for months. A capture the reader has not
        consumed is this turn's and must reach the report — the previous mechanism blanked
        it, so the field was structurally incapable of ever holding a value."""
        from controller.response_rewriter import begin_rewrite_capture, rewrite_capture
        from services.llm import persona_client

        persona_client.LAST_CALL_CAPTURE = {
            "seq": 99,
            "resp_chars": 640,
            "finish_reason": "stop",
            "cache_read": 16953,
            "cache_write": 10509,
        }
        begin_rewrite_capture("Navy blazer, dark denim.")
        cap = rewrite_capture()
        assert cap["llm_resp_chars"] == 640
        assert cap["llm_finish_reason"] == "stop"
        assert cap["llm_cache_read"] == 16953
        assert cap["llm_cache_write"] == 10509
