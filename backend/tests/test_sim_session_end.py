"""Session-end distillation reachable in the coaching SIM (board #27 divergence #3 / #31 item 9).

Prod distills a coaching session on sidecar close (hume.py _finalize_session_end); the sim never
did, so distilled_sessions never grew and state_diff.sessions_added was always 0. The fix adds an
`end_fn` seam fired at the arc's drop boundary (Sandbox.feed regen) and an eura_mcp.end_session tool
that distills (on_session_end_async) then EVICTS the pooled controller so the next session gets a
fresh session_id and its own distilled row.

These are mechanical seam tests (no LLM): they prove feed() fires end_fn at exactly the session
boundaries, and that end_session distills-then-evicts. The end-to-end distillation write itself is
covered by tests/test_session_end.py + tests/knowledge_layer/test_b3_memory_write.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from sim_fakes import make_offline_sandbox


async def test_feed_fires_end_fn_only_at_drop_boundaries(tmp_path):
    """A drop ends a coaching session: feed() must call end_fn on the first build and every
    regen drop, but NOT on a regen=False reopen (no boundary)."""
    sb, _closet, _reader, _store = make_offline_sandbox(tmp_path)
    calls: list[str] = []

    async def fake_end(slug: str) -> dict:
        calls.append(slug)
        return {"distilled": True}

    sb.end_fn = fake_end

    await sb.feed("test_sim_demo")  # first build -> boundary
    assert calls == ["test_sim_demo"]

    await sb.feed("test_sim_demo", regen=False)  # reopen -> NO boundary
    assert calls == ["test_sim_demo"]

    await sb.feed("test_sim_demo")  # regen drop -> boundary again
    assert calls == ["test_sim_demo", "test_sim_demo"]


async def test_feed_without_end_fn_is_unchanged(tmp_path):
    """Offline sandboxes wire no end_fn — the boundary hook is skipped, behavior is unchanged."""
    sb, _closet, _reader, _store = make_offline_sandbox(tmp_path)
    assert sb.end_fn is None
    f = await sb.feed("test_sim_demo")  # must not raise
    assert f["regenerated"] is True


async def test_end_session_distills_then_evicts(monkeypatch):
    """eura_mcp.end_session must await on_session_end_async on the live controller, then invalidate
    the pool (the load-bearing eviction that rotates session_id so sessions_added accumulates)."""
    from eura_mcp import server

    order: list[str] = []

    class FakeController:
        async def on_session_end_async(self):
            order.append("distill")

    class FakePool:
        def __init__(self, ctrl):
            self.ctrl = ctrl

        def peek(self, _uuid):
            return self.ctrl

        def invalidate(self, _uuid):
            order.append("evict")
            self.ctrl = None
            return 1

    pool = FakePool(FakeController())
    monkeypatch.setattr(server, "_send_pool", lambda: pool)
    monkeypatch.setattr(server, "slug_to_uuid", lambda s: f"uuid-{s}")

    res = await server.end_session("test_sim_demo")
    assert res == {"distilled": True}
    # distill BEFORE evict — evicting first would drop the controller we need to distill.
    assert order == ["distill", "evict"]


async def test_end_session_noop_when_no_controller(monkeypatch):
    """No live session -> end_session does not create one; it reports a no-op."""
    from eura_mcp import server

    class EmptyPool:
        def peek(self, _uuid):
            return None

        def invalidate(self, _uuid):
            raise AssertionError("must not evict when nothing was distilled")

    monkeypatch.setattr(server, "_send_pool", EmptyPool)
    monkeypatch.setattr(server, "slug_to_uuid", lambda s: f"uuid-{s}")

    res = await server.end_session("test_sim_demo")
    assert res["distilled"] is False


# Tests are async; run them under asyncio without requiring a global pytest-asyncio mode.
pytestmark = pytest.mark.asyncio
