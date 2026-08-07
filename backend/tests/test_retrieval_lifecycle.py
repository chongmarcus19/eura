"""Instance lifecycle: pacing, token and counters must be process-scoped, not per-object.

Three defects found by pre-PR review, all invisible to the rest of the suite and all masked by
the validation run (which pinned a singleton retriever and so never exercised the real path).

`runner.run_spec` resolves a search_fn PER NEED when the caller injects none, and `build_feed`
runs needs concurrently at max_concurrency=8. So "one object per need" is the real production
shape, and anything cached on the instance is effectively not cached at all.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval import factory
from services.mart.retrieval.catalog_client import _SHARED_LIMITER, _TOKEN_CACHE, CatalogClient


@pytest.fixture(autouse=True)
def _clean():
    factory.reset_cache()
    _TOKEN_CACHE.clear()
    yield
    factory.reset_cache()
    _TOKEN_CACHE.clear()


# --- pacing -------------------------------------------------------------------------------


def test_every_client_shares_one_rate_limiter():
    """Shopify's limit is per ACCOUNT. A per-instance limiter means eight concurrent needs pace
    independently against one account — the exact burst that threw 429 on 41 of 50 probe calls."""
    a, b = CatalogClient("id", "secret"), CatalogClient("id", "secret")
    assert a._limiter is b._limiter
    assert a._limiter is _SHARED_LIMITER


def test_an_injected_limiter_still_wins():
    """Tests must be able to opt out of real pacing without waiting 0.55s per call."""

    class _NoWait:
        def acquire(self):
            return None

    c = CatalogClient("id", "secret", limiter=_NoWait())
    assert c._limiter is not _SHARED_LIMITER


# --- token --------------------------------------------------------------------------------


class _Resp:
    def __init__(self, payload):
        self.status_code = 200
        self._p = payload
        self.text = ""

    def json(self):
        return self._p


class _CountingSession:
    def __init__(self):
        self.token_calls = 0

    def post(self, url, json=None, headers=None, timeout=None):
        if "auth/access_token" in url:
            self.token_calls += 1
            return _Resp({"access_token": f"tok{self.token_calls}", "expires_in": 3600})
        return _Resp({})


def test_token_is_cached_across_client_instances():
    """A 60-minute account credential cached per object means a fresh exchange per need —
    seven extra round trips on a seven-need feed, each one a chance to fail."""
    s1, s2 = _CountingSession(), _CountingSession()
    assert CatalogClient("id", "secret", session=s1).token() == "tok1"
    assert CatalogClient("id", "secret", session=s2).token() == "tok1"  # cached, not re-fetched
    assert s2.token_calls == 0


def test_different_credentials_do_not_share_a_token():
    """Two credential sets in one process (a test and the real one) must not read each
    other's token."""
    s1, s2 = _CountingSession(), _CountingSession()
    CatalogClient("id-a", "secret", session=s1).token()
    CatalogClient("id-b", "secret", session=s2).token()
    assert s1.token_calls == 1 and s2.token_calls == 1


# --- retriever identity + counters ----------------------------------------------------------


def test_retriever_is_memoised_so_counters_accumulate(monkeypatch):
    """The counters live on the instance. One retriever per need made stats_summary per-need,
    which is useless as the measurement the tier decision depends on."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "hybrid")
    assert factory.get_retriever() is factory.get_retriever()


def test_flag_flip_still_takes_effect_without_a_restart(monkeypatch):
    """Memoised per ENGINE VALUE, not memoised outright — otherwise rollback would need a
    redeploy, which is the one thing the flag exists to avoid."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "hybrid")
    hybrid = factory.get_retriever()
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "serpapi")
    assert factory.get_retriever() is not hybrid
    assert factory.get_retriever().name == "serpapi"


def test_hybrid_and_catalog_are_separate_instances(monkeypatch):
    """They differ in fallback_enabled; sharing one would silently disable fallback."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "hybrid")
    hybrid = factory.get_retriever()
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "catalog")
    catalog = factory.get_retriever()
    assert hybrid is not catalog
    assert hybrid.fallback_enabled and not catalog.fallback_enabled


# --- the shop path's own cache ----------------------------------------------------------------


def test_shop_search_fn_cache_is_keyed_on_the_engine(monkeypatch):
    """recommend._get_search_fn caches in a module global built once per process. A plain
    is-None check would pin whichever engine was live at the first coaching turn and ignore
    the flag until restart — rollback failing on the voice surface, where a bad engine is
    most visible."""
    import services.mart.recommend as rec

    monkeypatch.setattr(rec, "_search_fn", None)
    monkeypatch.setattr(rec, "_search_fn_engine", "")
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "serpapi")
    first = rec._get_search_fn()
    assert rec._get_search_fn() is first  # stable while the flag is stable

    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "hybrid")
    assert rec._get_search_fn() is not first  # flag flip is honoured
