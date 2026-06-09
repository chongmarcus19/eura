"""Unit tests for SearchService timeout + failure handling.

Covers the live-user correctness fix: the SerpAPI timeout is configurable
(default 10s, was a hardcoded 3s), and on a network failure the service returns
an EMPTY list rather than mock placeholder products — mock is reserved strictly
for the no-API-key dev path. With a real key set, a live user must never be
shown fake "Premium Quality" items linking to brand homepages.

Fully offline: requests.get is monkeypatched, so no SerpAPI call is made.

Run:  cd backend && pytest tests/test_mart_search_service.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import requests

from services.mart import search_service
from services.mart.search_service import SearchService


def test_timeout_defaults_to_ten_seconds(monkeypatch):
    monkeypatch.delenv("SERPAPI_TIMEOUT", raising=False)
    svc = SearchService(api_key="test-key")
    assert svc.timeout == 10.0


def test_timeout_reads_env_var(monkeypatch):
    monkeypatch.setenv("SERPAPI_TIMEOUT", "25")
    svc = SearchService(api_key="test-key")
    assert svc.timeout == 25.0


def test_timeout_explicit_arg_overrides_env(monkeypatch):
    monkeypatch.setenv("SERPAPI_TIMEOUT", "25")
    svc = SearchService(api_key="test-key", timeout=4.5)
    assert svc.timeout == 4.5


def test_invalid_env_timeout_falls_back_to_ten(monkeypatch):
    monkeypatch.setenv("SERPAPI_TIMEOUT", "not-a-number")
    svc = SearchService(api_key="test-key")
    assert svc.timeout == 10.0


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
    assert captured["timeout"] == 12.0


def test_timeout_returns_empty_not_mock(monkeypatch):
    """A simulated timeout (with a real key set) returns [] — never mock products."""

    def _raise_timeout(url, params=None, timeout=None):
        raise requests.exceptions.Timeout("simulated SerpAPI timeout")

    monkeypatch.setattr(search_service.requests, "get", _raise_timeout)
    svc = SearchService(api_key="test-key", timeout=1.0)
    results = svc.search_products(query="white leather sneakers")
    assert results == []


def test_request_exception_returns_empty_not_mock(monkeypatch):
    """Any RequestException (not just timeout) returns [] rather than placeholders."""

    def _raise_conn(url, params=None, timeout=None):
        raise requests.exceptions.ConnectionError("simulated connection drop")

    monkeypatch.setattr(search_service.requests, "get", _raise_conn)
    svc = SearchService(api_key="test-key")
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
