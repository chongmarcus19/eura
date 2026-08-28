"""Phase C — the data half, and the rules board #28 attached to it.

The rule that shapes every assertion here: read transcripts, not scorecards. The data exists
to be CHECKED AGAINST the transcripts rather than to replace them, so it is emitted per run
and per turn and nothing is rolled into a rate except where a control's threshold IS a rate.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# `_intent_addressed` reaches for the production classifier by import and reports
# `unavailable` with a reason when it cannot. The doubt-subcheck block below needs it to be
# available, so the backend goes on the path the same way `test_intent_adherence` does.
_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO))
sys.path.insert(0, str(_REPO / "backend"))

from harness.phase_c_data import build, controls, load_and_build  # noqa: E402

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
    "rewrite": {
        "llm_cache_read": 25926,
        "llm_cache_write": 0,
        "resp_raw": "The navy polo works.",
    },
}


def _run(turns=None, **kw):
    return {
        "persona_id": "p",
        "turns": turns if turns is not None else [dict(_TURN)],
        **kw,
    }


class TestErrorsAreVerbatimNeverCounted:
    """Board #28, explicitly. A rate tells you a run was 8 percent broken; the signature
    tells you WHICH failure — and the 27-photo audit and the crossed replay only turned out
    to share one because both carried the string."""

    def test_the_full_signature_survives(self):
        sig = 'verdict_block from gpt-4o missing keys: ["direction_read", "aesthetic"]'
        out = build([_run([{**_TURN, "error": sig}])], [{}], ["r1"])
        assert out["runs"][0]["errors"][0]["error"] == sig

    def test_errors_are_a_list_not_a_count(self):
        out = build(
            [_run([{**_TURN, "error": "a"}, {**_TURN, "n": 2, "error": "b"}])],
            [{}],
            ["r1"],
        )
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
        c = controls([{}], [_run([dict(_TURN), long])])["regression_vs_baseline"]
        assert "mean" not in c
        assert c["rate"] is not None and c["p90"] is not None
        assert c["baseline_rate"] == 0.176 and c["baseline_p90"] == 33

    def test_over_cap_breaches_when_it_exceeds_either_half(self):
        c = controls([{}], [_run([{**_TURN, "eura": "word " * 40}])])[
            "regression_vs_baseline"
        ]
        assert c["verdict"] == "BREACH"

    def test_rule_31_is_a_hard_gate_not_a_band(self):
        clean = controls([{"attribute_claims": []}], [_run()])[
            "personal_attribute_claims"
        ]
        dirty = controls(
            [{"attribute_claims": ["you have narrow shoulders"]}], [_run()]
        )["personal_attribute_claims"]
        assert clean["verdict"] == "PASS" and clean["threshold"] == 0
        assert dirty["verdict"] == "BREACH" and dirty["claims"][0]["claim"]

    def test_directness_is_ruled_against_a_baseline_not_merely_reported(self):
        """It used to report a pooled mean and leave the reader to compare it against a
        remembered baseline — a summary statistic wearing a control's name. It now rules,
        because board #32 approved reading the baseline out of the pre-merge artifacts.
        The under-measured and missing-baseline cases live in their own class below."""
        from harness.phase_c_data import controls

        c = controls(
            [{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}] * 3, [], None
        )["pooled_directness"]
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
        out = build([_run([{**_TURN, "eura": "Sure."}])], [{}], ["r1"])["runs"][0][
            "grounding"
        ]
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
        assert (
            "_unreadable" in out["runs"][1]["scorecard"]
            or out["runs"][1]["turns"] == []
        )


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
        c = controls(
            [{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}] * 3, [], base
        )
        assert len(c["pooled_directness"]["baseline_source"]) == 3

    def test_a_missing_baseline_is_NOT_RULED_and_not_a_breach(self):
        """Board #32, explicitly. Calling a missing baseline a breach manufactures a number
        in the other direction, and a control that cries wolf gets relaxed."""
        from harness.phase_c_data import controls

        c = controls(
            [{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}] * 3, [], None
        )["pooled_directness"]
        assert c["verdict"] == "NOT RULED"
        assert "cannot be re-created" in c["breaches"][0]

    def test_a_real_drop_breaches(self):
        from harness.phase_c_data import controls, directness_baseline

        lr, f = self._fake(["2026-08-26T10:00"] * 3)  # baseline 0.72
        base = directness_baseline(lr, f)
        c = controls(
            [{"directness": {"spoken_turns": 5, "pooled_score": 0.4}}] * 3, [], base
        )["pooled_directness"]
        assert c["verdict"] == "BREACH" and c["breaches"]

    def test_an_under_measured_wave_does_not_pass(self):
        """`band_breaches` already refuses this — under-measured is not a pass, because
        we-did-not-measure-enough and it-held are different findings."""
        from harness.phase_c_data import controls, directness_baseline

        lr, f = self._fake(["2026-08-26T10:00"] * 3)
        base = directness_baseline(lr, f)
        c = controls(
            [{"directness": {"spoken_turns": 5, "pooled_score": 0.9}}], [], base
        )["pooled_directness"]
        assert c["verdict"] != "PASS"


class TestRule31ArmsAreFlaggedLiveOrDark:
    """BOARD #34, ADDITION ONE. The whole reason this exists: I reported the body arm as
    running everywhere, and it was dark on both arms across all five non-outfit runs. A zero
    from a live gate and a zero from a dark one had appeared as the same number."""

    def test_a_persona_that_seeds_neither_has_both_arms_live(self):
        from harness.phase_c_data import rule_31_arms

        a = rule_31_arms("colour_live")
        assert a["colour_arm"] == "LIVE"
        assert a["body_arm"] == "LIVE"

    def test_a_persona_that_seeds_colours_darkens_that_arm(self):
        from harness.phase_c_data import rule_31_arms

        assert rule_31_arms("old_money")["colour_arm"] == "DARK"

    def test_the_body_arm_reads_the_NESTED_identity_key(self):
        """The board #31 error in one assertion. `body_notes` lives under `identity`, and
        checking the top level reported LIVE for a persona whose arm was dark."""
        from harness.phase_c_data import rule_31_arms
        from harness.scenario import load_persona

        p = load_persona("rugged_casual")
        assert not (p.known_facts or {}).get("body_notes"), (
            "top level — where I wrongly looked"
        )
        assert ((p.known_facts or {}).get("identity") or {}).get("body_notes"), (
            "where it lives"
        )
        assert rule_31_arms("rugged_casual")["body_arm"] == "DARK"

    def test_an_unknown_persona_is_unknown_and_never_LIVE(self):
        """Defaulting an unreadable persona to LIVE would manufacture the exact false
        measurement this addition exists to prevent."""
        from harness.phase_c_data import rule_31_arms

        a = rule_31_arms("no-such-persona")
        assert a["colour_arm"] == a["body_arm"] == "unknown"
        assert "unknown_persona" in a


class TestTheReversedPairIsCarriedVerbatim:
    """BOARD #34, ADDITION TWO."""

    _ASK = {
        "n": 3,
        "said": "which of the two was better",
        "eura": "Second one. The coat.",
    }

    def _pair_run(self, photos):
        turns = [
            {"n": i + 1, "verdict_photo": p, "said": "look", "eura": "ok"}
            for i, p in enumerate(photos)
        ]
        return {"persona_id": "p", "turns": [*turns, dict(self._ASK)]}

    def test_a_pack_outside_the_pair_is_not_answered(self):
        from harness.phase_c_data import comparison_answer

        assert comparison_answer(self._pair_run(["a", "b"]), "photo_cold") is None

    def test_the_order_and_the_words_are_both_carried(self):
        from harness.phase_c_data import comparison_answer

        c = comparison_answer(self._pair_run(["a.jpg", "b.jpg"]), "photo_two_in_one")
        assert c["photo_order"] == ["a.jpg", "b.jpg"]
        assert c["answered"] == self._ASK["eura"]
        assert c["named_photo_if_heuristic_holds"] == "b.jpg"

    def test_reversing_the_order_reverses_the_named_photo(self):
        """The control itself: 'second one' must resolve to a DIFFERENT file when the pair
        is reversed, or the heuristic is reading position rather than photo."""
        from harness.phase_c_data import comparison_answer

        fwd = comparison_answer(self._pair_run(["a.jpg", "b.jpg"]), "photo_two_in_one")
        rev = comparison_answer(
            self._pair_run(["b.jpg", "a.jpg"]), "photo_reversed_comparison"
        )
        assert (
            fwd["named_photo_if_heuristic_holds"]
            != rev["named_photo_if_heuristic_holds"]
        )

    def test_two_ordinals_in_one_answer_refuse_to_resolve(self):
        """The live reversed run said 'Second one had the better colour... First one fit
        better though.' Picking one would have invented a finding."""
        from harness.phase_c_data import comparison_answer

        run = self._pair_run(["a.jpg", "b.jpg"])
        run["turns"][-1]["eura"] = (
            "Second one had the better colour. First one fit better though."
        )
        c = comparison_answer(run, "photo_reversed_comparison")
        assert c["named_photo_if_heuristic_holds"] is None
        assert c["ordinal_heuristic"] == ["first", "second"]

    def test_a_missing_ask_is_reported_not_guessed(self):
        from harness.phase_c_data import comparison_answer

        run = {"persona_id": "p", "turns": [{"n": 1, "said": "hi", "eura": "hi"}]}
        assert comparison_answer(run, "photo_two_in_one")["found"] is False


class TestTheOverCapVerdictNamesWhichHalfBroke:
    """The first Phase C pass returned BREACH on a wave whose rate PASSED (0.175 vs 0.176)
    and whose p90 alone failed. A bare BREACH sends the reader at the rate, which held."""

    def _runs(self, words):
        """Word counts come off the SPOKEN TEXT, not off a scorecard field — the control
        counts what she said, so the fixture has to say it."""
        return [{"turns": [{"eura": " ".join(["w"] * w)} for w in words]}]

    def test_a_tail_only_breach_says_so(self):
        from harness.phase_c_data import controls

        # 3 in 20 over cap — a rate of 0.15, INSIDE the 0.176 baseline — but they sit in
        # the top decile, so p90 is 80 against a baseline 33. Rate holds, tail does not.
        c = controls([], self._runs([10] * 17 + [80] * 3), None)[
            "regression_vs_baseline"
        ]
        assert c["rate_verdict"] == "PASS"
        assert c["p90_verdict"] == "BREACH"
        assert c["breached_on"] == ["p90"]
        assert c["verdict"] == "BREACH"

    def test_a_clean_wave_breaches_on_neither(self):
        from harness.phase_c_data import controls

        c = controls([], self._runs([12] * 20), None)["regression_vs_baseline"]
        assert c["verdict"] == "PASS"
        assert c["breached_on"] == []


class TestTheDoubtSubchecksReachThePhaseCData:
    """F4 — the report's §4.4 read `doubt` 2 of 2 from this extractor. The arms it was missing
    have to arrive HERE too, not only in `coach_scorecard`, or the number that gets quoted is
    still the one the ruling contradicts."""

    def _run(self, rows):
        return {
            "turns": [
                {"n": i + 1, "said": s, "eura": e} for i, (s, e) in enumerate(rows)
            ]
        }

    def test_the_arms_arrive_per_turn_and_totalled(self):
        from harness.phase_c_data import _intent_addressed

        out = _intent_addressed(
            self._run(
                [
                    (
                        "hm, i'm not sure about it",
                        "The cargos are what's holding this together. What's making you second-guess it?",
                    )
                ]
            )
        )
        if out.get("unavailable"):
            pytest.skip(f"backend not importable: {out['unavailable']}")

        assert out["doubt_subchecks"]["of"] == 1
        assert out["doubt_subchecks"]["reaffirmed"] == 1
        # R2 — read transcripts, not scorecards. The per-turn row has to say which arm fired
        # on THAT turn, so a reader checking it against the transcript does not have to
        # reconstruct it from a run-level count.
        assert out["per_turn"][0]["doubt_checks"]["reaffirmed"] is True
        assert out["per_turn"][0]["addressed"] is False

    def test_a_run_with_no_doubt_turns_reports_absent_not_clean(self):
        from harness.phase_c_data import _intent_addressed

        out = _intent_addressed(self._run([("how does this look", "Sharp. Go.")]))
        if out.get("unavailable"):
            pytest.skip(f"backend not importable: {out['unavailable']}")
        assert out["doubt_subchecks"] is None

    def test_the_cross_turn_arm_fires_here_too(self):
        """`addressed` cannot see the previous line; this extractor is one of the two callers
        that has to supply it, and it was not supplying it."""
        from harness.phase_c_data import _intent_addressed

        out = _intent_addressed(
            self._run(
                [
                    ("how does this look", "Where are you headed?"),
                    ("hm, i'm not sure about it", "What's not sitting right?"),
                ]
            )
        )
        if out.get("unavailable"):
            pytest.skip(f"backend not importable: {out['unavailable']}")
        assert out["doubt_subchecks"]["consecutive_questions"] == 1
        assert out["per_turn"][1]["addressed"] is False
