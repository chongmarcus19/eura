"""Persistent sandbox — StateStore + the Sandbox driver (CD #294), fully offline.

Covers: the StateStore seam (round-trip, guardrail, corruption, idempotent delete); the five verbs
(show/coach/feed/react/delta) + lifecycle (create/reset/snapshot/list); the three CD #294 contracts
— (a) reopening does not regenerate (proved via a counting search_fn), the rebuild-from-DB-before-
every-drop contract, and (b) reset symmetry (local store torn down in lockstep with the DB); plus
persistence across a fresh Sandbox instance and frozen-replay caching of repeat queries.

Run:  cd backend && pytest tests/test_sim_sandbox.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from sim_fakes import FakeSegmenter, make_offline_sandbox, photo_bytes

from services.sim.harness.sourcer import SourcedImage
from services.sim.harness.state_store import JsonStateStore, StateStoreError, require_sandbox_slug


class _AsyncRunSegmenter:
    """A segmenter that calls asyncio.run() internally — exactly what the real GPT-4V classify does.
    It raises inside a running event loop unless the caller threads the capture off (the show fix)."""

    def __init__(self, inner):
        self._inner = inner

    def segment(self, frame):
        asyncio.run(asyncio.sleep(0))  # the classify's internal asyncio.run()
        return self._inner.segment(frame)


def _img(sha, garments, *, category="top", color="blue", subcategory="tee", desc=None):
    return SourcedImage(
        sha=sha,
        image_bytes=photo_bytes(
            [
                {
                    "category": category,
                    "color": color,
                    "subcategory": subcategory,
                    "description": desc or f"{color} {subcategory}",
                    "embedding": [0.1] * 8,
                }
            ]
        ),
        expected_garments=garments,
        route_hint="worn",
        persona_id="demo",
    )


# --------------------------------------------------------------------------- #
# StateStore                                                                  #
# --------------------------------------------------------------------------- #
def test_state_store_roundtrip(tmp_path):
    store = JsonStateStore(tmp_path)
    assert store.load("test_sim_a") is None
    assert store.exists("test_sim_a") is False
    store.save("test_sim_a", {"ledger": {"toward": {"x": 1}}, "meta": {"v": 1}})
    assert store.exists("test_sim_a") is True
    assert store.load("test_sim_a")["ledger"]["toward"] == {"x": 1}
    store.save("test_sim_b", {"ledger": None})
    assert store.list_slugs() == ["test_sim_a", "test_sim_b"]
    assert store.delete("test_sim_a") is True
    assert store.delete("test_sim_a") is False  # idempotent
    assert store.list_slugs() == ["test_sim_b"]


def test_state_store_guardrail_refuses_non_test_and_unsafe_slugs(tmp_path):
    store = JsonStateStore(tmp_path)
    for bad in ("real_user", "prod_1", "test/../escape", "test_bad-dash", "", "test sim", "../test_x"):
        with pytest.raises(StateStoreError):
            store.save(bad, {"ledger": None})
    assert require_sandbox_slug("test_sim_ok_1") == "test_sim_ok_1"


def test_state_store_corrupt_file_reads_as_no_state(tmp_path):
    store = JsonStateStore(tmp_path)
    (tmp_path / "test_sim_corrupt.json").write_text("{not json", encoding="utf-8")
    assert store.load("test_sim_corrupt") is None  # corrupt -> re-onboard, never crash


def test_state_store_delete_sweeps_temp(tmp_path):
    store = JsonStateStore(tmp_path)
    store.save("test_sim_a", {"ledger": None})
    (tmp_path / "test_sim_a.json.tmp").write_text("leftover", encoding="utf-8")
    store.delete("test_sim_a")
    assert not (tmp_path / "test_sim_a.json.tmp").exists()


# --------------------------------------------------------------------------- #
# Sandbox lifecycle + verbs                                                   #
# --------------------------------------------------------------------------- #
def test_create_seeds_db_and_persists_record(tmp_path):
    sb, _closet, _reader, store = make_offline_sandbox(tmp_path)
    out = sb.create(
        "test_sim_demo",
        taste_identity={"synthesized_anchor": "rugged"},
        known_facts={"preferences": ["earthy"]},
        owns=["denim jacket"],
    )
    assert out["status"] == "created"
    assert store.exists("test_sim_demo")  # a record exists before the first feed
    assert "test_sim_demo" in sb.list_users()


def test_show_captures_rows_and_marks_dirty(tmp_path):
    sb, _closet, _reader, store = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo")

    async def go():
        await sb.feed("test_sim_demo")  # a v0 feed, dirty cleared by the build
        pre = store.load("test_sim_demo")["ledger"]["dirty"]
        out = sb.show(
            "test_sim_demo",
            [_img("s1", ["white sneakers"], category="footwear", subcategory="sneakers", color="white")],
        )
        post = store.load("test_sim_demo")["ledger"]["dirty"]
        return pre, post, out

    pre, post, out = asyncio.run(go())
    assert out["captured"] == 1 and out["summary"]["inserted"] == 1
    assert pre is False and post is True  # show marks the persisted feed dirty


def test_feed_first_build_then_reopen_is_free(tmp_path):
    # sandbox-level proof of the load-bearing fix (a): the first feed searches; reopening with
    # regen=False returns the persisted drop with ZERO new search calls.
    calls = {"n": 0}

    def counting(query, brands, max_results, start, max_price=None):
        calls["n"] += 1
        return [
            {
                "product_id": query,
                "title": f"{query} item",
                "brand": "b",
                "price": "$10",
                "currency": "USD",
                "image_url": "",
                "product_url": "x",
                "source": "b.com",
                "extensions": [],
            }
        ][:max_results]

    sb, *_ = make_offline_sandbox(tmp_path, search_fn=counting)
    sb.create("test_sim_demo")

    async def go():
        f1 = await sb.feed("test_sim_demo")
        after_build = calls["n"]
        f2 = await sb.feed("test_sim_demo", regen=False)  # reopen — must NOT search
        return f1, f2, after_build

    f1, f2, after_build = asyncio.run(go())
    assert f1["first"] is True and f1["regenerated"] is True and after_build > 0
    assert f2["regenerated"] is False
    assert calls["n"] == after_build, "reopening regenerated the feed (fix a regression)"
    assert f2["feed"] == f1["feed"]


def test_react_writes_ledger_directly_without_regen(tmp_path):
    sb, _closet, _reader, store = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo")

    async def go():
        await sb.feed("test_sim_demo")
        r1 = await sb.react("test_sim_demo", feedback="less streetwear, more old-money")
        r2 = await sb.react("test_sim_demo", signal="positive", ref="field jacket item")
        return r1, r2, store.load("test_sim_demo")["ledger"]

    r1, r2, ledger = asyncio.run(go())
    # written DIRECTLY to the toward/away ledger — no mart_events rollup, no regen on react
    assert r1["regenerated"] is False and r2["regenerated"] is False
    assert ledger["toward"].get("old-money") == 1
    assert ledger["away"].get("streetwear") == 1
    assert ledger["saved"], "a positive gesture should have saved the card"


def test_feed_after_react_fires_a_drop_with_delta(tmp_path):
    sb, _closet, _reader, _store = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo")

    async def go():
        await sb.feed("test_sim_demo")
        await sb.react("test_sim_demo", feedback="less streetwear, more old-money")
        f = await sb.feed("test_sim_demo")  # the drop that folds the reaction in
        return f, sb.delta("test_sim_demo")

    f, d = asyncio.run(go())
    assert f["regenerated"] is True and f["first"] is False
    assert f["delta"] is not None and "change_rate" in f["delta"]
    assert d["delta"] == f["delta"]  # delta() reads the last drop


def test_show_grows_owns_so_the_next_drop_rebuilds_from_db(tmp_path):
    # the rebuild-from-DB-before-every-drop contract: clothes shown this session must be in the
    # profile the NEXT drop is built from (Mart.profile is frozen at construction).
    sb, _closet, _reader, _store = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo")
    uid = sb._uuid("test_sim_demo")
    owns_before = sb._rebuild_profile(uid)["owns"]
    sb.show(
        "test_sim_demo",
        [_img("s1", ["chore jacket"], category="outerwear", subcategory="chore jacket", desc="olive chore jacket")],
    )
    owns_after = sb._rebuild_profile(uid)["owns"]
    assert len(owns_after) == len(owns_before) + 1
    assert any("chore jacket" in o for o in owns_after)


def test_reset_is_lockstep_db_and_local_store(tmp_path):
    # CD #294 fix (b): reset tears down the DB user AND the local store together — no split-brain.
    sb, closet, _reader, store = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo", owns=["denim jacket"])
    uid = sb._uuid("test_sim_demo")

    async def go():
        await sb.feed("test_sim_demo")
        return sb.reset("test_sim_demo")

    out = asyncio.run(go())
    assert out["status"] == "reset" and out["local_store_removed"] is True
    assert store.load("test_sim_demo") is None  # local store gone
    assert closet.existing_fetch(uid) == []  # DB user cascaded (reset_fn cleared the closet)
    assert sb.list_users() == []


def test_persistence_across_a_fresh_sandbox_instance(tmp_path):
    # closet + taste live in the (fake) DB; the ledger in the store — a NEW Sandbox over the same
    # store + reader + closet reopens the user with state intact.
    sb1, closet, reader, _store = make_offline_sandbox(tmp_path)
    sb1.create("test_sim_demo")

    async def build():
        await sb1.feed("test_sim_demo")
        await sb1.react("test_sim_demo", feedback="less streetwear, more old-money")

    asyncio.run(build())

    # a brand-new Sandbox sharing ONLY the persistence seam + the DB surrogate
    from services.sim.harness.sandbox import Sandbox

    reset_fn, seed_fn = sb1.reset_fn, sb1.seed_fn
    sb2 = Sandbox(
        state_store=JsonStateStore(tmp_path),
        reset_fn=reset_fn,
        seed_fn=seed_fn,
        send_fn=sb1.send_fn,
        capture_deps=closet.capture_deps(),
        profile_reader=reader,
        search_fn=sb1.search_fn,
        need_completer=sb1.need_completer,
        feedback_completer=sb1.feedback_completer,
    )
    snap = sb2.snapshot("test_sim_demo")
    assert snap["state"]["toward"].get("old-money") == 1
    assert snap["state"]["away"].get("streetwear") == 1
    assert snap["feed_size"] is not None  # the persisted feed came back without a rebuild


def test_react_requires_a_signal_or_feedback(tmp_path):
    sb, *_ = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo")
    with pytest.raises(ValueError):
        asyncio.run(sb.react("test_sim_demo"))


def test_delta_is_none_before_the_first_drop_over_drop(tmp_path):
    sb, *_ = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo")
    assert sb.delta("test_sim_demo")["delta"] is None


def test_frozen_replay_caches_repeat_queries(tmp_path):
    # the frozen-replay contract 'pokes don't cost money': wrap the search in recording_search;
    # two drops issuing the SAME queries hit the underlying fn ONCE per distinct call.
    from services.mart.harness.frozen import recording_search

    calls = {"n": 0}

    def raw(query, brands, max_results, start, max_price=None):
        calls["n"] += 1
        return [
            {
                "product_id": query,
                "title": f"{query} item",
                "brand": "b",
                "price": "$10",
                "currency": "USD",
                "image_url": "",
                "product_url": "x",
                "source": "b.com",
                "extensions": [],
            }
        ][:max_results]

    store: dict = {}
    rec = recording_search(raw, store)
    sb, *_ = make_offline_sandbox(tmp_path, search_fn=rec)
    sb.create("test_sim_demo")

    async def go():
        await sb.feed("test_sim_demo")
        first = calls["n"]
        await sb.feed("test_sim_demo")  # identical queries (fixed needs) -> served from the cache
        return first, calls["n"]

    first, second = asyncio.run(go())
    assert first > 0
    assert second == first, "repeat drop re-hit the live search instead of the frozen cache"


def test_show_surfaces_a_cv_crash_as_photo_failed(tmp_path):
    # the fire-and-forget CV-crash case: a segmenter that raises must NOT sink show() — the record
    # is marked photo_failed and the loop keeps going (no rows written, no exception escapes).
    from sim_fakes import FakeCloset, FakeReader, RaisingSegmenter, identity_embed, make_lifecycle

    from services.sim.harness.sandbox import Sandbox
    from services.sim.harness.state_store import JsonStateStore

    closet = FakeCloset()
    reader = FakeReader(closet)
    reset_fn, seed_fn = make_lifecycle(closet, reader)
    deps = {
        "segmenter": RaisingSegmenter(),
        "embed_fn": identity_embed,
        "existing_fetch": closet.existing_fetch,
        "insert_fn": closet.insert_fn,
    }
    sb = Sandbox(
        state_store=JsonStateStore(tmp_path),
        reset_fn=reset_fn,
        seed_fn=seed_fn,
        send_fn=None,
        capture_deps=deps,
        profile_reader=reader,
    )
    sb.create("test_sim_demo")
    out = sb.show("test_sim_demo", [_img("s1", ["denim jacket"])])
    assert out["captured"] == 1
    assert out["records"][0]["photo_failed"] is True and out["records"][0]["inserted"] == 0
    assert out["summary"]["photo_failures"] == 1


def test_feed_regen_false_on_a_fresh_user_still_builds(tmp_path):
    # edge the diff introduces: regen=False can't return a persisted drop that doesn't exist yet,
    # so the first-ever feed builds regardless of the flag (first=True, regenerated=True).
    sb, *_ = make_offline_sandbox(tmp_path)
    sb.create("test_sim_demo")
    out = asyncio.run(sb.feed("test_sim_demo", regen=False))
    assert out["first"] is True and out["regenerated"] is True and out["size"] is not None


def test_no_repeat_window_accumulates_across_a_reopened_instance(tmp_path):
    # the 'come back later, don't re-see items' guarantee: the no-repeat window (drops_shown) is
    # part of the persisted ledger, so a drop fired from a FRESH Sandbox instance appends to the
    # window the prior session built — it doesn't start over.
    sb1, closet, reader, store = make_offline_sandbox(tmp_path)
    sb1.create("test_sim_demo")
    asyncio.run(sb1.feed("test_sim_demo"))  # drop 1 records its shown ids
    assert len(store.load("test_sim_demo")["ledger"]["drops_shown"]) == 1

    from services.sim.harness.sandbox import Sandbox

    sb2 = Sandbox(
        state_store=JsonStateStore(tmp_path),
        reset_fn=sb1.reset_fn,
        seed_fn=sb1.seed_fn,
        send_fn=sb1.send_fn,
        capture_deps=closet.capture_deps(),
        profile_reader=reader,
        search_fn=sb1.search_fn,
        need_completer=sb1.need_completer,
        feedback_completer=sb1.feedback_completer,
    )
    asyncio.run(sb2.feed("test_sim_demo"))  # drop 2 from a new instance
    assert len(store.load("test_sim_demo")["ledger"]["drops_shown"]) == 2  # accumulated, not reset


def test_show_survives_a_running_event_loop(tmp_path):
    # REGRESSION (bug found in live coach smoke): the real classify calls asyncio.run() internally,
    # which crashes with "asyncio.run() cannot be called from a running event loop" when show() is
    # invoked from inside one — and the CLI (asyncio.run(_amain)) and MCP server both are. show must
    # run the capture in a worker thread so the classify gets a fresh loop.
    sb, *_ = make_offline_sandbox(tmp_path)
    sb.capture_deps = {**sb.capture_deps, "segmenter": _AsyncRunSegmenter(FakeSegmenter())}
    sb.create("test_sim_loop")
    img = _img("s1", ["denim jacket"])

    async def go():
        return sb.show("test_sim_loop", [img])  # sync show from INSIDE a running loop (CLI/MCP path)

    out = asyncio.run(go())
    assert out["captured"] == 1
    assert out["records"][0]["photo_failed"] is False  # threaded off -> the classify's asyncio.run worked
    assert out["summary"]["inserted"] == 1


def test_show_still_runs_inline_without_a_loop(tmp_path):
    # the no-loop path (a plain sync caller) must still capture directly (not regressed by the fix).
    sb, *_ = make_offline_sandbox(tmp_path)
    sb.capture_deps = {**sb.capture_deps, "segmenter": _AsyncRunSegmenter(FakeSegmenter())}
    sb.create("test_sim_inline")
    out = sb.show("test_sim_inline", [_img("s1", ["denim jacket"])])
    assert out["captured"] == 1 and out["summary"]["inserted"] == 1


def test_capture_deps_built_lazily_not_at_construction(tmp_path):
    # MCP-responsiveness fix: the ~100s CV load must NOT run at construction (every tool builds the
    # sandbox) nor on non-capture verbs — only the first show. Prove the factory is deferred + memoized.
    calls = {"n": 0}
    sb, *_ = make_offline_sandbox(tmp_path)
    real_deps = sb.capture_deps
    sb.capture_deps = {}
    sb.capture_deps_factory = lambda: calls.__setitem__("n", calls["n"] + 1) or real_deps

    sb.create("test_sim_lazy")
    asyncio.run(sb.feed("test_sim_lazy"))
    assert calls["n"] == 0  # create + feed never touched the CV factory

    sb.show("test_sim_lazy", [_img("s1", ["denim jacket"])])
    assert calls["n"] == 1  # first show built it
    sb.show("test_sim_lazy", [_img("s2", ["white tee"])])
    assert calls["n"] == 1  # memoized — not rebuilt


def test_prewarm_builds_capture_deps_idempotently(tmp_path):
    calls = {"n": 0}
    sb, *_ = make_offline_sandbox(tmp_path)
    real_deps = sb.capture_deps
    sb.capture_deps = {}
    sb.capture_deps_factory = lambda: calls.__setitem__("n", calls["n"] + 1) or real_deps
    sb.prewarm()
    sb.prewarm()  # idempotent — the CV load happens once
    assert calls["n"] == 1
    assert sb.capture_deps is real_deps


def test_live_sandbox_defaults_resolve_links_off():
    # CD #302: retailer-link resolution adds ~17 SerpAPI lookups per drop — a big chunk of the regen
    # time that blew the MCP 4-min ceiling — and the evolution test needs taste convergence, not
    # retailer URLs. Guard the default so it isn't silently flipped back on.
    import inspect

    from services.sim.harness.live import build_live_sandbox

    assert inspect.signature(build_live_sandbox).parameters["resolve_links"].default is False
