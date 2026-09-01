"""Short-lived, in-process preparation registry for Eura's first voice turn.

The live controller remains authoritative. Preparation only constructs the same
controller early and makes it available for one atomic adoption; it never starts
Hume, creates a sidecar, or marks a durable session boundary.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

PREPARE_TTL_SECONDS = float(os.getenv("EURA_VOICE_PREPARE_TTL_SEC", "90"))
PREPARE_MAX_ENTRIES = int(os.getenv("EURA_VOICE_PREPARE_MAX_ENTRIES", "100"))


@dataclass(slots=True)
class PreparedVoiceEntry:
    user_id: str
    controller: Any
    manifest: dict[str, str]
    created_at: float
    expires_at: float
    instance_id: str


class VoicePreparationRegistry:
    """Single-flight preparation with one-shot, bounded adoption."""

    def __init__(self, *, ttl_seconds: float = PREPARE_TTL_SECONDS, max_entries: int = PREPARE_MAX_ENTRIES):
        self.ttl_seconds = max(1.0, ttl_seconds)
        self.max_entries = max(1, max_entries)
        self.instance_id = os.getenv("RAILWAY_REPLICA_ID") or f"pid:{os.getpid()}"
        self._entries: OrderedDict[str, PreparedVoiceEntry] = OrderedDict()
        self._tasks: dict[str, asyncio.Task[PreparedVoiceEntry]] = {}
        self._lock = asyncio.Lock()

    def _evict_expired(self, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        for user_id, entry in list(self._entries.items()):
            if entry.expires_at <= current:
                self._entries.pop(user_id, None)

    async def prepare(
        self,
        user_id: str,
        builder: Callable[[], Awaitable[tuple[Any, dict[str, str]]]],
    ) -> tuple[PreparedVoiceEntry, str]:
        """Prepare once per user; concurrent callers share the same task."""
        async with self._lock:
            self._evict_expired()
            cached = self._entries.get(user_id)
            if cached is not None:
                self._entries.move_to_end(user_id)
                return cached, "cached"
            task = self._tasks.get(user_id)
            outcome = "joined" if task is not None else "started"
            if task is None:
                task = asyncio.create_task(self._build(user_id, builder))
                self._tasks[user_id] = task

        try:
            return await task, outcome
        finally:
            async with self._lock:
                if self._tasks.get(user_id) is task and task.done():
                    self._tasks.pop(user_id, None)

    async def _build(
        self,
        user_id: str,
        builder: Callable[[], Awaitable[tuple[Any, dict[str, str]]]],
    ) -> PreparedVoiceEntry:
        controller, manifest = await builder()
        required = ("tier1", "profile", "taste", "first_session")
        failed = [stage for stage in required if manifest.get(stage) != "success"]
        if failed:
            raise RuntimeError(f"required preparation stages failed: {','.join(failed)}")

        now = time.monotonic()
        entry = PreparedVoiceEntry(
            user_id=user_id,
            controller=controller,
            manifest=dict(manifest),
            created_at=now,
            expires_at=now + self.ttl_seconds,
            instance_id=self.instance_id,
        )
        async with self._lock:
            self._evict_expired(now)
            self._entries[user_id] = entry
            self._entries.move_to_end(user_id)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
        return entry

    async def consume(self, user_id: str, *, wait_seconds: float = 0.0) -> tuple[PreparedVoiceEntry | None, str]:
        """Atomically consume one entry, optionally awaiting a tiny in-flight remainder."""
        task: asyncio.Task[PreparedVoiceEntry] | None = None
        async with self._lock:
            self._evict_expired()
            entry = self._entries.pop(user_id, None)
            if entry is not None:
                return entry, "adopted"
            task = self._tasks.get(user_id)

        if task is None:
            return None, "miss"
        if wait_seconds <= 0:
            return None, "in_flight"
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=wait_seconds)
        except TimeoutError:
            return None, "in_flight_timeout"
        except Exception:
            return None, "rejected"
        async with self._lock:
            return self._entries.pop(user_id, None), "adopted_after_wait"

    async def invalidate(self, user_id: str, *, reason: str) -> bool:
        """Discard stale preparation; a live controller is managed elsewhere."""
        async with self._lock:
            removed = self._entries.pop(user_id, None) is not None
            task = self._tasks.pop(user_id, None)
            if task is not None and not task.done():
                task.cancel()
                removed = True
        if removed:
            logger.info("[VOICE_PREPARE] invalidated user=%s reason=%s", user_id, reason)
        return removed

    async def cancel_all(self) -> None:
        async with self._lock:
            tasks = list(self._tasks.values())
            self._tasks.clear()
            self._entries.clear()
        for task in tasks:
            if not task.done():
                task.cancel()

    def snapshot(self) -> dict[str, int | str]:
        self._evict_expired()
        return {
            "instance_id": self.instance_id,
            "entries": len(self._entries),
            "tasks": len(self._tasks),
        }


registry = VoicePreparationRegistry()
