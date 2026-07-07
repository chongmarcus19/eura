"""In-memory async-job registry for the sandbox MCP (CD #301/#302).

`sandbox_feed` (regen) and `sandbox_view` (bake_images) do work that can exceed the MCP 4-minute
protocol ceiling. Rather than chunk, they KICK OFF the build in a background thread and return a
`job_id` immediately; a matching `*_status` tool polls this registry until the job is done.

No persistence: a server restart drops in-flight jobs and the caller re-triggers (the poll returns
`unknown`). The registry is thread-safe — the poll runs on the event loop while the worker thread
mutates the same dict.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any


class JobRegistry:
    """A tiny thread-safe map of job_id -> {status, result|error, ts}. `kickoff` runs a blocking
    `work` callable in a daemon thread (the callable does its own asyncio.run for async work — same
    pattern the CLI uses), so the MCP tool returns instantly and the event loop never blocks."""

    def __init__(self, ttl_seconds: float = 1800.0) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._inflight: dict[str, str] = {}  # key (user) -> the currently-building job_id
        self._lock = threading.Lock()
        self._ttl = ttl_seconds

    def kickoff(self, key: str, work: Callable[[], Any], *, on_success: Callable[[Any], None] | None = None) -> str:
        """Start `work()` in a background daemon thread; return a job_id immediately. On completion
        the result (or error) lands in the registry. `on_success(result)` runs in the worker thread
        after success (e.g. flush the frozen cache) and never fails the job.

        DEDUP per `key` (the user): if a build is already in flight for this user, return that job_id
        instead of starting a second concurrent build — two regens mutating one user's Mart + state
        store at once would corrupt the ledger. The caller just keeps polling the same job."""
        job_id = f"{key}:{uuid.uuid4().hex[:8]}"
        with self._lock:
            self._evict_locked()
            existing = self._inflight.get(key)
            if existing and self._jobs.get(existing, {}).get("status") == "building":
                return existing
            self._jobs[job_id] = {"status": "building", "ts": time.time()}
            self._inflight[key] = job_id

        def _run() -> None:
            try:
                result = work()
                if on_success is not None:
                    with contextlib.suppress(Exception):  # a post-success hook must not fail the job
                        on_success(result)
                self._set(job_id, status="complete", result=result)
            except Exception as e:  # any build failure becomes a reportable job status, never a crash
                self._set(job_id, status="failed", error=f"{type(e).__name__}: {e}")
            finally:
                with self._lock:
                    if self._inflight.get(key) == job_id:  # this user is free for a new build
                        self._inflight.pop(key, None)

        threading.Thread(target=_run, name=f"sandbox-job-{job_id}", daemon=True).start()
        return job_id

    def get(self, job_id: str) -> dict[str, Any]:
        """The job's current state. An unknown id (bad id, or the server restarted mid-build) is a
        clean `unknown` status telling the caller to re-trigger — never an error."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return {"status": "unknown", "error": f"no job {job_id!r} (server may have restarted — re-trigger)"}
            return dict(job)

    def _set(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(fields)
                job["ts"] = time.time()

    def _evict_locked(self) -> None:
        """Drop finished jobs older than the TTL so the dict stays bounded. Building jobs are never
        evicted (they'd lose an in-flight result). Caller holds the lock."""
        cutoff = time.time() - self._ttl
        stale = [jid for jid, v in self._jobs.items() if v.get("status") != "building" and v.get("ts", 0.0) < cutoff]
        for jid in stale:
            self._jobs.pop(jid, None)
