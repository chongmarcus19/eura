"""CD #233 item 1 — shop-path source quality.

The conversational shop path (recommend_products) surfaced pure-P2P resale listings
(a real brand via Poshmark/eBay/Grailed — wrong provenance, no affiliate attribution).
The fix runs the mart `_apply_source_quality` stage post-fetch, behind EURA_SHOP_SOURCE_
QUALITY, INDEPENDENT of the taste-reorder flag (source quality is a legitimacy concern,
not a taste one). Floor-backed: never empties a slot when resale is the only source.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec
import utils.config as cfg
from services.mart.harness.engine import Product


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


async def test_shop_drops_resale_when_cleaner_exists(monkeypatch):
    # A Poshmark reseller listing must not survive when a clean retailer of a real product
    # is available — even with taste-reorder OFF (source quality is independent, build req 2).
    products = [
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="poshmark.com"),
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),
        _prod("Noah Core Logo Tee", "Noah", source="noah.com"),
        _prod("Drake's Oxford Shirt", "Drake's", source="drakes.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("chore coat", taste_identity="workwear", resolve_links=False)
    sources = [c["source"] for c in cards]
    assert "poshmark.com" not in sources  # resale dropped
    assert cards, "expected a non-empty result"


async def test_shop_floor_keeps_resale_when_only_source(monkeypatch):
    # Every result is resale -> the floor keeps them rather than returning an empty feed.
    products = [
        _prod("Kapital Ring Coat", "Kapital", source="grailed.com"),
        _prod("Kapital Boro Vest", "Kapital", source="poshmark.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", True)

    cards = await rec.recommend_products("boro vest", taste_identity="workwear", resolve_links=False)
    assert len(cards) >= 1  # never emptied when resale is all that exists


async def test_shop_flag_off_keeps_resale(monkeypatch):
    # Flag OFF -> byte-identical to today: the resale listing is not dropped.
    products = [
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="poshmark.com"),
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),
        _prod("Noah Core Logo Tee", "Noah", source="noah.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("chore coat", taste_identity="workwear", resolve_links=False)
    assert "poshmark.com" in [c["source"] for c in cards]  # not dropped when off


async def test_shop_source_quality_independent_of_taste_reorder(monkeypatch):
    # Build req 2: source quality holds with taste-reorder ON too (the drop is not gated on it).
    # Needs >=3 clean items so the drop fires rather than the floor backfilling the resale.
    products = [
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="poshmark.com"),
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),
        _prod("Noah Core Logo Tee", "Noah", source="noah.com"),
        _prod("Drake's Oxford Shirt", "Drake's", source="drakes.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    cards = await rec.recommend_products("chore coat", taste_identity="workwear", resolve_links=False)
    assert "poshmark.com" not in [c["source"] for c in cards]
