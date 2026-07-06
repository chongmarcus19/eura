"""Sandbox feed render — the viewability layer (CD #294 follow-up), fully offline.

Covers the pure HTML build (render_feed_html + bake_images with an injected fetch), the Sandbox.view
verb (no-feed note, write-to-disk vs html-string, taste/activity/looks present), and the
sandbox_view MCP tool. Image baking uses an injected fetch so no network is touched.

Run:  cd backend && pytest tests/test_sandbox_render.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from sim_fakes import make_offline_sandbox

from sandbox_mcp import server as mcp_server
from services.sim.harness.live import load_sandbox_looks
from services.sim.harness.render import bake_images, render_feed_html


def _feed():
    return {
        "ratio": "1:1",
        "size": 2,
        "looks_included": 1,
        "standalone_included": 1,
        "thin": False,
        "looks": [
            {
                "look_id": "rugged_casual_fall",
                "name": "Rugged-Casual Fall",
                "taste_lane": "rugged-casual",
                "palette": "earthy",
                "set_coherence": 0.8,
                "covered": 3,
                "role_total": 3,
                "eura_pov": "flannel over a heavy tee is the move",
                "items": [
                    {
                        "slot": "outer",
                        "title": "CPO overshirt",
                        "brand": "Filson",
                        "price": "$180",
                        "image_url": "http://x/j.jpg",
                    }
                ],
            }
        ],
        "items": [{"title": "field jacket", "brand": "Barbour", "price": "$400", "origin": "gap", "image_url": ""}],
    }


# --------------------------------------------------------------------------- #
# pure render                                                                 #
# --------------------------------------------------------------------------- #
def test_render_is_a_self_contained_html_doc():
    html = render_feed_html(_feed(), who="marcus", taste="rugged-casual", owns=["denim jacket"])
    assert html.startswith("<!doctype") and html.rstrip().endswith("</html>")
    assert "<style>" in html and "http" not in html.split("<style>")[1].split("</style>")[0]  # inline css, no ext refs
    for token in (
        "marcus",
        "rugged-casual",
        "denim jacket",
        "Rugged-Casual Fall",
        "CPO overshirt",
        "field jacket",
        "Pieces",
    ):
        assert token in html


def test_render_blank_base_shows_eliciting():
    html = render_feed_html(_feed(), who="test_sim_blank", taste="", owns=[])
    assert "eliciting" in html  # no taste yet -> the cold-start label, not an empty header


def test_render_activity_panel_and_delta():
    hist = [
        {"kind": "feedback", "message": "less streetwear", "reply": "Got it."},
        {
            "kind": "drop",
            "reply": "Refreshed.",
            "delta": {"kept": 5, "new": 2, "dropped": 2, "new_items": [["item", "field jacket", "b"]]},
        },
    ]
    html = render_feed_html(_feed(), history=hist)
    assert "Activity" in html and "less streetwear" in html and "new 2" in html and "field jacket" in html


def test_bake_images_uses_injected_fetch_and_skips_missing_urls():
    items = [{"title": "a", "image_url": "http://x/1.jpg"}, {"title": "b", "image_url": ""}]
    baked = bake_images(items, lambda url: ("QUJD", "jpeg"))  # fake fetch -> base64 "ABC"
    assert baked == 1
    assert items[0]["image_b64"] == "data:image/jpeg;base64,QUJD"
    assert "image_b64" not in items[1]  # no url -> skipped, no crash
    html = render_feed_html({"looks": [], "items": items})
    assert "data:image/jpeg;base64,QUJD" in html  # the baked image reaches the card


# --------------------------------------------------------------------------- #
# Sandbox.view verb                                                           #
# --------------------------------------------------------------------------- #
def test_view_returns_note_when_no_feed_yet(tmp_path):
    sb, *_ = make_offline_sandbox(tmp_path, looks=load_sandbox_looks())
    sb.create("test_sim_v")
    out = sb.view("test_sim_v", write=False)
    assert out["html"] is None and "no feed" in out["note"]


def test_view_renders_persisted_feed_without_a_rebuild(tmp_path):
    # view must NOT fire a drop (no new search): it reads the persisted feed only.
    calls = {"n": 0}

    def counting(q, b, m, s, max_price=None):
        calls["n"] += 1
        return [
            {
                "product_id": q,
                "title": f"{q} item",
                "brand": "b",
                "price": "$1",
                "currency": "USD",
                "image_url": "",
                "product_url": "x",
                "source": "s",
                "extensions": [],
            }
        ][:m]

    sb, *_ = make_offline_sandbox(tmp_path, search_fn=counting, looks=load_sandbox_looks())
    sb.create("test_sim_v", taste_identity={"synthesized_anchor": "rugged"}, owns=["denim jacket"])
    asyncio.run(sb.feed("test_sim_v"))
    after = calls["n"]
    out = sb.view("test_sim_v", write=False)
    assert calls["n"] == after  # view didn't search
    assert out["html"].startswith("<!doctype") and "rugged" in out["html"] and "denim jacket" in out["html"]


def test_view_writes_a_file(tmp_path):
    sb, *_ = make_offline_sandbox(tmp_path, looks=load_sandbox_looks())
    sb.create("test_sim_v")
    asyncio.run(sb.feed("test_sim_v"))
    out = sb.view("test_sim_v", write=True, out_dir=tmp_path / "reports")
    p = Path(out["path"])
    assert p.exists() and p.suffix == ".html" and p.stat().st_size > 500


# --------------------------------------------------------------------------- #
# sandbox_view MCP tool                                                       #
# --------------------------------------------------------------------------- #
@pytest.fixture
def injected(tmp_path):
    sb, *_ = make_offline_sandbox(tmp_path / "state", looks=load_sandbox_looks())
    prev = mcp_server._sandbox_instance
    mcp_server._sandbox_instance = sb
    try:
        yield sb, tmp_path
    finally:
        mcp_server._sandbox_instance = prev


def test_view_tool_registered():
    names = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert "sandbox_view" in names


def test_view_tool_writes_board(injected):
    _sb, _tmp = injected
    mcp_server.sandbox_create("test_sim_v")
    asyncio.run(mcp_server.sandbox_feed("test_sim_v"))
    out = mcp_server.sandbox_view("test_sim_v", bake_images=False)
    assert "path" in out and out["path"].endswith(".html") and Path(out["path"]).exists()


def test_view_tool_bad_slug_returns_error(injected):
    out = mcp_server.sandbox_view("real_user", bake_images=False)
    assert "error" in out
