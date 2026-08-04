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


# ---------------------------------------------------------------------------
# R3 Pass F (N4) — resolve_taste_tags: a door onto the SHIPPED resolution for a
# user the session-count gate can never reach.
# ---------------------------------------------------------------------------


def _tag_server(monkeypatch, *, identity, after=None, count=0, review=None):
    """Wire eura_mcp.server's DB + pool to fakes. Returns the calls list."""
    from eura_mcp import server

    calls: list[str] = []
    state = {"identity": identity}

    class FakeDb:
        def get_taste_identity(self, _uuid):
            return state["identity"]

        def count_distilled_sessions(self, _uuid):
            return count

    class FakeController:
        async def _review_taste_identity(self, *, user_id, session_count):
            calls.append(f"review:{session_count}")
            if after is not None:
                state["identity"] = after
            return review

    monkeypatch.setattr(server, "_db", FakeDb())
    monkeypatch.setattr(server, "_send_pool", lambda: type("P", (), {"get": lambda *_: FakeController()})())
    monkeypatch.setattr(server, "slug_to_uuid", lambda s: f"uuid-{s}")
    return server, calls


async def test_resolve_taste_tags_runs_the_review_path_and_reports_the_tags(monkeypatch):
    """The contract CD asked for: after calling it, the identity carries resolved_taste_tags.

    It goes through `_review_taste_identity` — the SHIPPED resolver — rather than a new one,
    because the point of N4 is to measure what production says, not what a second implementation
    would say."""
    seeded = {"synthesized_anchor": "refined casual, quality-first", "resolved_taste_tags": None}
    resolved = {
        "synthesized_anchor": "refined casual, quality-first",
        "resolved_taste_tags": ["classic"],
        "tag_confidence": 0.6,
    }
    server, calls = _tag_server(monkeypatch, identity=seeded, after=resolved, count=7)

    out = await server.resolve_taste_tags("richard")
    assert calls == ["review:7"], "must call the shipped review path, once"
    assert out["ran"] is True and out["resolved_taste_tags"] == ["classic"]
    assert out["tag_confidence"] == 0.6
    assert out["anchor_unchanged"] is True, "the authored taste string is pinned and must survive"


async def test_resolving_to_no_tag_is_a_measurement_not_a_failure(monkeypatch):
    """An empty resolution is the correct answer when the evidence supports none — P-D1's own
    rule ("a wrong tag is worse than none"). It must be reported as HAVING RUN, or kai's correct
    empty would be indistinguishable from the gate never firing."""
    seeded = {"synthesized_anchor": "techwear, dark futuristic", "resolved_taste_tags": None}
    empty = {"synthesized_anchor": "techwear, dark futuristic", "resolved_taste_tags": [], "tag_confidence": 0.0}
    server, _ = _tag_server(monkeypatch, identity=seeded, after=empty, count=7)

    out = await server.resolve_taste_tags("kai")
    assert out["ran"] is True
    assert out["resolved_taste_tags"] == []
    assert "no tag" in out["reason"]


async def test_no_signal_is_reported_distinctly_from_resolving_to_nothing(monkeypatch):
    """THE DISTINCTION THIS TOOL EXISTS TO MAKE LEGIBLE. `_review_taste_identity` returns early
    without resolving when there is no distilled session since the identity was set — resolution
    infers from EVIDENCE, and a seeded persona with no sessions has none. That must not read as
    "resolved to nothing", or N4 would record a null as a measured empty."""
    seeded = {"synthesized_anchor": "streetwear, baggy fits", "resolved_taste_tags": None}
    server, calls = _tag_server(monkeypatch, identity=seeded, after=None, count=0)

    out = await server.resolve_taste_tags("dev")
    assert calls == ["review:0"]
    assert out["ran"] is False
    assert out["resolved_taste_tags"] is None
    assert "end_session" in out["reason"], "tell the caller how to make it resolvable"


async def test_a_user_with_no_identity_is_refused_before_the_review_runs(monkeypatch):
    """No anchor means nothing to re-resolve. `_review_taste_identity` would log-and-skip anyway;
    refusing here makes the reason explicit instead of silent."""
    server, calls = _tag_server(monkeypatch, identity={"synthesized_anchor": "  "}, count=4)
    out = await server.resolve_taste_tags("blank")
    assert out["ran"] is False and calls == []
    assert "no formed taste identity" in out["reason"]


async def test_the_door_never_raises_into_the_client(monkeypatch):
    """A harness tool that throws kills the MCP call rather than reporting; every other tool in
    this server returns its failure as data."""
    from eura_mcp import server

    class Boom:
        def get_taste_identity(self, _uuid):
            raise RuntimeError("db down")

    monkeypatch.setattr(server, "_db", Boom())
    monkeypatch.setattr(server, "_send_pool", lambda: type("P", (), {"get": lambda *_: None})())
    monkeypatch.setattr(server, "slug_to_uuid", lambda s: s)
    out = await server.resolve_taste_tags("x")
    assert out["ran"] is False and "db down" in out["reason"]
