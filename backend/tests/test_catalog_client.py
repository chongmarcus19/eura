"""Catalog transport: the two defects that produced false findings during the investigation.

Both bugs shipped into the probe and both reported as PRODUCT findings before being caught:
a 429 read as "zero products", and the gender token silently emptying a result set. Neither
is theoretical, so both are locked here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval.catalog_client import (
    _TOKEN_CACHE,
    CatalogClient,
    CatalogError,
    extract_products,
)


@pytest.fixture(autouse=True)
def _clear_token_cache():
    """The token cache is PROCESS-WIDE by design (it is an account credential, and caching it
    per client object meant a fresh exchange per need). That makes it shared state between
    tests, so every case starts from empty — otherwise one test's token satisfies the next
    test's auth and the failure cases silently pass."""
    _TOKEN_CACHE.clear()
    yield
    _TOKEN_CACHE.clear()


class _Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload


class _Session:
    """Scripted transport. Token calls answer 200; search calls pop from `responses`."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.requests.append({"url": url, "body": json, "headers": headers})
        if "auth/access_token" in url:
            return _Resp(200, {"access_token": "tok", "expires_in": 3600})
        nxt = self.responses.pop(0)
        # A bare dict in the script means "a 200 carrying this payload" — the common case.
        return nxt if isinstance(nxt, _Resp) else _Resp(200, nxt)


def _products_envelope(products):
    """The real envelope shape: payload nested as a JSON string inside result.content[].text."""
    return {"result": {"content": [{"type": "text", "text": json.dumps({"products": products})}]}}


def _client(responses):
    class _NoWait:
        def acquire(self):
            return None

    return CatalogClient("id", "secret", session=_Session(responses), limiter=_NoWait())


# --- the 429 bug --------------------------------------------------------------------------


def test_429_never_returns_empty_list():
    """THE bug. A 429 body has no `result` key, so parsing it as success yields [] and the
    caller scores a coverage MISS indistinguishable from a brand genuinely being absent."""
    c = _client([_Resp(429, {"jsonrpc": "2.0", "error": {"data": "Rate limit exceeded"}})] * 4)
    with pytest.raises(CatalogError) as exc:
        c.search("merino sweater")
    assert "rate limited" in str(exc.value)
    assert c.throttled == 4


def test_429_then_success_retries_and_returns_products():
    c = _client([_Resp(429, {}), _products_envelope([{"title": "Merino Crew"}])])
    assert [p["title"] for p in c.search("merino sweater")] == ["Merino Crew"]
    assert c.throttled == 1


def test_mcp_tool_error_raises_not_empty():
    """An MCP tool error arrives as HTTP 200 with result.isError — the inverse trap."""
    c = _client([_Resp(200, {"result": {"isError": True, "content": [{"text": "Invalid arguments"}]}})])
    with pytest.raises(CatalogError):
        c.search("merino sweater")


def test_genuinely_empty_result_is_data_not_an_error():
    """An empty product list must NOT raise. After the taxonomy filter this is common and
    meaningful: it means the gated shop has no such garment, which routes to SerpAPI."""
    c = _client([_products_envelope([])])
    assert c.search("suede chelsea boots") == []


# --- the gender token ---------------------------------------------------------------------


def test_gender_filter_is_always_sent_and_is_the_literal_male():
    """`mens` and `men` both return ZERO from the live API — they are misses, not synonyms."""
    c = _client([_products_envelope([])])
    c.search("wool trousers")
    attrs = c._session.requests[-1]["body"]["params"]["arguments"]["catalog"]["filters"]["attributes"]
    assert attrs == [{"name": "Target gender", "values": ["male"]}]


def test_gender_cannot_be_overridden_by_a_caller():
    """Not a parameter at all — stronger than validating one. A caller typo cannot reach it."""
    import inspect

    params = inspect.signature(CatalogClient.search).parameters
    assert not any("gender" in p.lower() for p in params)


# --- request construction -----------------------------------------------------------------


def test_shops_and_taxonomy_ids_are_sent_when_given():
    c = _client([_products_envelope([])])
    c.search("chelsea boots", shops=["gid://shopify/Shop/1"], taxonomy_ids=["aa-8-3"])
    filters = c._session.requests[-1]["body"]["params"]["arguments"]["catalog"]["filters"]
    assert filters["shops"] == ["gid://shopify/Shop/1"]
    assert filters["categories"] == ["aa-8-3"]  # list of plain strings; dicts are rejected by the API


def test_taxonomy_omitted_when_not_supplied():
    c = _client([_products_envelope([])])
    c.search("chelsea boots")
    assert "categories" not in c._session.requests[-1]["body"]["params"]["arguments"]["catalog"]["filters"]


def test_agent_profile_is_present_every_call():
    c = _client([_products_envelope([])])
    c.search("jacket")
    meta = c._session.requests[-1]["body"]["params"]["arguments"]["meta"]
    assert meta["ucp-agent"]["profile"].startswith("https://shopify.dev/ucp/agent-profiles/")


def test_missing_access_token_raises():
    class _BadTokenSession(_Session):
        def post(self, url, json=None, headers=None, timeout=None):
            if "auth/access_token" in url:
                return _Resp(200, {"scope": "read_global_api_catalog_search"})
            return _Resp(200, {})

    c = CatalogClient("id", "secret", session=_BadTokenSession([]))
    with pytest.raises(CatalogError):
        c.token()


# --- envelope parsing ---------------------------------------------------------------------


def test_extract_products_walks_the_json_string_envelope():
    assert extract_products(_products_envelope([{"title": "X"}])) == [{"title": "X"}]


def test_extract_products_empty_inputs():
    assert extract_products(None) == []
    assert extract_products({"result": {}}) == []
