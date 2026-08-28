"""Phase C — the data half, and the rules board #28 attached to it.

The rule that shapes every assertion here: read transcripts, not scorecards. The data exists
to be CHECKED AGAINST the transcripts rather than to replace them, so it is emitted per run
and per turn and nothing is rolled into a rate except where a control's threshold IS a rate.
"""

from __future__ import annotations

import json

from harness.phase_c_data import build, controls, load_and_build

_TURN = {
    "n": 1,
    "said": "how does this look",
    "eura": "The navy polo works.",
    "verdict_photo": "p.jpg",
    "latency_ms": 900,
    "reasoner_ms": 6500,
    "a_ms": 3200,
    "b_ms": 2800,
    "verdict": {"phase_runs": [{"phase": "fit", "latency_ms": 2700}]},
    "rewrite": {"llm_cache_read": 25926, "llm_cache_write": 0, "resp_raw": "The navy polo works."},
}


def _run(turns=None, **kw):
    return {"persona_id": "p", "turns": turns if turns is not None else [dict(_TURN)], **kw}


class TestErrorsAreVerbatimNeverCounted:
    """Board #28, explicitly. A rate tells you a run was 8 percent broken; the signature
    tells you WHICH failure — and the 27-photo audit and the crossed replay only turned out
    to share one because both carried the string."""

    def test_the_full_signature_survives(self):
        sig = 'verdict_block from gpt-4o missing keys: ["direction_read", "aesthetic"]'
        out = build([_run([{**_TURN, "error": sig}])], [{}], ["r1"])
        assert out["runs"][0]["errors"][0]["error"] == sig

    def test_errors_are_a_list_not_a_count(self):
        out = build([_run([{**_TURN, "error": "a"}, {**_TURN, "n": 2, "error": "b"}])], [{}], ["r1"])
        errs = out["runs"][0]["errors"]
        assert isinstance(errs, list) and [e["error"] for e in errs] == ["a", "b"]

    def test_a_clean_run_reports_an_empty_list_rather_than_nothing(self):
        assert build([_run()], [{}], ["r1"])["runs"][0]["errors"] == []


class TestLatencyIsAsRecorded:
    def test_the_reasoner_and_the_coaching_call_are_never_summed(self):
        """They can OVERLAP — the reasoner fires at frame arrival — which is the whole
        subject of A2's ordering question. A pre-summed number cannot be re-read."""
        row = build([_run()], [{}], ["r1"])["runs"][0]["turns"][0]
        assert row["reasoner_ms"] == 6500 and row["latency_ms"] == 900
        assert not any("total" in k for k in row)

    def test_the_phase_split_is_carried_whole(self):
        """Board #19 turned on max(ThreadB, READ) + TASTE versus their sum. A reduced number
        cannot answer that."""
        row = build([_run()], [{}], ["r1"])["runs"][0]["turns"][0]
        assert row["phase_runs"] == [{"phase": "fit", "latency_ms": 2700}]
        assert row["a_ms_thread_b"] == 3200 and row["b_ms_the_read"] == 2800

    def test_the_columns_are_named_for_the_phase_they_time(self):
        """a_ms is perception (THREAD B) and b_ms is verdict (THE READ). I shipped them
        swapped once and CD built a reading on it."""
        row = build([_run()], [{}], ["r1"])["runs"][0]["turns"][0]
        assert "thread_b" in "a_ms_thread_b" and "the_read" in "b_ms_the_read"
        assert row["a_ms_thread_b"] == _TURN["a_ms"]

    def test_the_cache_pair_rides_along(self):
        row = build([_run()], [{}], ["r1"])["runs"][0]["turns"][0]
        assert row["llm_cache_read"] == 25926 and row["llm_cache_write"] == 0


class TestTheControlsAreControls:
    """Each carries its threshold and a verdict. A control that reports a number and leaves
    the reader to compare it against a remembered baseline is a summary statistic wearing a
    control's name."""

    def test_over_cap_is_a_rate_and_a_tail_never_a_mean(self):
        long = {**_TURN, "eura": "word " * 40}
        c = controls([{}], [_run([dict(_TURN), long])])["over_cap"]
        assert "mean" not in c
        assert c["rate"] is not None and c["p90"] is not None
        assert c["baseline_rate"] == 0.176 and c["baseline_p90"] == 33

    def test_over_cap_breaches_when_it_exceeds_either_half(self):
        c = controls([{}], [_run([{**_TURN, "eura": "word " * 40}])])["over_cap"]
        assert c["verdict"] == "BREACH"

    def test_rule_31_is_a_hard_gate_not_a_band(self):
        clean = controls([{"attribute_claims": []}], [_run()])["personal_attribute_claims"]
        dirty = controls([{"attribute_claims": ["you have narrow shoulders"]}], [_run()])[
            "personal_attribute_claims"
        ]
        assert clean["verdict"] == "PASS" and clean["threshold"] == 0
        assert dirty["verdict"] == "BREACH" and dirty["claims"][0]["claim"]

    def test_directness_refuses_to_rule_on_fewer_than_three_runs(self):
        """The quantisation hazard directness.py documents: five turns move
        bare_imperative_share in steps of 0.20, so a single run at convergence is a fragile
        instrument. Refusing is the honest answer; a number here would invite a comparison."""
        c = controls([{"directness": {"spoken_turns": 4, "pooled_score": 0.9}}], [_run()])[
            "pooled_directness"
        ]
        assert c["verdict"] == "not ruled"
        assert "at least 3 runs" in c["cannot_rule_because"]

    def test_directness_reports_once_it_has_enough_runs(self):
        cards = [{"directness": {"spoken_turns": 4, "pooled_score": 0.9}} for _ in range(3)]
        c = controls(cards, [_run() for _ in range(3)])["pooled_directness"]
        assert c["runs_usable"] == 3 and c["pooled_mean"] == 0.9
        assert c["cannot_rule_because"] is None


class TestIntentAdherenceIsPerActNeverPooled:
    def test_the_shape_is_per_act(self):
        out = build([_run()], [{}], ["r1"])["runs"][0]["intent_addressed"]
        assert "by_act" in out and "per_turn" in out
        assert not any(k.startswith("overall") for k in out["by_act"])

    def test_an_unavailable_backend_says_so_rather_than_reporting_zero(self):
        """Reporting nothing and reporting zero are different facts, and zero is the more
        flattering of the two."""
        from harness import phase_c_data

        src = __import__("inspect").getsource(phase_c_data._intent_addressed)
        assert "unavailable" in src


class TestGroundingIsPerTurn:
    def test_a_turn_that_fired_nothing_is_reported_rather_than_omitted(self):
        """An absent row and a row of zeroes are different facts about the turn."""
        out = build([_run([{**_TURN, "eura": "Sure."}])], [{}], ["r1"])["runs"][0]["grounding"]
        assert len(out["per_turn"]) == 1
        assert out["per_turn"][0]["fired"] is False


class TestLoading:
    def test_an_unreadable_run_is_named_rather_than_dropped(self):
        """A run that silently vanishes from a ten-run wave is a wave that looks like nine."""

        def _fetch(rid, name):
            if rid == "bad":
                raise RuntimeError("no such run")
            return json.dumps(_run())

        out = load_and_build(["good", "bad"], _fetch)
        assert out["wave_runs"] == 2
        assert "_unreadable" in out["runs"][1]["scorecard"] or out["runs"][1]["turns"] == []
