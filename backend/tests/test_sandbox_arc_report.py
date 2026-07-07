"""Sandbox arc report — the reviewable evolution-arc artifact (CD #305/#307), fully offline.

Covers:
  - the brand-graph register classifier (vouched / retailer-as-brand / unknown) + annotate;
  - assembly of a persisted payload into sessions / convergence / static-looks / signal-latency / flags;
  - the digest assembler + the signal-latency metric on a FIXED arc fixture (streetwear removed = 1 drop;
    a toward term never reflected in selection = 'never' — the Taylor-Stitch headline gap);
  - static-look visibility (the same Timberland watch surviving every drop) is detected + rendered;
  - the HTML is self-contained (no external refs) and the gallery returns the right drop's feed;
  - end-to-end store appends through the real Sandbox verbs (create -> feed -> react -> coach -> feed);
  - the MCP async-kickoff lifecycle (sandbox_arc_report -> building -> status -> complete) + the gallery board.

Run:  cd backend && pytest tests/test_sandbox_arc_report.py -q
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.sim.harness import arc_report as ar


# --------------------------------------------------------------------------- #
# Fixture builders — mirror the persisted store shape the sandbox writes       #
# --------------------------------------------------------------------------- #
def _item(title, brand, source, *, origin="gap", rationale="", need=None, score=0.8):
    return {
        "type": "item",
        "title": title,
        "brand": brand,
        "source": source,
        "price": "$80",
        "origin": origin,
        "rationale": rationale,
        "need": need,
        "score": score,
        "image_url": "",
        "url": f"https://x/{title}",
    }


def _look(look_id, name, lane, items):
    return {
        "type": "look",
        "look_id": look_id,
        "name": name,
        "taste_lane": lane,
        "palette": "earth",
        "covered": len(items),
        "role_total": len(items),
        "items": items,
    }


def _feed(looks, items, *, per_need=None):
    entries = [*looks, *items]
    f = {
        "feed": entries,
        "looks": looks,
        "items": items,
        "size": len(entries),
        "ratio": f"{len(looks)}:{len(items)}",
        "looks_included": len(looks),
        "standalone_included": len(items),
    }
    if per_need is not None:
        f["standalone_diag"] = {"per_need": per_need, "queries": []}
    return f


# A stable look that never changes (the CD #307 Timberland headline).
_TIMB = {
    "type": "item",
    "title": "field watch",
    "brand": "Timberland",
    "source": "timberland.com",
    "slot": "accessory",
    "image_url": "",
}
_RUGGED = lambda: _look("rugged_casual_fall", "Rugged Casual Fall", "rugged casual", [dict(_TIMB)])  # noqa: E731


def _arc_payload():
    """A 2-regen arc: seed feed has a streetwear look; the user reacts 'less streetwear' (removed in
    drop 1) and 'more taylor stitch' (never surfaces). The Rugged look keeps the same watch throughout."""
    seed_feed = _feed(
        [_RUGGED(), _look("streetwear_everyday", "Streetwear Everyday", "streetwear", [])],
        [_item("old crew", "Uniqlo", "uniqlo.com")],
    )
    drop1_feed = _feed(
        [
            _RUGGED(),
            _look("old_money_weekend", "Old Money Weekend", "old money", [_item("shetland", "Howlin", "howlin.com")]),
        ],
        [
            _item(
                "waxed jacket",
                "Barbour",
                "barbour.com",
                origin="gap",
                rationale="fills outerwear gap",
                need="n_out",
                score=0.82,
            )
        ],
        per_need=[{"need": "n_out", "query": "waxed field jacket", "fired_queries": ["waxed field jacket mens"]}],
    )
    drop2_feed = _feed(
        [
            _RUGGED(),
            _look("old_money_weekend", "Old Money Weekend", "old money", [_item("shetland2", "Howlin", "howlin.com")]),
        ],
        [
            _item("army pants", "Billings Army Navy", "billingsarmynavy.com", origin="gap"),
            _item("resale tee", "Vintage", "poshmark.com", origin="affinity"),
        ],
    )
    # brand-graph annotation, as the sandbox does at gen time (offline classifier: no graph -> only
    # retailer-as-brand is detectable)
    classifier = ar.default_brand_classifier()
    for f in (seed_feed, drop1_feed, drop2_feed):
        ar.annotate_brand_match(f, classifier)

    def _delta(v0, v1, cr):
        from services.mart.harness.mart import feed_delta

        d = feed_delta(v0, v1)
        return d

    meta = {
        "persona_id": "marcus",
        "variant": "onboarded",
        "seed": {"taste_identity": "rugged casual", "occasion": "dinner", "owns": ["denim jacket"]},
        "delta_history": [
            {
                "seq": 1,
                "turn": 0,
                "first": True,
                "delta": None,
                "feed": seed_feed,
                "effective_profile": {"state": {"toward": {}, "away": {}, "rejected": []}},
            },
            {
                "seq": 4,
                "turn": 1,
                "first": False,
                "delta": _delta(seed_feed, drop1_feed, 1),
                "feed": drop1_feed,
                "effective_profile": {
                    "state": {"toward": {}, "away": {"streetwear": 1}, "rejected": []},
                    "preferences": ["less streetwear"],
                },
            },
            {
                "seq": 7,
                "turn": 2,
                "first": False,
                "delta": _delta(drop1_feed, drop2_feed, 1),
                "feed": drop2_feed,
                "effective_profile": {
                    "state": {"toward": {"taylor stitch": 1}, "away": {"streetwear": 1}, "rejected": []}
                },
            },
        ],
        "coaching_history": [
            {
                "seq": 5,
                "user_text": "I have a wedding next month",
                "response": "Let's find you a jacket",
                "intent": "coaching",
                "knowledge_fired": ["formalwear"],
                "latency_ms": 1200,
            },
        ],
    }
    ledger = {
        "saved": [],
        "history": [
            {
                "kind": "feedback",
                "seq": 2,
                "message": "less streetwear",
                "reply": "dialing it back",
                "changed": {"toward": {}, "away": {"streetwear": 1}, "rejected": []},
            },
            {
                "kind": "positive",
                "seq": 6,
                "ref": "taylor stitch",
                "reply": "noted",
                "changed": {"toward": {"taylor stitch": 1}, "away": {"streetwear": 1}, "rejected": []},
            },
        ],
    }
    return {"slug": "test_sim_marcus", "meta": meta, "ledger": ledger}


# --------------------------------------------------------------------------- #
# brand-graph register classifier                                             #
# --------------------------------------------------------------------------- #
def test_classify_brand_registers():
    # retailer-as-brand: the 'brand' matches the seller host
    assert ar.classify_brand("Billings Army Navy", "billingsarmynavy.com") == "retailer-as-brand"
    # unknown: a real-ish brand with no graph lookup injected, host doesn't match
    assert ar.classify_brand("Barbour", "nordstrom.com") == "unknown"
    # vouched: injected graph lookup says yes
    assert ar.classify_brand("Barbour", "x.com", is_vouched=lambda n: n == "Barbour") == "vouched"
    # empty brand -> unknown, never crashes
    assert ar.classify_brand("", "x.com") == "unknown"


def test_annotate_is_idempotent():
    feed = _feed([_RUGGED()], [_item("waxed jacket", "Barbour", "barbour.com")])
    n1 = ar.annotate_brand_match(feed, lambda b, s: "unknown")
    n2 = ar.annotate_brand_match(feed, lambda b, s: "vouched")  # already stamped -> not overwritten
    assert n1 > 0 and n2 == 0
    assert all(it.get("brand_graph_match") == "unknown" for it in ar._feed_products(feed))


# --------------------------------------------------------------------------- #
# assembly + digest + signal latency (fixed fixture)                          #
# --------------------------------------------------------------------------- #
def test_assemble_arc_sessions_and_counts():
    arc = ar.assemble_arc(_arc_payload())
    assert arc["counts"] == {"drops": 3, "regens": 2, "reactions": 2, "coaching": 1}
    # 2 regens -> 2 sessions (no trailing pending events)
    assert len(arc["sessions"]) == 2
    # session 1 (closed by regen seq 4) holds the streetwear feedback (seq 2); session 2 (closed by
    # regen seq 7) holds the coaching turn (seq 5) + the positive gesture (seq 6), in order.
    assert [e.get("seq") for e in arc["sessions"][0]["events"]] == [2]
    assert [e.get("seq") for e in arc["sessions"][1]["events"]] == [5, 6]


def test_static_look_detected():
    arc = ar.assemble_arc(_arc_payload())
    static = arc["static_looks"]
    keys = {s["look_key"] for s in static}
    assert "rugged_casual_fall" in keys  # same Timberland watch every drop
    rugged = next(s for s in static if s["look_key"] == "rugged_casual_fall")
    assert rugged["drops"] == 3
    assert any("Timberland" in (p.get("brand") or "") for p in rugged["products"])


def test_signal_latency_metric():
    arc = ar.assemble_arc(_arc_payload())
    rows = {(r["direction"], r["term"]): r for r in arc["signal_latency"]}
    # 'away streetwear' sent before drop 1, the streetwear look is gone in drop 1 -> latency 1
    away = rows[("away", "streetwear")]
    assert away["latency"] == 1 and away["sent_before_drop"] == 1
    # 'toward taylor stitch' honored in the ledger but never appears in selection -> 'never'
    toward = rows[("toward", "taylor stitch")]
    assert toward["latency"] == "never"


def test_convergence_and_flags():
    arc = ar.assemble_arc(_arc_payload())
    # both regen deltas exist; change-rate trend has 2 points
    assert len(arc["convergence"]["change_rate_trend"]) == 2
    # the Rugged look is stable across every drop
    assert "Rugged Casual Fall" in arc["convergence"]["stable_looks"]
    kinds = {f["kind"] for f in arc["flags"]}
    assert "static-look" in kinds  # the headline
    assert "retailer-as-brand" in kinds  # Billings Army Navy
    assert "source-quality" in kinds  # poshmark resale
    # severity-ordered (static-look sev 3 first)
    assert arc["flags"][0]["severity"] == 3


def test_digest_is_compact_text():
    arc = ar.assemble_arc(_arc_payload())
    digest = ar.arc_digest(arc)
    assert isinstance(digest, str)
    assert "CONVERGENCE" in digest and "SIGNAL LATENCY" in digest and "FLAGS" in digest
    assert "streetwear" in digest and "never" in digest  # the two headline signals surface
    assert len(digest) < 3000  # a few hundred tokens, CD's cheap read


# --------------------------------------------------------------------------- #
# HTML render (self-contained) + gallery                                      #
# --------------------------------------------------------------------------- #
def test_render_html_self_contained():
    arc = ar.assemble_arc(_arc_payload())
    html = ar.render_arc_html(arc)
    assert html.startswith("<!doctype html>")
    # no external resource refs (self-contained; images are placeholder tiles offline)
    for needle in ("http://", "https://", 'src="//', "cdn"):
        assert needle not in html.replace("href='https://x/", ""), needle  # the only urls are card links
    # the 5 sections + the static-look badge + the query + the register badge all render
    assert "1 · Seed" in html and "5 · Signal latency" in html
    assert "UNCHANGED ACROSS DROPS" in html
    assert "waxed field jacket" in html  # the SerpAPI query fired
    assert "retailer-as-brand" in html


def test_gallery_for_drop():
    payload = _arc_payload()
    g0 = ar.gallery_for_drop(payload, 0)
    assert g0["found"] and "Seed" in g0["label"]
    g1 = ar.gallery_for_drop(payload, 1)
    assert g1["found"] and g1["feed"]["size"] > 0
    g99 = ar.gallery_for_drop(payload, 99)
    assert g99["found"] is False and g99["available_drops"] == 2


def test_empty_store_is_tolerated():
    arc = ar.assemble_arc({"slug": "test_sim_x", "meta": {}, "ledger": {}})
    assert arc["counts"]["regens"] == 0 and arc["sessions"] == []
    # digest + html still render without crashing
    assert isinstance(ar.arc_digest(arc), str)
    assert ar.render_arc_html(arc).startswith("<!doctype html>")


def test_pending_session_for_trailing_events():
    """A reaction sent AFTER the last drop (not yet folded) becomes an open 'pending' session so the
    report shows in-flight signals rather than dropping them."""
    payload = _arc_payload()
    # a reaction with seq 9, past the last regen (seq 7) -> no drop after it
    payload["ledger"]["history"].append(
        {
            "kind": "feedback",
            "seq": 9,
            "message": "more knitwear",
            "reply": "noted",
            "changed": {"toward": {"knitwear": 1}, "away": {"streetwear": 1}, "rejected": []},
        }
    )
    arc = ar.assemble_arc(payload)
    assert len(arc["sessions"]) == 3  # 2 regen sessions + 1 pending
    assert arc["sessions"][-1].get("pending") is True
    assert [e.get("seq") for e in arc["sessions"][-1]["events"]] == [9]
    assert "no drop yet" in ar.render_arc_html(arc)


# --------------------------------------------------------------------------- #
# end-to-end store appends through the real Sandbox verbs                     #
# --------------------------------------------------------------------------- #
def test_store_appends_end_to_end(tmp_path):
    from sim_fakes import make_offline_sandbox

    sb, _closet, _reader, store = make_offline_sandbox(tmp_path / "state")

    async def _run():
        sb.create("test_sim_arc")
        await sb.feed("test_sim_arc")  # first feed -> delta_history[0] (first=True)
        await sb.react("test_sim_arc", feedback="less streetwear, more old-money")
        await sb.coach("test_sim_arc", "what should I wear to dinner?")
        await sb.feed("test_sim_arc")  # regen -> delta_history[1]

    asyncio.run(_run())
    payload = store.load("test_sim_arc")
    meta = payload["meta"]
    # delta_history: seed + one regen; the seed carries no delta, the regen does
    assert len(meta["delta_history"]) == 2
    assert meta["delta_history"][0]["first"] is True and meta["delta_history"][0]["delta"] is None
    assert meta["delta_history"][1]["first"] is False and meta["delta_history"][1]["delta"] is not None
    # each drop snapshots the feed + the effective profile Eura used
    assert meta["delta_history"][1]["feed"] and meta["delta_history"][1]["effective_profile"]
    # coaching_history persisted the turn the controller returned
    assert len(meta["coaching_history"]) == 1
    assert meta["coaching_history"][0]["user_text"] == "what should I wear to dinner?"
    # the reaction turn in the ledger was stamped with a seq so it orders on the timeline
    reactions = [h for h in payload["ledger"]["history"] if h.get("kind") != "drop"]
    assert reactions and all("seq" in r for r in reactions)
    # brand-graph-match is stamped on the persisted feed items (CD #307 build-time verify)
    assert all("brand_graph_match" in it for it in (meta["delta_history"][1]["feed"].get("items") or []))
    # the REAL build_blended_feed carried standalone_diag (per_need + queries) onto the persisted
    # feed, so the report can join item.need -> the SerpAPI query Eura fired
    diag = meta["delta_history"][1]["feed"].get("standalone_diag")
    assert diag is not None and "per_need" in diag and isinstance(diag["per_need"], list)

    # the report assembles + renders from what was persisted
    out = sb.arc_report("test_sim_arc", bake_images=False, write=False)
    assert out["html"].startswith("<!doctype html>") and "CONVERGENCE" in out["digest"]
    assert out["sessions"] == 1


# --------------------------------------------------------------------------- #
# MCP async-kickoff lifecycle + gallery board                                 #
# --------------------------------------------------------------------------- #
@pytest.fixture
def mcp_sandbox(tmp_path):
    from sim_fakes import make_offline_sandbox

    from sandbox_mcp import server as s

    sb, _closet, _reader, _store = make_offline_sandbox(tmp_path / "state")
    prev = s._sandbox_instance
    s._sandbox_instance = sb
    try:
        yield s, sb
    finally:
        s._sandbox_instance = prev


def test_mcp_arc_report_async_lifecycle(mcp_sandbox):
    s, sb = mcp_sandbox

    async def _seed():
        sb.create("test_sim_mcp")
        await sb.feed("test_sim_mcp")
        await sb.react("test_sim_mcp", feedback="less streetwear")
        await sb.feed("test_sim_mcp")

    asyncio.run(_seed())

    kicked = s.sandbox_arc_report("test_sim_mcp")
    assert kicked["status"] == "building" and "job_id" in kicked
    job_id = kicked["job_id"]

    # poll to completion (the report writes an HTML file + computes the digest in a worker thread)
    for _ in range(100):
        status = s.sandbox_arc_report_status("test_sim_mcp", job_id)
        if status["status"] != "building":
            break
        time.sleep(0.05)
    assert status["status"] == "complete"
    assert Path(status["path"]).exists() and status["path"].endswith(".html")
    assert "CONVERGENCE" in status["digest"]

    # unknown job id -> a clean 'unknown', never an error
    assert s.sandbox_arc_report_status("test_sim_mcp", "bogus:1234")["status"] == "unknown"


def test_mcp_arc_gallery_board(mcp_sandbox):
    s, sb = mcp_sandbox

    async def _seed():
        sb.create("test_sim_gal")
        await sb.feed("test_sim_gal")

    asyncio.run(_seed())
    board = s.sandbox_arc_gallery("test_sim_gal", drop=0)
    assert isinstance(board, list) and board  # header + entries (images only if fetch succeeds, offline none)
    assert isinstance(board[0], str) and "Seed" in board[0]
    # a non-existent drop returns a graceful note, not a crash
    note = s.sandbox_arc_gallery("test_sim_gal", drop=99)
    assert isinstance(note, list) and "not found" in note[0]


# --------------------------------------------------------------------------- #
# _has_existing_feed broadening (CD #307 gotcha #1 — regen must not run sync)  #
# --------------------------------------------------------------------------- #
class _FakeStore:
    def __init__(self, payload):
        self._payload = payload

    def load(self, slug):
        return self._payload


class _FakeSb:
    def __init__(self, payload):
        self.state_store = _FakeStore(payload)


def test_has_existing_feed_broadened():
    """A regen must take the ASYNC path whenever ANY prior evolution state exists — not only when a
    feed dict is persisted. The old bare `ledger.feed` check under-detected a regen fired after
    reactions/turns and ran it SYNC -> 4-min timeout (the CD #307 gotcha)."""
    from sandbox_mcp import server as s

    # pristine user (no state) -> first build stays sync
    assert s._has_existing_feed(_FakeSb({"ledger": None}), "test_sim_z") is False
    assert s._has_existing_feed(_FakeSb({}), "test_sim_z") is False
    # a persisted feed -> async (unchanged)
    assert s._has_existing_feed(_FakeSb({"ledger": {"feed": {"feed": [1]}}}), "test_sim_z") is True
    # prior turns / recorded drops / interaction history but NO feed key -> now async (the fix)
    assert s._has_existing_feed(_FakeSb({"ledger": {"turn": 2}}), "test_sim_z") is True
    assert s._has_existing_feed(_FakeSb({"ledger": {"drops_shown": [[["a", "b"]]]}}), "test_sim_z") is True
    assert s._has_existing_feed(_FakeSb({"ledger": {"history": [{"kind": "positive"}]}}), "test_sim_z") is True


# --------------------------------------------------------------------------- #
# local browser open (auto_open flag + sandbox_open_report tool)              #
# --------------------------------------------------------------------------- #
def test_open_local_uses_file_uri(tmp_path, monkeypatch):
    from sandbox_mcp import server as s

    calls = []
    monkeypatch.setattr("webbrowser.open", lambda u: calls.append(u) or True)
    f = tmp_path / "arc_test.html"
    f.write_text("<html></html>", encoding="utf-8")
    assert s._open_local(str(f)) is True
    assert calls and calls[0].startswith("file://") and calls[0].endswith("arc_test.html")
    # a missing path -> False, never raises
    assert s._open_local(str(tmp_path / "nope.html")) is False


def test_latest_arc_report_scoped(tmp_path, monkeypatch):
    from sandbox_mcp import server as s

    monkeypatch.setattr("services.sim.harness.arc_report.DEFAULT_REPORT_DIR", tmp_path)
    (tmp_path / "arc_test_sim_a_20260101-000000.html").write_text("x", encoding="utf-8")
    (tmp_path / "arc_test_sim_a_20260102-000000.html").write_text("x", encoding="utf-8")
    (tmp_path / "arc_test_sim_b_20260103-000000.html").write_text("x", encoding="utf-8")
    # scoped to a user -> that user's NEWEST (name sort == time sort)
    assert s._latest_arc_report("test_sim_a").endswith("20260102-000000.html")
    # unscoped -> newest overall
    assert s._latest_arc_report().endswith("20260103-000000.html")
    # none for a user -> ''
    assert s._latest_arc_report("test_sim_zzz") == ""


def test_sandbox_open_report_tool(tmp_path, monkeypatch, mcp_sandbox):
    s, _sb = mcp_sandbox
    calls = []
    monkeypatch.setattr("webbrowser.open", lambda u: calls.append(u) or True)
    f = tmp_path / "arc_manual.html"
    f.write_text("<html></html>", encoding="utf-8")
    out = s.sandbox_open_report(path=str(f))
    assert out["opened"] is True and out["path"] == str(f) and calls
    # nothing to open -> a graceful note, not a crash
    monkeypatch.setattr("services.sim.harness.arc_report.DEFAULT_REPORT_DIR", tmp_path / "empty")
    assert s.sandbox_open_report(user_id="test_sim_none")["opened"] is False


def test_arc_report_auto_open_wiring(monkeypatch, mcp_sandbox):
    """auto_open=True pops the report in the browser when the async build finishes (via the job's
    on_success hook) — the one-shot report-then-see-it flow."""
    s, sb = mcp_sandbox
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda u: opened.append(u) or True)

    async def _seed():
        sb.create("test_sim_open")
        await sb.feed("test_sim_open")

    asyncio.run(_seed())
    kicked = s.sandbox_arc_report("test_sim_open", auto_open=True)
    job_id = kicked["job_id"]
    for _ in range(100):
        status = s.sandbox_arc_report_status("test_sim_open", job_id)
        if status["status"] != "building":
            break
        time.sleep(0.05)
    assert status["status"] == "complete"
    # the browser was popped with the written report path (auto_open wired through on_success)
    basename = Path(status["path"]).name
    assert opened and opened[0].startswith("file://") and basename in opened[0]
