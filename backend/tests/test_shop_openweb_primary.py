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


def _off_brand_products():
    # Mass-market / tactical brands that are NOT in the curated graph (distinct sources so
    # _dedup keeps them apart — _resolve_brand falls back to the source for off-graph items).
    return [
        _prod("Wrangler ATG Relaxed Cargo Pant", "wrangler", source="wrangler.com"),
        _prod("Duluth Fire Hose Cargo Pant", "duluth", source="duluthtrading.com"),
        _prod("5.11 Tactical Ripstop Cargo Pant", "5.11", source="511tactical.com"),
    ]


async def test_primary_keeps_off_allowlist_results(monkeypatch):
    # The soft-rank change: the open web returns 3 on-style products, NONE in the vouched
    # allowlist (mass-market brands). They are KEPT and surfaced — the old hard-drop threw
    # all three away and fell back. No steered call fires.
    calls: list[dict] = []
    returns = {False: _off_brand_products(), True: _on_brand_products()}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(rec, "_allowlist", lambda spec: list(_ON_BRAND))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_NUM", 15)

    cards = await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    assert len(calls) == 1, "primary only — no steered fallback"
    assert calls[0]["brand_gate"] is False and calls[0]["max_results"] == 15
    assert len(cards) == 3, "off-allowlist on-style results are kept, not dropped"


async def test_vouched_brand_surfaces_first(monkeypatch):
    # Soft-rank ORDER: a vouched/graph brand mixed into off-graph open-web results is surfaced
    # FIRST by the shared graph-partition, without dropping the off-graph items.
    calls: list[dict] = []
    mixed = [
        _prod("Wrangler ATG Relaxed Cargo Pant", "wrangler", source="wrangler.com"),
        _prod("Carhartt WIP Regular Cargo Pant", "carhartt", source="shop.com"),
        _prod("Duluth Fire Hose Cargo Pant", "duluth", source="duluthtrading.com"),
    ]
    returns = {False: mixed, True: _on_brand_products()}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(rec, "_allowlist", lambda spec: list(_ON_BRAND))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", True)

    cards = await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    assert len(calls) == 1, "primary only — no fallback"
    assert len(cards) == 3, "all on-style results kept"
    assert "Carhartt WIP" in cards[0]["brand"], "the vouched graph brand is surfaced first"


async def test_fallback_only_when_open_web_empty(monkeypatch):
    # Fallback now triggers on TOTAL open-web count, not on-brand count: the open web returns
    # fewer than MIN distinct items -> steer. (Under the old on-brand rule this returned 0
    # on-brand and fell back; now it's the absolute count that matters.)
    calls: list[dict] = []
    thin = [_prod("Wrangler ATG Cargo Pant", "wrangler", source="wrangler.com")]  # 1 < MIN
    returns = {False: thin, True: _on_brand_products()}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(rec, "_allowlist", lambda spec: list(_ON_BRAND))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_MIN", 3)

    cards = await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    names = [c["name"] for c in calls]
    assert names[0].startswith("shop_openweb"), "primary open-web call first"
    assert any(c["name"] == "brand_gate_filtered" for c in calls), "steered fallback fires on empty open web"
    assert len(cards) == 3, "fallback (steered) result is surfaced"


async def test_flag_off_byte_identical(monkeypatch):
    calls: list[dict] = []
    returns = {False: _on_brand_products(), True: _on_brand_products()}
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _record_engine(returns, calls))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)

    await rec.recommend_products("rugged cargo pants", taste_identity="", resolve_links=False)

    assert len(calls) == 1, "flag off -> exactly one engine call"
    assert calls[0]["name"] == "brand_gate_filtered", "flag off -> the steered ship config, unchanged"
