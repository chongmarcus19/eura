"""A3 and A4 — the grids, and the guarantees that make their numbers mean anything.

Neither trial was triggerable before (board #11): the photo packs existed but nothing ran
80+ or 75+ cells as a single invocation the way `run_pipeline_audit` runs a 486-call sweep.

WHAT IS TESTED HERE IS THE DESIGN, not the measurement. The measurement needs the box. What
can be pinned from a laptop is everything that would silently invalidate the result: the
grid shape, the constants held constant, the follow-up intents getting a read to follow up
on, and the summary reading the tail rather than the mean.
"""

from __future__ import annotations

import asyncio

import pytest

from harness.trials import crossed, latency
from harness.trials.common import summarise


class TestTheLatencyGrid:
    def test_it_crosses_cold_warm_by_short_long(self):
        assert {c[0] for c in latency.CELLS} == {"cold_short", "cold_long", "warm_short", "warm_long"}

    def test_every_cell_is_a_distinct_combination(self):
        assert len({(cold, long) for _, cold, long in latency.CELLS}) == 4

    def test_the_plans_floor_is_twenty_reps_per_cell(self):
        d = asyncio.run(latency.run_latency_trial(reps=20, dry_run=True))
        assert d["reps_per_cell"] == 20
        assert d["planned_turns"] == 242

    def test_the_turn_estimate_counts_the_filler_and_the_warm_prime(self):
        """80 measured turns is the plan's floor; the ETA a caller reads is the TOTAL. Two
        short cells at 20 turns, two long cells at 20x5, plus one prime per warm cell —
        under-stating it is how a running box gets mistaken for a hung one."""
        d = asyncio.run(latency.run_latency_trial(reps=20, dry_run=True))
        measured = 20 * len(latency.CELLS)
        filler = 20 * len(latency.FILLER) * 2
        primes = 2
        assert d["planned_turns"] == measured + filler + primes

    def test_the_image_and_prompt_are_single_constants(self):
        """The 8.4-13.9s spread that started this round came mostly from the SAME image, so
        varying either would re-confound the thing the trial exists to separate."""
        assert isinstance(latency.IMAGE, str) and latency.IMAGE
        assert isinstance(latency.PROMPT, str) and latency.PROMPT

    def test_the_occasion_is_held_constant(self):
        """The occasion floor is CACHED ON THE OCCASION STRING — warm is free, cold costs
        1-2s. A cold/warm axis that let the occasion vary would be measuring the floor cache
        and calling it cold start. Board #2 amendment, and CD asked for it by name."""
        assert isinstance(latency.OCCASION, str) and latency.OCCASION

    def test_the_long_context_filler_carries_no_photo(self):
        """A photo in the filler would start a second reasoner run, and the cell would
        measure two looks while reporting one."""
        assert all(isinstance(f, str) and f for f in latency.FILLER)


class TestTheCrossedGrid:
    def test_it_crosses_five_images_by_five_intents(self):
        assert len(crossed.IMAGES) >= 5
        assert [k for k, _ in crossed.INTENTS] == ["overall", "change", "focal", "doubt", "reject"]

    def test_the_images_are_distinct(self):
        """The original batch used three distinct images with one appearing in four of five
        packs, so every finding depending on cross-image variation was confounded. That is
        the design flaw the plan named."""
        assert len(set(crossed.IMAGES)) == len(crossed.IMAGES)

    def test_the_intents_are_the_recorded_failures_verbatim(self):
        utterances = dict(crossed.INTENTS)
        assert utterances["change"] == "what would you change"
        assert utterances["focal"] == "and the shoes?"
        assert utterances["reject"] == "let me try something else"

    def test_the_follow_up_intents_get_a_read_to_follow_up_on(self):
        """"and the shoes?" as a cold opening is a question about nothing. Without the
        establishing turn the grid would measure five cold openings and call it intent
        adherence."""
        assert crossed.NEEDS_A_READ_FIRST == {"focal", "doubt", "reject"}

    def test_the_plans_floor_is_seventy_five_cells(self):
        d = asyncio.run(crossed.run_crossed_replay(reps=3, dry_run=True))
        assert d["planned_cells"] == 75

    def test_the_follow_up_intents_cost_two_turns_each(self):
        d = asyncio.run(crossed.run_crossed_replay(reps=1, images=1, dry_run=True))
        # 2 one-turn intents + 3 two-turn intents = 8 turns per image per rep.
        assert d["planned_turns"] == 8


class TestTheCrossedSummaryAnswersThePlansQuestion:
    def _cells(self, rows):
        return [
            {"image": img, "intent": act, "measured": {"eura": said, "rewrite": {"resp_raw": raw}}}
            for img, act, said, raw in rows
        ]

    def test_one_distinct_response_per_image_is_intent_loss(self):
        """The governing defect: the same words came back whatever he asked."""
        out = crossed._summarise(
            self._cells([("A", "overall", "same", "same"), ("A", "focal", "same", "same")])
        )
        assert out["distinct_responses_per_image"]["A"] == 1

    def test_one_distinct_response_per_intent_is_templating(self):
        out = crossed._summarise(
            self._cells([("A", "focal", "same", "same"), ("B", "focal", "same", "same")])
        )
        assert out["distinct_responses_per_intent"]["focal"] == 1

    def test_varied_responses_report_as_varied(self):
        """The kill case. If neither collapses, the earlier finding was a three-image
        confound — a valid outcome the plan says to report as one."""
        out = crossed._summarise(
            self._cells([("A", "focal", "one", "one"), ("B", "focal", "two", "two")])
        )
        assert out["distinct_responses_per_intent"]["focal"] == 2

    def test_the_rewriter_collapse_is_counted_from_the_raw_line(self):
        """Two cells whose RAW lines differ and whose SHIPPED lines match is the collapse
        Phase 0 found, and it is invisible from the transcript alone."""
        out = crossed._summarise(
            self._cells([("A", "focal", "shipped", "the model said something else")])
        )
        assert out["cells_with_raw_capture"] == 1
        assert out["cells_where_the_rewriter_changed_the_line"] == 1

    def test_an_untouched_line_is_not_counted_as_a_collapse(self):
        out = crossed._summarise(self._cells([("A", "focal", "same", "same")]))
        assert out["cells_where_the_rewriter_changed_the_line"] == 0


class TestTheSummaryReadsTheTail:
    def test_it_reports_median_p90_p95_and_never_a_mean(self):
        s = summarise([1, 1, 1, 1, 1, 1, 1, 1, 1, 100])
        assert "mean" not in s
        assert s["median"] == 1
        assert s["p95"] == 100

    def test_an_empty_sample_reports_none_rather_than_zero(self):
        """"Nothing was measured" and "everything measured zero" are different facts, and a
        zero is the more flattering of the two."""
        s = summarise([])
        assert s["n"] == 0 and s["median"] is None

    def test_non_numeric_entries_are_dropped_rather_than_coerced(self):
        """A failed cell carries None where a timing should be. Coercing it to 0 would pull
        every percentile down and make a broken run look fast."""
        assert summarise([10, None, 20, "x"])["n"] == 2


class TestTheTriggerContract:
    def test_it_refuses_a_trial_it_does_not_know(self):
        """The run is DETACHED, so an unknown trial would otherwise start an instance,
        report 'started', and die on the box — the same failure mode `run_pipeline_audit`
        resolves folder names up front to avoid."""
        from harness.remote_mcp.ssh_runner import SSHError, trigger_trial

        with pytest.raises(SSHError, match="latency"):
            trigger_trial(None, "host", trial="nonsense", reps=1)

    def test_the_mcp_tools_exist_and_dry_run_without_a_box(self):
        """Board #11's actual ask: one invocation each, the way run_pipeline_audit is one."""
        from harness.remote_mcp import server

        assert server.run_latency_trial(reps=2, dry_run=True)["trial"] == "A3_latency"
        assert server.run_crossed_replay(reps=1, dry_run=True)["trial"] == "A4_crossed_replay"

    def test_reps_below_one_is_refused_before_the_box_boots(self):
        from harness.remote_mcp import server

        assert "error" in server.run_latency_trial(reps=0)


class TestTheToolsWorkTheWayTheMcpCallsThem:
    """THE TEST THAT WOULD HAVE CAUGHT IT, and the gap it closes.

    1104 harness tests passed and both dry runs resolved their grids correctly — because
    every one of them called the trial modules DIRECTLY, from a synchronous test. The MCP
    calls the tool bodies from inside its own running event loop, and the first version
    called `asyncio.run()` in the dry-run branch, which raises "cannot be called from a
    running event loop". Green in the suite, dead at the seam: the same class as the
    field-writer gap, one layer out.

    So these run the tools the way the server does — inside a live loop — rather than the
    way a test finds convenient.
    """

    @staticmethod
    def _in_a_running_loop(fn, **kwargs):
        """Call a SYNCHRONOUS tool body from inside a running event loop, which is exactly
        the context an MCP tool executes in."""

        async def _wrap():
            return fn(**kwargs)

        return asyncio.run(_wrap())

    def test_the_latency_dry_run_survives_a_running_loop(self):
        from harness.remote_mcp import server

        out = self._in_a_running_loop(server.run_latency_trial, reps=20, dry_run=True)
        assert "error" not in out, out
        assert out["trial"] == "A3_latency"
        assert out["planned_turns"] == 242

    def test_the_crossed_dry_run_survives_a_running_loop(self):
        from harness.remote_mcp import server

        out = self._in_a_running_loop(server.run_crossed_replay, reps=3, dry_run=True)
        assert "error" not in out, out
        assert out["planned_cells"] == 75

    def test_no_tool_body_in_the_mcp_server_calls_asyncio_run(self):
        """The general form, so the next tool cannot reintroduce it. An MCP tool body is
        already inside a loop; `asyncio.run` there is unreachable code by construction, and
        the failure only shows up through the server."""
        import ast
        from pathlib import Path

        from harness.remote_mcp import server as _server

        # PARSED, NOT GREPPED. The first version scanned raw text and tripped on the comment
        # explaining the bug — a test that fails on its own documentation teaches people to
        # delete the documentation. `ast` sees calls and never sees comments.
        tree = ast.parse(Path(_server.__file__).read_text(encoding="utf-8"))
        offenders = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "run"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "asyncio"
        ]
        assert not offenders, (
            f"asyncio.run() in an MCP tool body at line(s) {offenders} — the body already runs "
            "inside the server's loop, so it raises rather than returning"
        )

    def test_the_planners_are_synchronous(self):
        """The fix, pinned. A coroutine here is what forced the loop call in the first place."""
        import inspect

        from harness.trials import crossed as _crossed
        from harness.trials import latency as _latency

        assert not inspect.iscoroutinefunction(_latency.plan)
        assert not inspect.iscoroutinefunction(_crossed.plan)

    def test_the_planner_and_the_runner_agree_on_the_grid(self):
        """Two descriptions of one grid drift. The runner builds its doc FROM the planner, so
        a dry run and a real run cannot report different shapes."""
        from harness.trials import crossed as _crossed
        from harness.trials import latency as _latency

        assert _latency.plan(reps=20)["planned_turns"] == asyncio.run(
            _latency.run_latency_trial(reps=20, dry_run=True)
        )["planned_turns"]
        assert _crossed.plan(reps=3)["planned_cells"] == asyncio.run(
            _crossed.run_crossed_replay(reps=3, dry_run=True)
        )["planned_cells"]
