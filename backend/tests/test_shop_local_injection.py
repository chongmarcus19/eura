"""CD board id 52 — conversational (in-chat) shop path local injection.

recommend_products (the conversational shop funnel) never consulted local_products; it went
straight to SerpAPI. This wires the SAME feed seam (feed_hook.augment_search_fn) into the
recommend.py engine call, behind the SEPARATE flag SHOPIFY_SHOP_LOCAL_ENABLED (feed flips first,
voice path second) with an EXPLICIT SERP_LEADS policy (local competes on merit, no positional
advantage). These tests assert the wiring at the search_fn seam: flag ON -> the fn reaching the
engine is augmented (local appended, serp leads); flag OFF -> the bare fn (byte-identical to today).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec
import utils.config as cfg


def _serp_row():
    return {
        "product_id": "serp_1",
        "title": "Some Sweater",
        "brand": "Gap",
        "price": "$50.00",
        "currency": "USD",
        "source": "gap.com",
        "product_url": "https://gap.com/x",
        "image_url": "https://img/y.jpg",
    }


def _local_row():
    return {
        "product_id": "shopify_noah_1",
        "title": "Merino Crewneck",
        "brand": "Noah",
        "price": "$120.00",
        "currency": "USD",
        "source": "Noah",
        "product_url": "https://noahny.com/products/x",
        "image_url": "https://img/x.jpg",
    }


def _wire(monkeypatch, *, flag: bool):
    """Patch the engine to CAPTURE the search_fn it receives, stub the base SerpAPI fn + the local
    query, and set the shop flag. Returns the captured-fn holder."""
    captured: dict = {}

    def fake_engine(spec, config, search_fn, **kw):
        captured["fn"] = search_fn
        return []

    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", fake_engine)
    monkeypatch.setattr(rec, "_get_search_fn", lambda: lambda q, b, mr, off=0, *, max_price=None, **k: [_serp_row()])
    monkeypatch.setattr("services.shopify.query.query_local_products", lambda spec, **kw: [_local_row()])
    monkeypatch.setattr(cfg, "SHOPIFY_SHOP_LOCAL_ENABLED", flag)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)  # keep the single steered path
    return captured


async def test_shop_local_injected_serp_leads_when_flag_on(monkeypatch):
    captured = _wire(monkeypatch, flag=True)
    await rec.recommend_products("merino crewneck sweater", taste_identity="streetwear", resolve_links=False)
    out = captured["fn"]("merino crewneck sweater", [], 5)
    ids = [r["product_id"] for r in out]
    assert "shopify_noah_1" in ids  # local injected on the conversational path
    assert ids[-1] == "shopify_noah_1"  # SERP_LEADS -> serp first, local appended (no positional advantage)


async def test_shop_local_absent_when_flag_off(monkeypatch):
    captured = _wire(monkeypatch, flag=False)
    await rec.recommend_products("merino crewneck sweater", taste_identity="streetwear", resolve_links=False)
    out = captured["fn"]("merino crewneck sweater", [], 5)
    assert [r["product_id"] for r in out] == ["serp_1"]  # bare search_fn, byte-identical to today
