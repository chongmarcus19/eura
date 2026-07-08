"""Slice 1a: the shared Mart factory + the stable-drop / persistence contract.

Offline + deterministic (fake search_fn + fake need completer, raw_serpapi, with_taste off) —
no LLM, no SerpAPI, no DB. Proves:
  - build_mart stamps the canonical prod config (the two doors can't diverge, §6);
  - a first build produces a drop that serializes to the app response (product_id present);
  - hydrating a Mart from the persisted ledger serves the STORED drop WITHOUT rebuilding
    (CD #294 — the reason drop persistence is in Slice 1).

Run:  cd backend && pytest tests/test_mart_factory.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.app_feed import build_app_feed_response
from services.mart.mart_factory import (
    MART_BUDGET_TIER,
    MART_CONFIG,
    MART_LOOKS_COUNT,
    MART_STANDALONE_COUNT,
    build_mart,
)

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": ["flashy"],
    "owns": ["denim jacket"],
    "color_palette": {"undertone": "warm", "best_colors": ["olive", "rust"]},
}

_NEEDS = json.dumps(
    [
        {"category": "sneakers", "query": "white sneakers", "intent": "open", "origin": "gap", "rationale": "x"},
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "affinity", "rationale": "x"},
        {"category": "knitwear", "query": "wool sweater", "intent": "open", "origin": "enhancement", "rationale": "x"},
    ]
)


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title, source="brand.com", price="$80.00"):
    return {
        "product_id": f"pid-{source}-{title}",
        "title": title,
        "brand": title.split()[0],
        "price": price,
        "price_currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{title}",
        "source": source,
        "extensions": [],
    }


def _query_search(query, brands, max_results, start, max_price=None):
    cands = [
        _raw(f"{query} item", source="brand-a.com"),
        _raw(f"{query} alt", source="brand-b.com"),
    ]
    start = start or 0
    return cands[start : start + max_results] if max_results else cands[start:]


def _boom_search(*a, **k):
    raise AssertionError("search_fn must NOT be called when a stored drop is served")


def _offline_mart(**kw):
    return build_mart(
        dict(_PROFILE),
        looks=[],
        config="raw_serpapi",  # no brand gate / graph / judge -> deterministic offline
        standalone_count=3,
        with_taste=False,
        grade_looks=False,
        use_vision=False,
        resolve_links=False,
        need_completer=_const(_NEEDS),
        **kw,
    )


def test_factory_stamps_canonical_config():
    # build_mart(profile) with no overrides = the canonical prod config both doors share.
    mart = build_mart(dict(_PROFILE), looks=[])  # looks=[] to skip the look-set file read
    assert mart.config == MART_CONFIG
    assert mart.looks_count == MART_LOOKS_COUNT
    assert mart.standalone_count == MART_STANDALONE_COUNT
    assert mart.budget_tier == MART_BUDGET_TIER
    assert mart.resolve_links is True  # app wants real retailer buy-links


def test_first_build_produces_serializable_drop_with_product_ids():
    async def go():
        mart = _offline_mart(search_fn=_query_search)
        await mart.ensure_feed()
        data = build_app_feed_response(mart.feed, closet_size=4)
        assert data["closet_size"] == 4
        assert data["items"], "expected standalone picks in the drop"
        assert all(it["product_id"] for it in data["items"])
        assert data["page"] == 1 and data["has_more"] is False
        return data

    asyncio.run(go())


def test_persisted_drop_is_served_without_rebuild():
    async def go():
        # 1. first build -> persist the ledger
        mart = _offline_mart(search_fn=_query_search)
        await mart.ensure_feed()
        ledger = mart.snapshot()["ledger"]
        assert ledger.get("feed"), "the built drop must be in the persisted ledger"

        # 2. hydrate a fresh Mart from that ledger; its search_fn would BLOW UP if it rebuilt.
        mart2 = _offline_mart(search_fn=_boom_search, state=ledger)
        served = await mart2.ensure_feed()  # must serve stored, not rebuild
        assert served == mart.feed
        # and it still serializes to the same items
        d1 = build_app_feed_response(mart.feed)
        d2 = build_app_feed_response(mart2.feed)
        assert [i["product_id"] for i in d2["items"]] == [i["product_id"] for i in d1["items"]]

    asyncio.run(go())
