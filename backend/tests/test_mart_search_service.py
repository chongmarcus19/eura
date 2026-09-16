"""Unit tests for SearchService timeout + failure handling.

Covers the live-user correctness fix: the SerpAPI timeout is configurable
(default 15s, was a hardcoded 3s), transient timeouts are RETRIED (default 2
extra attempts) so one slow Google Shopping response doesn't return an empty
feed, and on a real failure the service returns an EMPTY list rather than mock
placeholder products — mock is reserved strictly for the no-API-key dev path.
With a real key set, a live user must never be shown fake "Premium Quality"
items linking to brand homepages.

Fully offline: requests.get is monkeypatched, so no SerpAPI call is made.

Run:  cd backend && pytest tests/test_mart_search_service.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
import requests

from services.mart import search_service
from services.mart.search_service import SearchService


@pytest.fixture(autouse=True)
def _fresh_false_empty_memory():
    """The no_cache memory is process-wide by design; a test must not inherit another's false empty."""
    search_service._FALSE_EMPTY_AT.clear()
    yield
    search_service._FALSE_EMPTY_AT.clear()


def test_timeout_defaults_to_fifteen_seconds(monkeypatch):
    monkeypatch.delenv("SERPAPI_TIMEOUT", raising=False)
    svc = SearchService(api_key="test-key")
    assert svc.timeout == 15.0


def test_timeout_reads_env_var(monkeypatch):
    monkeypatch.setenv("SERPAPI_TIMEOUT", "25")
    svc = SearchService(api_key="test-key")
    assert svc.timeout == 25.0


def test_timeout_explicit_arg_overrides_env(monkeypatch):
    monkeypatch.setenv("SERPAPI_TIMEOUT", "25")
    svc = SearchService(api_key="test-key", timeout=4.5)
    assert svc.timeout == 4.5


def test_invalid_env_timeout_falls_back_to_fifteen(monkeypatch):
    monkeypatch.setenv("SERPAPI_TIMEOUT", "not-a-number")
    svc = SearchService(api_key="test-key")
    assert svc.timeout == 15.0


def test_configured_timeout_is_passed_to_requests(monkeypatch):
    """The configured timeout must reach the actual HTTP call, not the old 3s."""
    captured: dict[str, object] = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"shopping_results": []}

    def _fake_get(url, params=None, timeout=None):
        captured["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr(search_service.requests, "get", _fake_get)
    svc = SearchService(api_key="test-key", timeout=12.0)
    svc.search_products(query="white t-shirt")
    # (connect, read): the read budget is the configured one; connect fails fast.
    assert captured["timeout"] == (search_service._CONNECT_TIMEOUT_S, 12.0)


def test_timeout_returns_empty_not_mock(monkeypatch):
    """A simulated timeout (with a real key set) returns [] — never mock products."""

    def _raise_timeout(url, params=None, timeout=None):
        raise requests.exceptions.Timeout("simulated SerpAPI timeout")

    monkeypatch.setattr(search_service.requests, "get", _raise_timeout)
    svc = SearchService(api_key="test-key", timeout=1.0, max_retries=0)
    results = svc.search_products(query="white leather sneakers")
    assert results == []


def test_request_exception_returns_empty_not_mock(monkeypatch):
    """Any RequestException (not just timeout) returns [] rather than placeholders."""

    def _raise_conn(url, params=None, timeout=None):
        raise requests.exceptions.ConnectionError("simulated connection drop")

    monkeypatch.setattr(search_service.requests, "get", _raise_conn)
    svc = SearchService(api_key="test-key", max_retries=0)
    results = svc.search_products(query="brown suede chelsea boot")
    # Must NOT be the 3-item mock board the no-key path returns.
    assert results == []


def test_no_api_key_still_returns_mock_for_dev(monkeypatch):
    """The dev affordance is preserved: with NO key, mock data is returned so the
    pipeline is wire-testable offline. This is the ONLY remaining mock path."""
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    svc = SearchService(api_key=None)
    results = svc.search_products(query="anything")
    assert len(results) > 0
    assert all(p["product_id"].startswith("mock-") for p in results)


def test_parse_product_collects_all_thumbnail_shapes():
    parsed = SearchService(api_key="x")._parse_product(
        {
            "title": "Gallery product",
            "thumbnail": "https://img/primary.jpg",
            "thumbnails": ["https://img/primary.jpg", {"url": "https://img/side.jpg"}],
            "serpapi_thumbnails": [{"thumbnail": "https://img/back.jpg"}],
        }
    )
    assert parsed["image_url"] == "https://img/primary.jpg"
    assert parsed["image_urls"] == [
        "https://img/primary.jpg",
        "https://img/side.jpg",
        "https://img/back.jpg",
    ]


# --- retry on transient timeout (the live-feed reliability fix) -----------------


def _results_resp():
    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"shopping_results": [{"product_id": "p1", "title": "A Sweater", "source": "shop.com"}]}

    return _Resp()


def test_retry_defaults_to_two(monkeypatch):
    monkeypatch.delenv("SERPAPI_MAX_RETRIES", raising=False)
    assert SearchService(api_key="test-key").max_retries == 2


def test_retry_succeeds_after_transient_timeout(monkeypatch):
    """A timeout on the first attempt is retried; the second attempt's results are
    returned (a single slow response no longer empties the feed)."""
    monkeypatch.setattr(search_service.time, "sleep", lambda *_: None)  # no real backoff
    calls = {"n": 0}

    def _flaky_get(url, params=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.exceptions.Timeout("transient")
        return _results_resp()

    monkeypatch.setattr(search_service.requests, "get", _flaky_get)
    svc = SearchService(api_key="test-key", max_retries=2)
    results = svc.search_products(query="a knit")
    assert calls["n"] == 2  # retried once, then succeeded
    assert len(results) == 1 and results[0]["product_id"] == "p1"


def test_retries_exhausted_returns_empty(monkeypatch):
    """Every attempt times out -> [] after max_retries + 1 tries (never mock)."""
    monkeypatch.setattr(search_service.time, "sleep", lambda *_: None)
    calls = {"n": 0}

    def _always_timeout(url, params=None, timeout=None):
        calls["n"] += 1
        raise requests.exceptions.Timeout("persistent")

    monkeypatch.setattr(search_service.requests, "get", _always_timeout)
    svc = SearchService(api_key="test-key", max_retries=2)
    assert svc.search_products(query="x") == []
    assert calls["n"] == 3  # 1 initial + 2 retries


# --- max_price budget cap (google_shopping engine; must be an integer) -----------


def _capture_params(monkeypatch):
    captured: dict = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"shopping_results": []}

    def _fake_get(url, params=None, timeout=None):
        if not captured:  # the FIRST request; a no-results fallback must not overwrite it
            captured.update(params or {})
        return _Resp()

    monkeypatch.setattr(search_service.requests, "get", _fake_get)
    return captured


def test_max_price_uses_google_shopping_engine_coerced_to_int(monkeypatch):
    """A float ceiling (120.0) must be coerced to int — SerpAPI 400s on a float."""
    captured = _capture_params(monkeypatch)
    SearchService(api_key="k", max_retries=0).search_products(query="knit", max_price=120.0)
    assert captured.get("engine") == "google_shopping"
    assert captured.get("max_price") == 120 and isinstance(captured["max_price"], int)
    assert "tbm" not in captured  # legacy endpoint dropped when capping


def test_no_max_price_keeps_legacy_engine(monkeypatch):
    """Default path unchanged: legacy tbm=shop, no engine/max_price params."""
    captured = _capture_params(monkeypatch)
    SearchService(api_key="k", max_retries=0).search_products(query="knit")
    assert captured.get("tbm") == "shop"
    assert "engine" not in captured and "max_price" not in captured


# --- Google Shopping's transient "no results" on the max_price engine (Mart short drops) ----


def _scripted_get(monkeypatch, responses):
    """requests.get returning each JSON body in turn; records (params, timeout) per call."""
    calls: list[dict] = []

    class _Resp:
        def __init__(self, body):
            self._body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self._body

    def _fake_get(url, params=None, timeout=None):
        calls.append({"params": dict(params or {}), "timeout": timeout})
        return _Resp(responses[len(calls) - 1])

    monkeypatch.setattr(search_service.requests, "get", _fake_get)
    return calls


_NO_RESULTS = {"error": "Google hasn't returned any results for this query.", "shopping_results": []}


def _row(pid, price, extracted=None):
    row = {"product_id": pid, "title": f"Boot {pid}", "source": "shop.com", "price": price}
    if extracted is not None:
        row["extracted_price"] = extracted
    return row


def test_budget_engine_no_results_recovers_through_legacy_endpoint_within_budget(monkeypatch):
    """THE BUG: an intermittent HTTP-200 "no results" on google_shopping+max_price emptied a Mart
    need, so the drop shipped 3-6 cards. Recover once via tbm=shop and apply the cap locally."""
    calls = _scripted_get(
        monkeypatch,
        [
            _NO_RESULTS,
            {
                "shopping_results": [
                    _row("over", "$450.00", 450.0),
                    _row("in1", "$199.00", 199.0),
                    _row("in2", "$1,00.00"),  # no extracted_price -> parsed from the string
                    _row("unpriced", ""),  # unknown price never passes a budget
                ]
            },
        ],
    )
    svc = SearchService(api_key="k", timeout=15.0, max_retries=0)
    results = svc.search_products(query="chelsea boots", max_price=280.0, max_results=10)

    assert [r["product_id"] for r in results] == ["in1", "in2"]
    assert len(calls) == 2
    assert calls[0]["params"]["engine"] == "google_shopping"
    fallback = calls[1]["params"]
    assert fallback["tbm"] == "shop" and "engine" not in fallback and "max_price" not in fallback
    # the fallback spends only what is left of the same read budget
    assert calls[1]["timeout"][1] <= 15.0


def test_budget_fallback_respects_max_results(monkeypatch):
    rows = [_row(f"p{i}", "$10", 10.0) for i in range(8)]
    _scripted_get(monkeypatch, [_NO_RESULTS, {"shopping_results": rows}])
    results = SearchService(api_key="k", max_retries=0).search_products(query="x", max_price=50, max_results=3)
    assert len(results) == 3


def test_slow_no_results_does_not_spend_a_second_wait(monkeypatch):
    """A zero-result answer that took most of the budget is a genuinely empty query (the 54s
    'mens zara pants straight fit' case) — a second request would blow the shop ceiling."""
    ticks = [0.0, 9.0]  # started, then 9s elapsed against a 10s budget; holds at 9s after that
    monkeypatch.setattr(search_service.time, "monotonic", lambda: ticks.pop(0) if len(ticks) > 1 else ticks[0])
    calls = _scripted_get(monkeypatch, [_NO_RESULTS])
    svc = SearchService(api_key="k", timeout=10.0, max_retries=0)
    assert svc.search_products(query="x", max_price=100) == []
    assert len(calls) == 1


def test_no_fallback_without_a_budget(monkeypatch):
    calls = _scripted_get(monkeypatch, [_NO_RESULTS])
    assert SearchService(api_key="k", max_retries=0).search_products(query="x") == []
    assert len(calls) == 1


# --- SerpAPI caches a false "no results" for an hour: the repeat must be sent fresh ------------


def test_a_repeat_of_a_false_empty_is_sent_with_no_cache(monkeypatch):
    calls = _scripted_get(monkeypatch, [_NO_RESULTS, {"shopping_results": [_row("w1", "$99", 99.0)]}])
    svc = SearchService(api_key="k", max_retries=0)
    assert svc.search_products(query="field watch") == []
    assert "no_cache" not in calls[0]["params"]

    assert [r["product_id"] for r in svc.search_products(query="field watch")] == ["w1"]
    assert calls[1]["params"].get("no_cache") == "true", "a cached false empty would replay without it"


def test_a_real_answer_clears_the_memory_and_a_timeout_never_sets_it(monkeypatch):
    calls = _scripted_get(
        monkeypatch,
        [_NO_RESULTS, {"shopping_results": [_row("w1", "$99", 99.0)]}, {"shopping_results": [_row("w2", "$9", 9.0)]}],
    )
    svc = SearchService(api_key="k", max_retries=0)
    svc.search_products(query="field watch")
    svc.search_products(query="field watch")  # fresh, finds rows -> memory cleared
    svc.search_products(query="field watch")
    assert "no_cache" not in calls[2]["params"], "once SerpAPI answers for real, its cache is good again"

    def _timeout(url, params=None, timeout=None):
        raise requests.exceptions.ReadTimeout("slow")

    monkeypatch.setattr(search_service.requests, "get", _timeout)
    assert svc.search_products(query="leather belt") == []
    assert not search_service._FALSE_EMPTY_AT, "a timed-out search finishes server-side; keep its cache"


def test_no_budget_means_the_background_budget(monkeypatch):
    """The feed / cron path passes no budget; it gets one long wait, not the old 15s x 3."""
    import utils.config as cfg
    from services.mart.harness import engine

    captured = {}

    class _Svc:
        def __init__(self, timeout=None, max_retries=None):
            captured.update(timeout=timeout, max_retries=max_retries)

    monkeypatch.setattr(search_service, "SearchService", _Svc)
    engine.default_search_fn()
    assert captured == {"timeout": cfg.EURA_MART_SERPAPI_TIMEOUT, "max_retries": cfg.EURA_MART_SERPAPI_MAX_RETRIES}
    engine.default_search_fn(timeout=18.0, max_retries=0)
    assert captured == {"timeout": 18.0, "max_retries": 0}, "an explicit (shop) budget is untouched"
