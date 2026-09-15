"""A named brand keeps the fit hint out of the shop search string.

"find me zara pants" timed out: the knowledge-layer fit rule rewrote the query to
"mens zara pants straight fit", which Google Shopping has no results for — and a zero-result
SerpAPI search is its slowest (54s measured, against a 25s shop ceiling). With a named brand
the shop path sends the brand + garment only; the rule's excludes and fit guard still apply.
Unbranded queries are unchanged.

Run:  cd backend && pytest tests/test_shop_named_brand_fit_hint.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import services.mart.recommend as rec
import utils.config as cfg


def _raw(title):
    return {
        "product_id": title,
        "title": title,
        "brand": title.split()[0],
        "price": "$60.00",
        "currency": "USD",
        "image_url": "https://img/x.jpg",
        "product_url": f"https://zara.com/{title.replace(' ', '-')}",
        "source": "zara.com",
    }


def _run(monkeypatch, query, *, openweb):
    sent: list[str] = []

    def _fake_search(q, brands, num, start=0, max_price=None, **kw):
        sent.append(q)
        return [_raw("Zara Straight Fit Trousers"), _raw("Zara Wide Leg Pants"), _raw("Zara Chino Pants")]

    monkeypatch.setattr(rec, "_get_search_fn", lambda: _fake_search)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", openweb)
    import asyncio

    asyncio.run(rec.recommend_products(query, taste_identity="", resolve_links=False, gender="men"))
    assert sent, "expected a search call"
    return sent


@pytest.mark.parametrize("openweb", [True, False])
def test_named_brand_query_carries_no_fit_hint(monkeypatch, openweb):
    sent = _run(monkeypatch, "zara pants", openweb=openweb)
    assert all("straight fit" not in q.lower() for q in sent), sent
    assert any("zara" in q.lower() for q in sent)


def test_unbranded_query_still_gets_the_fit_hint(monkeypatch):
    sent = _run(monkeypatch, "navy chinos", openweb=True)
    assert any("straight fit" in q.lower() for q in sent), sent
