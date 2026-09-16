"""Concurrency: the shape `build_feed` actually runs in.

`build_feed` fans out needs at max_concurrency=8 and `runner.run_spec` resolves a search_fn per
need. So the production shape is N threads sharing one memoised retriever and one process-wide
limiter. The lifecycle tests assert those are SHARED; these assert the sharing does its job —
identity is not pacing, and a shared mutable retriever is not automatically a correct one.

This is the path the validation run never exercised, because it pinned a singleton by hand.
"""

from __future__ import annotations

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval import factory
from services.mart.retrieval.catalog_client import _TOKEN_CACHE, _RateLimiter
from services.mart.retrieval.catalog_retriever import CatalogRetriever

SUNSPEL = "gid://shopify/Shop/58821771316"


class _Graph:
    brands = {
        "sunspel": {"shopify_gid": SUNSPEL, "seller_class": "first_party"},
        "taylor_stitch": {"shopify_gid": "gid://shopify/Shop/2", "seller_class": "first_party"},
        "uniqlo": {},  # unmigrated -> Branch A
    }


def _product(title):
    return {
        "id": f"gid://p/{title}",
        "title": title,
        "variants": [
            {
                "price": {"amount": 15500, "currency": "USD"},
                "checkout_url": "https://us.sunspel.com/cart/1",
                "seller": {"name": "Sunspel US", "url": "https://us.sunspel.com"},
            }
        ],
    }


class _Client:
    """Thread-safe fake that records concurrent occupancy."""

    def __init__(self, products, limiter=None):
        self.products = products
        self.limiter = limiter
        self.calls = 0
        self.throttled = 0
        self.inside = 0
        self.max_inside = 0
        self._lock = threading.Lock()

    def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
        if self.limiter:
            self.limiter.acquire()
        with self._lock:
            self.calls += 1
            self.inside += 1
            self.max_inside = max(self.max_inside, self.inside)
        time.sleep(0.005)
        with self._lock:
            self.inside -= 1
        return list(self.products)


class _Serp:
    def __init__(self):
        self.calls = 0
        self._lock = threading.Lock()

    def search(self, query, brands, max_results, start, max_price=None, *, need_category=None):
        with self._lock:
            self.calls += 1
        return [{"title": "SerpAPI Row", "engine": "serpapi", "need_category": need_category}]


@pytest.fixture(autouse=True)
def _clean():
    factory.reset_cache()
    _TOKEN_CACHE.clear()
    yield
    factory.reset_cache()
    _TOKEN_CACHE.clear()


# --- the limiter has to actually pace, not merely be shared ----------------------------------


def test_shared_limiter_serialises_concurrent_callers():
    """THE fix. Eight callers against one limiter must be spaced, not simultaneous. A
    per-instance limiter passed the identity check and still let eight calls fire at once —
    the burst that threw 429 on 41 of 50 real calls."""
    interval = 0.02
    limiter = _RateLimiter(min_interval=interval)
    n = 8
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(lambda _: limiter.acquire(), range(n)))
    elapsed = time.monotonic() - t0
    # n acquisitions cost at least (n-1) intervals if genuinely serialised.
    assert elapsed >= interval * (n - 1) * 0.9, f"{n} calls took {elapsed:.3f}s — not paced"


def test_an_unshared_limiter_would_not_pace_them(monkeypatch):
    """The negative control. Without this the test above could pass for the wrong reason —
    e.g. if the executor happened to run serially."""
    interval = 0.02
    n = 8
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(lambda _: _RateLimiter(min_interval=interval).acquire(), range(n)))
    elapsed = time.monotonic() - t0
    assert elapsed < interval * (n - 1) * 0.9, "per-instance limiters unexpectedly serialised"


# --- the retriever under a build_feed-shaped fan-out -------------------------------------------


def test_concurrent_needs_share_one_retriever_and_count_every_one(monkeypatch):
    """Eight concurrent needs through the memoised retriever: no lost counts, and exactly one
    Catalog call per need. Counters are the number the tier decision rests on."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "hybrid")
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    client = _Client([_product(f"Linen Shirt {i}") for i in range(5)])
    r = CatalogRetriever(fallback_enabled=True, client=client, serpapi=_Serp(), graph=_Graph())

    n = 8
    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(lambda i: r.search(f"q{i}", ["sunspel"], 10, 0, need_category="shirts"), range(n)))

    assert r.stats["needs"] == n, f"lost counts: {r.stats['needs']} of {n}"
    assert client.calls == n
    assert r.stats["served_by_catalog"] == n
    assert r.stats_summary()["fallback_rate_pct"] == 0.0


def test_mixed_branches_under_concurrency_are_each_counted(monkeypatch):
    """A real feed is not homogeneous: some needs take Branch A (no GID), some are served, some
    fall back thin. Under concurrency every branch must still land on the right counter."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "hybrid")
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 3)
    monkeypatch.setattr("utils.config.EURA_CATALOG_ACCESSORIES_SERP", True)
    # R4 Pass B: pinned because this test asserts `serp.calls`, and tier 2 legitimately moves
    # Branch A needs off SerpAPI. Unpinned, the assertion silently depends on whether the developer
    # happens to have EURA_CATALOG_TIER2_UNGATED set in their .env — which is how a local override
    # turned into a phantom failure during this pass. Tier-2 routing has its own suite
    # (tests/test_catalog_tier2.py); this one owns the pre-tier-2 branch accounting.
    monkeypatch.setattr("utils.config.EURA_CATALOG_TIER2_UNGATED", False, raising=False)
    client = _Client([_product(f"Shirt {i}") for i in range(5)])
    serp = _Serp()
    r = CatalogRetriever(fallback_enabled=True, client=client, serpapi=serp, graph=_Graph())

    jobs = (
        [("sunspel", "shirts")] * 4  # served by Catalog
        + [("uniqlo", "shirts")] * 3  # Branch A: no catalog brand
        + [("sunspel", "accessories")] * 2  # Branch A: accessories rule
    )
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(lambda j: r.search("q", [j[0]], 10, 0, need_category=j[1]), jobs))

    assert r.stats["needs"] == 9
    assert r.stats["served_by_catalog"] == 4
    assert r.stats["no_catalog_brand"] == 3
    assert r.stats["accessories_routed_to_serpapi"] == 2
    assert client.calls == 4, "Branch A must spend no Catalog call"
    assert serp.calls == 5
    assert r.stats_summary()["fallback_rate_pct"] == pytest.approx(55.6, abs=0.2)


def test_limiter_is_engaged_on_the_real_client_path(monkeypatch):
    """Wires the limiter through the client the retriever actually calls, so a future refactor
    that drops `self._limiter.acquire()` from `search` fails here rather than in production."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "hybrid")
    monkeypatch.setattr("utils.config.EURA_CATALOG_MIN_SURVIVING", 1)
    interval = 0.02
    client = _Client([_product("Shirt")], limiter=_RateLimiter(min_interval=interval))
    r = CatalogRetriever(fallback_enabled=True, client=client, serpapi=_Serp(), graph=_Graph())
    n = 6
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=n) as ex:
        list(ex.map(lambda i: r.search(f"q{i}", ["sunspel"], 10, 0, need_category="shirts"), range(n)))
    elapsed = time.monotonic() - t0
    assert client.max_inside == 1, f"{client.max_inside} concurrent calls got through the limiter"
    assert elapsed >= interval * (n - 1) * 0.9
