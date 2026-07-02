"""Board Commerce R2 Problem 1 — open-web-primary with brand post-filter.

The steered shop query appends a brand OR-list ("BrandA" OR "BrandB" ...), and Google
Shopping ranks hard on that disjunction — drowning the user's style terms (a "rugged cargo
pants" ask returns any pants from those brands). Behind EURA_SHOP_OPENWEB_PRIMARY, the shop
path now fires the style query open-web (NO OR-list, num=EURA_SHOP_OPENWEB_NUM), post-filters
the wider result set against the same brand allowlist, and falls back to the steered query
only when fewer than EURA_SHOP_OPENWEB_MIN distinct on-brand items survive.

These tests pin: (1) the primary call drops the OR-list AND keeps the style adjective;
(2) the primary result is used when enough on-brand items survive; (3) the steered fallback
fires when they don't; (4) open/thin categories (no allowlist) never fall back; (5) the flag
OFF is byte-identical to the single steered call.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec
import utils.config as cfg
from services.mart.harness.engine import Product, resolve_config


def _raw(title, brand, price="$120.00", source="shop.com"):
    return {
        "product_id": title,
        "title": title,
        "brand": brand,
        "price": price,
        "currency": "USD",
        "image_url": "https://img/x.jpg",
        "product_url": f"https://{source}/{title.replace(' ', '-')}",
        "source": source,
        "rating": 4.5,
        "reviews": 100,
    }


def _prod(title, brand, **kw):
    return Product.from_raw(_raw(title, brand, **kw))


# Three distinct in-graph brands (all confirmed present in the curated graph) so the
# post-filter keeps them AND _dedup treats them as distinct picks (distinct brand keys).
_ON_BRAND = ["carhartt_wip", "bonobos", "amazon_essentials"]


def _on_brand_products():
    return [
        _prod("Carhartt WIP Regular Cargo Pant", "shop.com"),
        _prod("Bonobos Stretch Washed Chino", "shop.com"),
        _prod("Amazon Essentials Straight Chino", "shop.com"),
    ]


# --- Test 1: the behavioral core — primary call drops the OR-list, keeps adjectives ------


async def test_primary_openweb_drops_or_list(monkeypatch):
    # Do NOT patch the engine: run the real engine with a fake search_fn so we observe the
    # exact (query, brands, num) that hits SerpAPI on the primary path.
    calls: list[dict] = []

    def _fake_search(query, brands, num, start=0, max_price=None):
        calls.append({"query": query, "brands": brands, "num": num})
        # Return the on-brand set so >= MIN survive and no fallback fires (one call).
        return [
            _raw(t, "shop.com")
            for t in (
                "Carhartt WIP Regular Cargo Pant",
                "Bonobos Stretch Washed Chino",
                "Amazon Essentials Straight Chino",
            )
        ]

    monkeypatch.setattr(rec, "_search_fn", _fake_search)
    monkeypatch.setattr(rec, "_allowlist", lambda spec: list(_ON_BRAND))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_NUM", 15)

    await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    assert calls, "expected a search call"
    primary = calls[0]
    assert primary["brands"] is None, "primary open-web call must NOT carry the brand OR-list"
    assert primary["num"] == 15, "primary call must fetch EURA_SHOP_OPENWEB_NUM"
    assert "rugged" in primary["query"].lower(), "the style adjective must reach SerpAPI"
    assert len(calls) == 1, "enough on-brand survived -> no steered fallback call"


# --- Integration through recommend_products: patch the engine, assert which path fired ---


def _record_engine(returns_by_gate, calls):
    """Fake run_spec_through_engine that records the resolved config per call and returns a
    product list keyed by whether the config is the open-web (brand_gate False) or the
    steered ship config (brand_gate True)."""

    def _fake(spec, config, search_fn, **kw):
        rc = resolve_config(config)
        calls.append({"name": rc.name, "brand_gate": rc.brand_gate, "max_results": rc.max_results})
        return list(returns_by_gate[rc.brand_gate])

    return _fake


async def test_primary_used_when_enough_survive(monkeypatch):
    calls: list[dict] = []
    returns = {False: _on_brand_products(), True: _on_brand_products()}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(rec, "_allowlist", lambda spec: list(_ON_BRAND))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_NUM", 15)

    cards = await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    assert len(calls) == 1, "only the open-web call should fire"
    assert calls[0]["brand_gate"] is False and calls[0]["max_results"] == 15
    assert cards, "primary result surfaced"


async def test_fallback_when_thin(monkeypatch):
    calls: list[dict] = []
    # Open web returns only 1 on-brand item (+2 off-graph, dropped by the post-filter) ->
    # fewer than MIN survive -> the steered fallback fires and its result is returned.
    thin_open = [
        _prod("Carhartt WIP Regular Cargo Pant", "shop.com"),
        _prod("5.11 Tactical Ripstop Cargo Pant", "amazon.com"),
        _prod("Rothco Vintage Cargo Pant", "walmart.com"),
    ]
    steered = _on_brand_products()
    returns = {False: thin_open, True: steered}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(rec, "_allowlist", lambda spec: list(_ON_BRAND))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_MIN", 3)

    cards = await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    names = [c["name"] for c in calls]
    assert names[0].startswith("shop_openweb"), "primary open-web call first"
    assert any(c["name"] == "brand_gate_filtered" for c in calls), "steered fallback must fire"
    assert len(cards) == 3, "fallback (steered) result is surfaced"


async def test_open_category_no_allowlist_no_fallback(monkeypatch):
    calls: list[dict] = []
    # allow is None (open/thin category) -> no post-filter, no fallback even with <MIN items.
    returns = {False: [_prod("Some Obscure Brand Cargo Pant", "shop.com")], True: _on_brand_products()}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(rec, "_allowlist", lambda spec: None)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", True)

    cards = await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    assert len(calls) == 1 and calls[0]["brand_gate"] is False, "open-web only, no steered fallback"
    assert cards, "open-web result surfaced unfiltered"


async def test_flag_off_byte_identical(monkeypatch):
    calls: list[dict] = []
    returns = {False: _on_brand_products(), True: _on_brand_products()}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)

    await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    assert len(calls) == 1, "flag off -> exactly one engine call"
    assert calls[0]["name"] == "brand_gate_filtered", "flag off -> the steered ship config, unchanged"
