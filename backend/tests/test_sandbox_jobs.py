"""Sandbox MCP async-job registry (CD #301/#302) — offline, deterministic."""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sandbox_mcp.jobs import JobRegistry


def _wait(reg: JobRegistry, job_id: str, timeout: float = 5.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        job = reg.get(job_id)
        if job["status"] != "building":
            return job
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} never finished")


def test_job_completes_with_result():
    reg = JobRegistry()
    job_id = reg.kickoff("test_sim_x", lambda: {"ok": 42})
    assert reg.get(job_id)["status"] in ("building", "complete")  # returned instantly
    done = _wait(reg, job_id)
    assert done["status"] == "complete" and done["result"] == {"ok": 42}


def test_job_failure_is_captured_not_raised():
    reg = JobRegistry()

    def boom():
        raise RuntimeError("nope")

    done = _wait(reg, reg.kickoff("test_sim_x", boom))
    assert done["status"] == "failed" and "nope" in done["error"] and "RuntimeError" in done["error"]


def test_unknown_job_id_is_clean_status():
    reg = JobRegistry()
    job = reg.get("test_sim_x:deadbeef")
    assert job["status"] == "unknown" and "re-trigger" in job["error"]


def test_on_success_runs_and_a_hook_error_does_not_fail_the_job():
    reg = JobRegistry()
    seen = {"n": 0}

    def hook(_result):
        seen["n"] += 1
        raise ValueError("swallowed")

    done = _wait(reg, reg.kickoff("test_sim_x", lambda: "r", on_success=hook))
    assert done["status"] == "complete"  # the hook raised, but the job still succeeded
    assert seen["n"] == 1


def test_finished_jobs_evicted_after_ttl():
    reg = JobRegistry(ttl_seconds=0.0)  # any finished job is immediately stale
    old = reg.kickoff("test_sim_x", lambda: "r")
    _wait(reg, old)
    time.sleep(0.02)
    reg.kickoff("test_sim_y", lambda: "r2")  # kickoff runs the eviction sweep
    assert reg.get(old)["status"] == "unknown"  # the stale finished job was evicted


def test_concurrent_same_user_build_is_deduped():
    # two regens for one user at once would corrupt that user's Mart/state — kickoff DEDUPS: while a
    # build is in flight for a key, a second kickoff returns the SAME job_id (caller keeps polling).
    import threading as _t

    reg = JobRegistry()
    gate = _t.Event()

    def blocking_work():
        gate.wait(2.0)  # stay in-flight until released
        return "done"

    first = reg.kickoff("test_sim_x", blocking_work)
    second = reg.kickoff("test_sim_x", lambda: "should-not-run")  # same user, still building
    assert second == first  # deduped to the in-flight job
    gate.set()
    done = _wait(reg, first)
    assert done["status"] == "complete" and done["result"] == "done"
    # once finished, the user is free for a new build (distinct id)
    third = reg.kickoff("test_sim_x", lambda: "next")
    assert third != first
