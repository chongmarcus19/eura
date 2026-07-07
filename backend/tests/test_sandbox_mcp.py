"""Sandbox MCP — exhaustive tool coverage (CD #294), fully offline.

The nine tools are thin wrappers over the `Sandbox` driver; here we drive the WHOLE persistent
loop THROUGH the MCP tool functions against an injected offline sandbox (real Sandbox + fakes), so
the wrapper layer — arg shaping, error handling, folder sourcing, frozen flush, and the end-to-end
create -> show -> coach -> feed -> react -> feed -> delta -> snapshot -> reset lifecycle — is all
exercised without torch, a DB, or network.

Run:  cd backend && pytest tests/test_sandbox_mcp.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from sim_fakes import make_offline_sandbox, photo_bytes

from sandbox_mcp import server as s


@pytest.fixture
def sandbox(tmp_path):
    """Inject a real offline Sandbox as the server's active instance (tests never build live)."""
    sb, closet, reader, store = make_offline_sandbox(tmp_path / "state")
    prev = s._sandbox_instance
    s._sandbox_instance = sb
    try:
        yield sb, closet, reader, store, tmp_path
    finally:
        s._sandbox_instance = prev


def _photo_folder(tmp_path, name="white_sneakers.jpg"):
    folder = tmp_path / "frames"
    folder.mkdir(exist_ok=True)
    (folder / name).write_bytes(
        photo_bytes(
            [
                {
                    "category": "footwear",
                    "color": "white",
                    "subcategory": "sneakers",
                    "description": "white leather sneakers",
                    "embedding": [0.1] * 8,
                }
            ]
        )
    )
    return str(folder)


# --------------------------------------------------------------------------- #
# registration + individual tools                                             #
# --------------------------------------------------------------------------- #
def test_all_tools_registered():
    names = {t.name for t in asyncio.run(s.mcp.list_tools())}
    assert names >= {
        "sandbox_create",
        "sandbox_show",
        "sandbox_coach",
        "sandbox_feed",
        "sandbox_react",
        "sandbox_delta",
        "sandbox_snapshot",
        "sandbox_reset",
        "sandbox_list",
    }


def test_create_tool_raw_and_persona(sandbox):
    out = s.sandbox_create("test_sim_demo", taste_identity={"synthesized_anchor": "rugged"}, owns=["denim jacket"])
    assert out["status"] == "created"
    # persona preset — the caller's user_id wins over the roster slug
    out2 = s.sandbox_create("test_sim_marcus_run", persona_id="marcus")
    assert out2["status"] == "created" and out2["slug"] == "test_sim_marcus_run"


def test_show_tool_sources_folder_and_captures(sandbox):
    _sb, _c, _r, _store, tmp_path = sandbox
    s.sandbox_create("test_sim_demo")
    folder = _photo_folder(tmp_path)
    out = asyncio.run(s.sandbox_show("test_sim_demo", folder))
    assert out["captured"] == 1 and out["summary"]["inserted"] == 1


def test_show_tool_empty_folder_warns(sandbox):
    _sb, _c, _r, _store, tmp_path = sandbox
    s.sandbox_create("test_sim_demo")
    empty = tmp_path / "empty"
    empty.mkdir()
    out = asyncio.run(s.sandbox_show("test_sim_demo", str(empty)))
    assert out["captured"] == 0 and "warning" in out


def test_coach_tool(sandbox):
    s.sandbox_create("test_sim_demo")
    # wait='sync' forces the blocking turn (coach defaults to async-kickoff now)
    out = asyncio.run(s.sandbox_coach("test_sim_demo", "heading to dinner, what works?", wait="sync"))
    assert out.get("intent") == "coaching"


def test_coach_async_kickoff_lifecycle(sandbox):
    import time

    s.sandbox_create("test_sim_demo")
    # default wait='auto' -> kicks off in the background (the cold controller can exceed the 4-min ceiling)
    kicked = asyncio.run(s.sandbox_coach("test_sim_demo", "heading to dinner, what works?"))
    assert kicked["status"] == "building" and "job_id" in kicked and kicked["poll"] == "sandbox_coach_status"
    job_id = kicked["job_id"]
    for _ in range(100):
        status = s.sandbox_coach_status("test_sim_demo", job_id)
        if status["status"] != "building":
            break
        time.sleep(0.02)
    assert status["status"] == "complete" and status.get("intent") == "coaching"
    # the turn was persisted to coaching_history (so the arc report can show it)
    payload = s._sandbox().state_store.load("test_sim_demo")
    assert len(payload["meta"]["coaching_history"]) == 1
    # unknown job id -> a clean 'unknown', never an error
    assert s.sandbox_coach_status("test_sim_demo", "coach:test_sim_demo:bogus")["status"] == "unknown"


def test_feed_tool_first_build(sandbox):
    s.sandbox_create("test_sim_demo")
    out = asyncio.run(s.sandbox_feed("test_sim_demo"))
    assert out["first"] is True and out["regenerated"] is True and out["size"] is not None


def test_react_tool_feedback_and_gesture(sandbox):
    _sb, _c, _r, store, _tp = sandbox
    s.sandbox_create("test_sim_demo")

    async def go():
        await s.sandbox_feed("test_sim_demo")
        await s.sandbox_react("test_sim_demo", feedback="less streetwear, more old-money")
        await s.sandbox_react("test_sim_demo", signal="positive", ref="field jacket item")

    asyncio.run(go())
    ledger = store.load("test_sim_demo")["ledger"]
    assert ledger["toward"].get("old-money") == 1 and ledger["away"].get("streetwear") == 1


def test_delta_and_snapshot_tools(sandbox):
    s.sandbox_create("test_sim_demo")

    async def go():
        await s.sandbox_feed("test_sim_demo")
        await s.sandbox_react("test_sim_demo", feedback="less streetwear, more old-money")
        await s.sandbox_feed("test_sim_demo", wait="sync")  # regen — force sync for a deterministic delta

    asyncio.run(go())
    assert s.sandbox_delta("test_sim_demo")["delta"] is not None
    snap = s.sandbox_snapshot("test_sim_demo")
    assert snap["state"]["toward"].get("old-money") == 1 and snap["feed_size"] is not None


def test_list_and_reset_tools(sandbox):
    s.sandbox_create("test_sim_demo")
    assert "test_sim_demo" in s.sandbox_list()["users"]
    out = s.sandbox_reset("test_sim_demo")
    assert out["status"] == "reset" and out["local_store_removed"] is True
    assert s.sandbox_list()["users"] == []


# --------------------------------------------------------------------------- #
# error handling                                                              #
# --------------------------------------------------------------------------- #
def test_bad_slug_returns_error_not_crash(sandbox):
    out = s.sandbox_create("real_user")  # not test_-prefixed -> StateStore guard rejects
    assert "error" in out and "real_user" in out["error"]


def test_react_without_signal_or_feedback_returns_error(sandbox):
    s.sandbox_create("test_sim_demo")
    out = asyncio.run(s.sandbox_react("test_sim_demo"))
    assert "error" in out


# --------------------------------------------------------------------------- #
# frozen flush + the whole loop through the tools                             #
# --------------------------------------------------------------------------- #
def test_feed_and_react_flush_frozen(sandbox):
    sb, *_ = sandbox

    class _Frozen:
        def __init__(self):
            self.flushes = 0

        def flush(self):
            self.flushes += 1

    sb._frozen = _Frozen()
    s.sandbox_create("test_sim_demo")

    async def go():
        await s.sandbox_feed("test_sim_demo")
        await s.sandbox_react("test_sim_demo", feedback="less streetwear")

    asyncio.run(go())
    assert sb._frozen.flushes == 2  # both drop-capable verbs flushed the record store


def test_full_persistent_lifecycle_through_mcp(sandbox):
    _sb, _c, _r, _store, tmp_path = sandbox
    folder = _photo_folder(tmp_path)

    async def go():
        assert s.sandbox_create("test_sim_life", persona_id="marcus")["status"] == "created"
        assert (await s.sandbox_show("test_sim_life", folder))["captured"] == 1
        assert (await s.sandbox_coach("test_sim_life", "what should I wear to dinner?", wait="sync")).get(
            "intent"
        ) == "coaching"
        f1 = await s.sandbox_feed("test_sim_life")
        assert f1["first"] is True
        await s.sandbox_react("test_sim_life", signal="negative", ref="wool sweater item")
        f2 = await s.sandbox_feed("test_sim_life", wait="sync")  # regen — force sync here
        assert f2["regenerated"] is True and f2["first"] is False
        assert s.sandbox_delta("test_sim_life")["delta"] is not None
        assert s.sandbox_snapshot("test_sim_life")["turn"] >= 1
        # come back "later": reopen without a rebuild
        f3 = await s.sandbox_feed("test_sim_life", regen=False)
        assert f3["regenerated"] is False and f3["feed"] == f2["feed"]
        assert s.sandbox_reset("test_sim_life")["local_store_removed"] is True
        assert s.sandbox_list()["users"] == []

    asyncio.run(go())


def test_server_does_not_background_prewarm_and_show_is_async():
    # REGRESSION: a background CV prewarm thread loaded torch models (~2min, GIL-heavy), starving the
    # single-process event loop so even sandbox_list couldn't respond and the client killed the
    # server. Ensure no such thread is spawned and show runs capture OFF the loop (async).
    import inspect
    import threading

    assert not hasattr(s, "_prewarm")
    assert not any("prewarm" in (t.name or "") for t in threading.enumerate())
    assert inspect.iscoroutinefunction(s.sandbox_show)


def test_sandbox_server_gates_eura_mcp_prewarm():
    # The sandbox reuses eura_mcp in-process (build_live_sandbox imports eura_mcp.server). That
    # import would otherwise spawn eura_mcp's prewarm thread — a ~27s GIL-heavy torch import that
    # fires on the FIRST sandbox tool call and starves this single-process server's event loop, so
    # even sandbox_list times out. sandbox_mcp.server sets EURA_MCP_NO_PREWARM=1 at import (before
    # eura_mcp is ever imported), which eura_mcp honors. Regression guard for that contract.
    import os

    assert os.environ.get("EURA_MCP_NO_PREWARM") == "1"  # set by `import sandbox_mcp.server` (module `s`)


# --------------------------------------------------------------------------- #
# async-kickoff (CD #301/#302): regen-feed + baked-view go async + *_status   #
# --------------------------------------------------------------------------- #
def _poll(status_fn, user_id, job_id, timeout=6.0):
    import time as _t

    end = _t.time() + timeout
    while _t.time() < end:
        st = status_fn(user_id, job_id)
        if st.get("status") != "building":
            return st
        _t.sleep(0.02)
    raise AssertionError("status never left 'building'")


def test_feed_first_is_sync_in_auto_mode(sandbox):
    s.sandbox_create("test_sim_demo")
    out = asyncio.run(s.sandbox_feed("test_sim_demo"))  # no existing feed -> sync fast path
    assert out.get("first") is True and "job_id" not in out and out["size"] is not None


def test_feed_regen_kicks_off_async_and_status_completes(sandbox):
    s.sandbox_create("test_sim_demo")

    async def go():
        await s.sandbox_feed("test_sim_demo")  # first (sync) — now a feed exists
        return await s.sandbox_feed("test_sim_demo")  # regen (auto) -> async

    out = asyncio.run(go())
    assert out["status"] == "building" and out["job_id"] and out["poll"] == "sandbox_feed_status"
    done = _poll(s.sandbox_feed_status, "test_sim_demo", out["job_id"])
    assert done["status"] == "complete" and done["regenerated"] is True and "delta" in done


def test_feed_regen_wait_sync_stays_synchronous(sandbox):
    s.sandbox_create("test_sim_demo")

    async def go():
        await s.sandbox_feed("test_sim_demo")
        return await s.sandbox_feed("test_sim_demo", wait="sync")

    out = asyncio.run(go())
    assert out["regenerated"] is True and "job_id" not in out


def test_view_baked_kicks_off_async_and_status_returns_path(sandbox):
    s.sandbox_create("test_sim_demo")
    asyncio.run(s.sandbox_feed("test_sim_demo"))
    out = s.sandbox_view("test_sim_demo", bake_images=True)
    assert out["status"] == "building" and out["job_id"] and out["poll"] == "sandbox_view_status"
    done = _poll(s.sandbox_view_status, "test_sim_demo", out["job_id"])
    assert done["status"] == "complete" and done["path"].endswith(".html")


def test_view_unbaked_is_sync(sandbox):
    s.sandbox_create("test_sim_demo")
    asyncio.run(s.sandbox_feed("test_sim_demo"))
    out = s.sandbox_view("test_sim_demo", bake_images=False)
    assert out["path"].endswith(".html") and "job_id" not in out


def test_status_unknown_job_id(sandbox):
    st = s.sandbox_feed_status("test_sim_demo", "test_sim_demo:deadbeef")
    assert st["status"] == "unknown"


def test_async_status_tools_registered():
    names = {t.name for t in asyncio.run(s.mcp.list_tools())}
    assert {"sandbox_feed_status", "sandbox_view_status"} <= names
