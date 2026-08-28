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

    def test_directness_is_ruled_against_a_baseline_not_merely_reported(self):
        """It used to report a pooled mean and leave the reader to compare it against a
        remembered baseline — a summary statistic wearing a control's name. It now rules,
        because board #32 approved reading the baseline out of the pre-merge artifacts.
        The under-measured and missing-baseline cases live in their own class below."""
        from harness.phase_c_data import controls

        c = controls([{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}] * 3, [], None)[
            "pooled_directness"
        ]
        assert c["verdict"] in {"PASS", "BREACH", "NOT RULED"}
        assert "breaches" in c and "baseline_source" in c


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


class TestTheDirectnessBaselineIsReadNotReFired:
    """Board #32 approved reading the baseline out of the pre-merge run artifacts, and it is
    the only honest option: the band is a delta against a sweep taken BEFORE the first change
    landed, and W1, W2, W3 and W4 are all on main. A sweep fired tonight would measure the
    changed system and call it the baseline.

    Those artifacts are non-renewable. Every clean baseline this round will ever have already
    exists or does not."""

    def _fake(self, created_list):
        runs = [{"run_id": f"r{i}", "created": c} for i, c in enumerate(created_list)]

        def list_runs(limit=60):
            return runs

        def fetch(rid, name):
            return json.dumps({"directness": {"spoken_turns": 5, "pooled_score": 0.72}})

        return list_runs, fetch

    def test_only_pre_merge_runs_count(self):
        from harness.phase_c_data import MERGE_CUTOFF, directness_baseline

        lr, f = self._fake(["2026-08-26T10:00", "2026-08-28T10:00"])
        out = directness_baseline(lr, f, cutoff=MERGE_CUTOFF)
        assert len(out["runs"]) == 1, "a post-merge run leaked into the baseline"

    def test_it_names_the_runs_it_drew_from(self):
        """The comparison is auditable rather than trusted."""
        from harness.phase_c_data import controls, directness_baseline

        lr, f = self._fake(["2026-08-26T10:00"] * 3)
        base = directness_baseline(lr, f)
        c = controls([{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}] * 3, [], base)
        assert len(c["pooled_directness"]["baseline_source"]) == 3

    def test_a_missing_baseline_is_NOT_RULED_and_not_a_breach(self):
        """Board #32, explicitly. Calling a missing baseline a breach manufactures a number
        in the other direction, and a control that cries wolf gets relaxed."""
        from harness.phase_c_data import controls

        c = controls([{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}] * 3, [], None)[
            "pooled_directness"
        ]
        assert c["verdict"] == "NOT RULED"
        assert "cannot be re-created" in c["breaches"][0]

    def test_a_real_drop_breaches(self):
        from harness.phase_c_data import controls, directness_baseline

        lr, f = self._fake(["2026-08-26T10:00"] * 3)  # baseline 0.72
        base = directness_baseline(lr, f)
        c = controls([{"directness": {"spoken_turns": 5, "pooled_score": 0.4}}] * 3, [], base)[
            "pooled_directness"
        ]
        assert c["verdict"] == "BREACH" and c["breaches"]

    def test_an_under_measured_wave_does_not_pass(self):
        """`band_breaches` already refuses this — under-measured is not a pass, because
        we-did-not-measure-enough and it-held are different findings."""
        from harness.phase_c_data import controls, directness_baseline

        lr, f = self._fake(["2026-08-26T10:00"] * 3)
        base = directness_baseline(lr, f)
        c = controls([{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}], [], base)[
            "pooled_directness"
        ]
        assert c["verdict"] != "PASS"
