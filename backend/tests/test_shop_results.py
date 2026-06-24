"""Behavior tests for the shop-results render tools (mart_mcp): resolve → template fill
→ list/view/get. Stash JSONs are written directly (no eura_mcp/DB/torch import) and
_SHOP_DIR is redirected to a tmp dir, so the suite stays light and offline (images are
data-URIs, no SerpAPI). Covers the surface board #126/#129 added.

Run:  cd backend && pytest tests/test_shop_results.py -q
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import mart_mcp.server as ms

# 1x1 PNG data-URI — fetch_image_bytes decodes it without network.
_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _stash(query: str, brands: list[str]) -> dict:
    return {
        "ts": "2026-06-23T00:00:00Z",
        "user_id": "test_render",
        "query": query,
        "budget_max": 300,
        "shop_grade": {
            "count": 2,
            "all_have_image": True,
            "all_have_url": True,
            "all_in_budget": True,
            "brands": brands,
        },
        "response": "Here are two.",
        "products": [
            {
                "title": f"{brands[0]} Field Jacket",
                "brand": brands[0],
                "price": "$240",
                "source": "x.com",
                "product_url": "https://shop/1",
                "image_b64": _PNG,
            },
            {
                "title": f"{brands[1]} Jacket",
                "brand": brands[1],
                "price": "$295",
                "source": "y.com",
                "product_url": "https://shop/2",
                "image_b64": _PNG,
            },
        ],
    }


def _write(d: Path, name: str, stash: dict, mtime: float | None = None) -> Path:
    p = d / name
    p.write_text(json.dumps(stash), encoding="utf-8")
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


@pytest.fixture
def shop_dir(tmp_path, monkeypatch):
    """Redirect the tools' _SHOP_DIR to an isolated tmp dir (never touch real evals/shop/)."""
    d = tmp_path / "shop"
    d.mkdir()
    monkeypatch.setattr(ms, "_SHOP_DIR", d)
    return d


def _tool(name):
    return ms.mcp._tool_manager.get_tool(name).fn


# --- resolution -----------------------------------------------------------------


def test_resolve_newest_named_partial_missing(shop_dir):
    _write(shop_dir, "shop_a.json", _stash("alpha", ["A1", "A2"]), mtime=1000)
    _write(shop_dir, "shop_b.json", _stash("bravo", ["B1", "B2"]), mtime=2000)
    assert ms._resolve_shop(None).name == "shop_b.json"  # newest by mtime
    assert ms._resolve_shop("shop_a.json").name == "shop_a.json"  # exact
    assert ms._resolve_shop("_a").name == "shop_a.json"  # partial glob
    assert ms._resolve_shop("nope") is None


def test_resolve_empty_dir(shop_dir):
    assert ms._resolve_shop(None) is None


# --- template fill (board #129) -------------------------------------------------


def test_shop_html_fills_template(shop_dir):
    html = ms._shop_html(_stash("navy field jacket", ["Filson", "Wax London"]))
    assert "navy field jacket" in html  # $query
    assert "https://shop/1" in html and "https://shop/2" in html  # $url per card
    assert html.count('class="card"') == 2  # $cards
    assert "data:image/png;base64" in html  # $img baked
    assert ".grid{" in html  # template CSS rendered
    assert "Filson, Wax London" in html  # $grade brands


# --- tools ----------------------------------------------------------------------


def test_get_shop_results_newest_with_images(shop_dir):
    _write(shop_dir, "shop_x.json", _stash("jacket", ["Filson", "Barbour"]))
    g = _tool("get_shop_results")()  # newest by default
    assert g["name"] == "shop_x.json"
    assert "data:image" in g["html"] and "https://shop/1" in g["html"]
    assert isinstance(g["kb"], int)


def test_get_shop_results_missing(shop_dir):
    out = _tool("get_shop_results")()
    assert "error" in out


def test_view_shop_results_returns_images(shop_dir):
    from mcp.server.fastmcp import Image

    _write(shop_dir, "shop_x.json", _stash("jacket", ["Filson", "Barbour"]))
    board = _tool("view_shop_results")()
    images = [x for x in board if isinstance(x, Image)]
    assert len(images) == 2  # one per product
    assert any(isinstance(x, str) and "https://shop/1" in x for x in board)  # URL in a caption


def test_view_shop_results_missing_is_graceful(shop_dir):
    board = _tool("view_shop_results")()
    assert len(board) == 1 and isinstance(board[0], str)  # a "no shop results" line, no crash


def test_list_shop_results_newest_first(shop_dir):
    _write(shop_dir, "shop_a.json", _stash("alpha", ["A1", "A2"]), mtime=1000)
    _write(shop_dir, "shop_b.json", _stash("bravo", ["B1", "B2"]), mtime=2000)
    lst = _tool("list_shop_results")()
    names = [r["name"] for r in lst["shop_results"]]
    assert names == ["shop_b.json", "shop_a.json"]  # newest first
    assert lst["shop_results"][0] == {
        "name": "shop_b.json",
        "query": "bravo",
        "budget_max": 300,
        "n": 2,
        "user_id": "test_render",
        "ts": "2026-06-23T00:00:00Z",
    }
