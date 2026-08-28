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


class TestTheSeamsThatKilledTheFirstRun:
    """trial-latency-21b7b545 ran 80 turns, produced a full checkpoint file, and measured
    NOTHING: every rep came back "has no taste_identity". 1109 tests were green. Each test
    here crosses a seam none of them did."""

    def test_an_unknown_persona_is_refused_at_construction(self):
        """`persona="jordan"` is not in the roster. `reset` refused the slug, the seed never
        ran, and the trial carried on against a taste-less user for 25 minutes. Refusing here
        turns 80 dead measurements into one immediate error."""
        from harness.trials.common import TrialSession

        with pytest.raises(ValueError, match="unknown persona"):
            TrialSession("jordan")

    def test_the_default_persona_is_actually_in_the_roster(self):
        """The specific bug. Every default was 'jordan' and none of them was a real id."""
        from harness.pipeline_audit import personas as roster
        from harness.trials import crossed, latency
        from harness.trials.run import main  # noqa: F401 — import proves the module loads

        import inspect

        for fn in (latency.run_latency_trial, crossed.run_crossed_replay, latency.plan, crossed.plan):
            default = inspect.signature(fn).parameters["persona"].default
            assert default in roster.PERSONAS, f"{fn.__name__} defaults to {default!r}"

    def test_the_mcp_tools_default_to_a_real_persona_too(self):
        """The tool signature is what CD calls, and it carried the same dead default."""
        import inspect

        from harness.pipeline_audit import personas as roster
        from harness.remote_mcp import server

        for tool in (server.run_latency_trial, server.run_crossed_replay):
            assert inspect.signature(tool).parameters["persona"].default in roster.PERSONAS

    def test_the_user_id_comes_from_the_roster_not_from_a_prefix(self):
        """`seed_kwargs` seeds under the roster's own user_id. Composing a different one
        seeds one user and talks to another — the slug-vs-identity mistake
        `pipeline_audit.run` reads `resolved_uuid` to avoid."""
        from harness.pipeline_audit import personas as roster
        from harness.trials.common import TrialSession

        s = TrialSession("test_audit_jordan")
        assert s.user_id == roster.seed_kwargs("test_audit_jordan")["user_id"]

    def test_a_failed_seed_aborts_rather_than_measuring(self):
        """THE ONE THAT MATTERS MOST. A swallowed seed failure is how a run that measured
        nothing produced a full checkpoint file and looked like a run — the exact thing
        `pipeline_audit.run` refuses an empty photo pool to prevent."""
        from harness.pipeline_audit.mcp_pipeline import MCPToolError
        from harness.trials.common import TrialSession

        s = TrialSession("test_audit_jordan")

        class _Boom:
            async def reset(self, _):
                return {}

            async def set_profile(self, **_):
                raise MCPToolError("set_profile", "no")

        s.profile = _Boom()
        with pytest.raises(RuntimeError, match="taste-less"):
            asyncio.run(s.reset())

    def test_a_failed_reset_does_not_abort(self):
        """A fresh user has nothing to clear. Aborting on that would make the first run
        against any new persona impossible."""
        from harness.pipeline_audit.mcp_pipeline import MCPToolError
        from harness.trials.common import TrialSession

        s = TrialSession("test_audit_jordan")
        seeded = []

        class _FreshUser:
            async def reset(self, _):
                raise MCPToolError("reset", "no such user")

            async def set_profile(self, **kw):
                seeded.append(kw)
                return {}

        s.profile = _FreshUser()
        asyncio.run(s.reset())
        assert seeded, "a non-fatal reset failure stopped the seed"


class TestBothBusyImplementationsKnowTheTrials:
    """`ec2_status` reported busy=false and orchestrator_procs=0 for the entire 25 minutes
    trial-latency-21b7b545 was alive. There are TWO busy implementations —
    `auto_shutdown.BUSY_PATTERNS` on the box, and the pgrep probe in `ssh_runner` that
    `ec2_status` and `stop_ec2` read — and registering with one is not registering.

    A3 survived on keep_up=True. A4 is specified keep_up=False and would have been stopped
    mid-run."""

    def test_the_watchdog_knows_the_trials(self):
        from harness import auto_shutdown

        assert any("trials" in p for p in auto_shutdown.BUSY_PATTERNS)

    def test_the_remote_probe_knows_the_trials(self):
        from pathlib import Path

        from harness.remote_mcp import ssh_runner as sr

        src = Path(sr.__file__).read_text(encoding="utf-8")
        probe = src[src.index("def run_status") : src.index("def trigger_trial")]
        assert "harness\\.trials\\.run" in probe or "trials" in probe

    def test_busy_counts_the_trial_processes(self):
        """The arithmetic, not just the pattern. `busy` is what stop_ec2 gates on, and a
        pattern that is probed but not summed is a pattern that changes nothing."""
        import inspect

        from harness.remote_mcp import ssh_runner as sr

        src = inspect.getsource(sr.run_status)
        busy_line = next(ln for ln in src.splitlines() if '"busy"' in ln)
        assert "trial_procs" in busy_line, busy_line


class TestTeardownCannotKillAFinishedRun:
    """The crash that ended trial-latency-21b7b545: `aclose()` raised a cancel-scope error
    and the CancelledError that followed escaped `except Exception`, because CancelledError
    derives from BaseException. The guard that was supposed to make teardown harmless caught
    the RuntimeError and let the cancellation through."""

    def _session(self, exc):
        from harness.trials.common import TrialSession

        s = TrialSession("test_audit_jordan")

        class _Boom:
            async def close(self):
                raise exc

        s.board = s.profile = s.eura = _Boom()
        return s

    def test_a_cancelled_error_in_teardown_is_contained(self):
        s = self._session(asyncio.CancelledError())
        asyncio.run(s.close())  # must not raise

    def test_a_cancel_scope_runtime_error_is_contained(self):
        s = self._session(
            RuntimeError("Attempted to exit cancel scope in a different task than it was entered in")
        )
        asyncio.run(s.close())

    def test_every_client_is_closed_even_when_the_first_one_throws(self):
        """One guard each, not one around the loop — a stack that cannot unwind must cost its
        own client and not the two after it."""
        from harness.trials.common import TrialSession

        s = TrialSession("test_audit_jordan")
        closed = []

        class _Client:
            def __init__(self, name, boom=False):
                self.name, self.boom = name, boom

            async def close(self):
                closed.append(self.name)
                if self.boom:
                    raise asyncio.CancelledError()

        s.board = _Client("board", boom=True)
        s.profile = _Client("profile")
        s.eura = _Client("eura")
        asyncio.run(s.close())
        assert closed == ["board", "profile", "eura"]


class TestAFailingRunStopsInsteadOfFillingAFile:
    """Run 1's other lesson. Degrading a cell is right; degrading eighty in a row is a broken
    run pretending to be a measured one, and it burned 25 minutes to say nothing."""

    def _session(self):
        from harness.trials.common import TrialSession

        return TrialSession("test_audit_jordan")

    def test_a_transport_error_degrades_the_cell_rather_than_the_run(self):
        """The single-cell verification fire died on `McpError: Connection closed` — a
        TRANSPORT failure, not a tool error — which walked past an MCPToolError-only guard
        and killed the trial on rep 1, before the first checkpoint had been written."""
        from harness.trials.common import TrialSession

        s = self._session()

        class _Dead:
            async def send_message(self, *a, **k):
                raise RuntimeError("Connection closed")

        s.eura = _Dead()
        cell = asyncio.run(s.say("hi"))
        assert cell["_failed"] is True
        assert "Connection closed" in cell["error"]

    def test_a_cancellation_still_cancels(self):
        """CancelledError derives from BaseException and must NOT be swallowed here — a
        genuine cancellation has to cancel."""
        s = self._session()

        class _Cancelled:
            async def send_message(self, *a, **k):
                raise asyncio.CancelledError()

        s.eura = _Cancelled()
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(s.say("hi"))

    def test_consecutive_failures_trip_the_breaker(self):
        from harness.trials.common import FAILURE_LIMIT, check_not_dead

        s = self._session()
        s.consecutive_failures = FAILURE_LIMIT
        with pytest.raises(RuntimeError, match="back-to-back"):
            check_not_dead(s)

    def test_a_success_resets_the_counter(self):
        """A blip must not accumulate across a healthy run — five scattered failures over
        eighty reps is a flaky network, not a broken configuration."""
        s = self._session()
        s.consecutive_failures = 3

        class _Fine:
            async def send_message(self, *a, **k):
                return {"response": "ok"}

        s.eura = _Fine()
        asyncio.run(s.say("hi"))
        assert s.consecutive_failures == 0

    def test_both_trials_check_the_breaker(self):
        """A breaker nothing calls is the dead field one layer up."""
        import inspect

        from harness.trials import crossed, latency

        assert "check_not_dead" in inspect.getsource(latency.run_latency_trial)
        assert "check_not_dead" in inspect.getsource(crossed.run_crossed_replay)


class TestTheDryRunProvesTheFix:
    """Board #17. The dry run reported `persona` and nothing else, so one that would seed
    correctly and one that would not looked identical — the failure the seed abort had just
    fixed one level down, reappearing one level up. CD could not tell a fixed server from a
    stale one by reading it, and was right not to fire on that."""

    def _dry(self, **kw):
        from harness.remote_mcp import server

        return server.run_latency_trial(reps=20, dry_run=True, **kw)

    def test_it_shows_the_resolved_user_id(self):
        out = self._dry()
        assert out["resolved_user_id"] == "test_audit_jordan"

    def test_it_says_whether_the_persona_is_in_the_roster(self):
        assert self._dry()["persona_in_roster"] is True

    def test_it_says_whether_the_seed_would_run(self):
        assert self._dry()["would_seed"] is True

    def test_a_stale_persona_is_visibly_different(self):
        """THE WHOLE POINT. The broken configuration must not read like the fixed one."""
        broken = self._dry(persona="jordan")
        assert broken["persona_in_roster"] is False
        assert broken["resolved_user_id"] is None
        assert broken["would_seed"] is False
        assert "has no taste_identity" in broken["identity_note"]

    def test_the_dry_run_describes_a_bad_config_rather_than_dying_on_it(self):
        """`TrialSession.__init__` refuses to RUN an unknown persona. The dry run's job is to
        describe one — throwing here would leave the caller with a traceback instead of an
        answer."""
        assert "error" not in self._dry(persona="jordan")

    def test_the_crossed_dry_run_carries_identity_too(self):
        from harness.remote_mcp import server

        assert server.run_crossed_replay(reps=3, dry_run=True)["resolved_user_id"]


class TestTheCachePairIsRecorded:
    """CD's hypothesis for the cold-warm coaching spread, made falsifiable. The numbers were
    computed on every coaching call for months and never left the process."""

    def test_the_snapshot_forwards_them(self):
        """Backend-side, so the path is added the way test_photo_harness does rather than by
        inventing a second mechanism. Skipped where the backend is not importable, because
        the harness deliberately does not depend on it."""
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
        pytest.importorskip("eura_mcp.diagnostics", reason="needs the backend on the path")
        from eura_mcp.diagnostics import rewrite_snapshot

        snap = rewrite_snapshot()
        assert "llm_cache_read" in snap
        assert "llm_cache_write" in snap

    def test_the_summary_reports_them(self):
        from harness.trials.latency import _summarise_cells

        cells = {"cold_short": [{"rewrite": {"llm_cache_read": 0, "llm_cache_write": 10509}}]}
        out = _summarise_cells(cells)["cold_short"]
        assert out["cache_write"]["median"] == 10509
        assert out["cache_read"]["median"] == 0

    def test_a_missing_cache_reads_none_rather_than_zero(self):
        """"This call had no cache" and "the cache was cold" are different facts, and
        averaging the first as zero drags the second's median toward a number nobody paid."""
        from harness.trials.latency import _summarise_cells

        out = _summarise_cells({"c": [{"rewrite": {}}]})["c"]
        assert out["cache_read"]["n"] == 0


class TestUploadingAndBeingFindableAreDifferentProperties:
    """Board #20. A3 uploaded successfully and was unretrievable by every discovery path CD
    had: `get_audit_report` matches `audit_*.html` and `run_*.json`, and the trials wrote
    `latency_trial_<epoch>.json`. The acceptance test is not that the file uploads — it is
    that the run_id returned in the START payload can be handed to a read tool."""

    def test_the_start_payload_names_the_file_it_will_write(self):
        """The two halves used to pick names independently, so nothing could join them: the
        trigger minted a run_id and the box-side runner minted an epoch."""
        import inspect

        from harness.remote_mcp import ssh_runner as sr

        src = inspect.getsource(sr.trigger_trial)
        assert "report_filename" in src
        assert "--run-id" in src, "the run_id never reaches the box"

    def test_the_runner_accepts_the_run_id(self):
        import inspect

        from harness.trials import crossed, latency

        for fn in (latency.run_latency_trial, crossed.run_crossed_replay):
            assert "run_id" in inspect.signature(fn).parameters

    def test_the_start_payload_names_the_read_tool(self):
        """CD was left with a Drive file id and no way to ask for it by name. The payload now
        says which tool to call."""
        import inspect

        from harness.remote_mcp import ssh_runner as sr

        assert "get_trial_report" in inspect.getsource(sr.trigger_trial)

    def test_the_read_tool_exists_and_reports_errors_in_band(self):
        from harness.remote_mcp import server

        assert hasattr(server, "get_trial_report")
        out = server.get_trial_report(run_id="trial-latency-does-not-exist")
        assert "error" in out


class TestAnAbortKeepsWhatItMeasured:
    """A4 run trial-crossed-653bf0ee had 49 of 75 cells — three complete images, enough to
    answer the templating and intent-loss question — and the breaker raised past the upload,
    so none of it reached Drive. The breaker was right to fire; the design was wrong to lose
    the evidence."""

    def test_both_trials_rescue_their_partial(self):
        import inspect

        from harness.trials import crossed, latency

        for fn in (latency.run_latency_trial, crossed.run_crossed_replay):
            src = inspect.getsource(fn)
            assert "except BaseException" in src, f"{fn.__name__} loses its partial on abort"
            assert "aborted" in src
            assert "raise" in src, f"{fn.__name__} swallows the failure it rescued from"

    def test_the_cell_counter_handles_both_run_shapes(self):
        from harness.trials.common import _cell_count

        assert _cell_count({"cells": [1, 2, 3]}) == 3
        assert _cell_count({"cells": {"a": [1, 2], "b": [3]}}) == 3
        assert _cell_count({}) == 0


class TestTheImagesAreVerifiedBeforeTheBoxBoots:
    """Two of A4's five images did not exist in the pool. The run completed three images, hit
    four straight "no image named ..." failures on the fourth, and the breaker aborted it 24
    minutes in. The same question is answerable from a laptop in two seconds."""

    def test_the_dry_run_reports_image_verification(self):
        from harness.remote_mcp import server

        v = server.run_crossed_replay(reps=3, dry_run=True)["images_verified"]
        assert "checked" in v and "missing" in v

    def test_a_missing_image_is_named_rather_than_discovered_at_runtime(self):
        from harness.trials.common import verify_images

        out = verify_images(["definitely_not_a_real_photo_xyz"], "Eura Visual QA (pipeline)")
        if not out["checked"]:
            pytest.skip("no Drive credentials on this machine")
        assert out["missing"] == ["definitely_not_a_real_photo_xyz"]
        assert "five in a row stops the trial" in out["note"]

    def test_unreachable_drive_reports_unchecked_rather_than_ok(self):
        """Saying "unchecked" is honest where saying "ok" would not be."""
        from harness.trials.common import verify_images

        out = verify_images(["x"], "a folder that does not exist at all")
        assert out["checked"] is False or out["missing"] == ["x"]


class TestTheReasonerBreakdownIsLabelledCorrectly:
    """Board #19's decision-relevant question. `compute_verdict_from_photo` returns
    a_ms = perception (THREAD B) and b_ms = verdict (THE READ); my first summary called a_ms
    "read_ms" and CD read the swapped labels."""

    def test_a_ms_is_reported_as_thread_b(self):
        from harness.trials.latency import _summarise_cells

        cells = {"c": [{"a_ms": 3254, "b_ms": 2864, "reasoner_ms": 6596, "verdict": {}}]}
        out = _summarise_cells(cells)["c"]
        assert out["thread_b_ms"]["median"] == 3254
        assert out["read_ms"]["median"] == 2864

    def test_taste_is_reported_from_the_artifacts_own_phase_runs(self):
        """The cost graph, not a second timer — two measurements of one call disagree."""
        from harness.trials.latency import _summarise_cells

        cells = {
            "c": [
                {
                    "a_ms": 3254,
                    "b_ms": 2864,
                    "reasoner_ms": 6596,
                    "verdict": {"phase_runs": [{"phase": "fit", "latency_ms": 2776}]},
                }
            ]
        }
        out = _summarise_cells(cells)["c"]
        assert out["taste_ms"]["median"] == 2776
        # max(3254, 2864) + 2776 = 6030; reasoner 6596 leaves 566 unattributed.
        assert out["reasoner_unattributed_ms"]["median"] == 566
