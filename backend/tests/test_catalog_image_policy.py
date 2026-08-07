"""Catalog images are never downloaded into a saved report.

Shopify's usage guidelines, quoted verbatim: "Images may only be used in connection with the
related merchant's product listing and must be rendered in real-time (not downloaded to
servers)." Base64-baking into a saved report is downloading to a server, and the report
persists indefinitely.

The first hybrid VALIDATION RUN would have been the first violation, because a validation
round produces reports. Marcus's legal read is still open; until it lands the safe direction
is not to fetch.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def _fake_fetch(monkeypatch, calls):
    def _fetch(url):
        calls.append(url)
        return (b"\xff\xd8\xff", "jpeg")

    monkeypatch.setattr("services.mart.harness.preview.fetch_image_bytes", _fetch)
    monkeypatch.setattr("services.mart.harness.preview.downscale_image", lambda data, max_px=None: None)


def test_catalog_rows_are_never_fetched(monkeypatch):
    from mart_mcp.server import _embed_images

    calls: list[str] = []
    _fake_fetch(monkeypatch, calls)
    items = [{"engine": "catalog", "image_url": "https://cdn.shopify.com/x.jpg", "title": "Linen Shirt"}]
    _embed_images(items)
    assert calls == [], "a Catalog image must not be downloaded to the server"
    assert "image_b64" not in items[0]
    assert items[0]["image_url"] == "https://cdn.shopify.com/x.jpg"  # the URL still travels


def test_serpapi_rows_still_bake(monkeypatch):
    """SerpAPI thumbnails are hotlink-protected and 403 without baking (board #69). The
    constraint is Shopify's, so it must not degrade the SerpAPI path."""
    from mart_mcp.server import _embed_images

    calls: list[str] = []
    _fake_fetch(monkeypatch, calls)
    items = [{"engine": "serpapi", "image_url": "https://encrypted-tbn.gstatic.com/x", "title": "Jacket"}]
    _embed_images(items)
    assert calls == ["https://encrypted-tbn.gstatic.com/x"]
    assert items[0]["image_b64"].startswith("data:image/")


def test_rows_with_no_engine_field_still_bake(monkeypatch):
    """Pre-existing rows and local-index rows carry no engine field. The check must not
    silently stop baking for everything that predates provenance."""
    from mart_mcp.server import _embed_images

    calls: list[str] = []
    _fake_fetch(monkeypatch, calls)
    items = [{"image_url": "https://img/x.jpg", "title": "Legacy Row"}]
    _embed_images(items)
    assert calls == ["https://img/x.jpg"]


def test_mixed_pool_bakes_only_the_serpapi_half(monkeypatch):
    """Branch B produces exactly this: one need, both engines."""
    from mart_mcp.server import _embed_images

    calls: list[str] = []
    _fake_fetch(monkeypatch, calls)
    items = [
        {"engine": "catalog", "image_url": "https://cdn.shopify.com/a.jpg"},
        {"engine": "serpapi", "image_url": "https://gstatic/b.jpg"},
    ]
    _embed_images(items)
    assert calls == ["https://gstatic/b.jpg"]
