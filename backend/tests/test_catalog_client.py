"""Catalog transport: the two defects that produced false findings during the investigation.

Both bugs shipped into the probe and both reported as PRODUCT findings before being caught:
a 429 read as "zero products", and the gender token silently emptying a result set. Neither
is theoretical, so both are locked here.
"""

from __future__ import annotations

import json
import sys
import time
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


def test_deadline_fails_loudly_before_a_catalog_request():
    c = _client([_products_envelope([])])
    with pytest.raises(CatalogError, match="deadline"):
        c.search("suede chelsea boots", deadline_monotonic=time.monotonic() - 0.01, max_attempts=1)


# --- the gender token ---------------------------------------------------------------------


def _sent_attrs(c):
    return c._session.requests[-1]["body"]["params"]["arguments"]["catalog"]["filters"]["attributes"]


def test_gender_filter_is_always_sent_and_defaults_to_male():
    """Still ALWAYS sent — losing it would be a trust failure, not a quality one. Omitted by the
    caller it is the men's literal, which is what makes board 26/27 byte-identical for men."""
    c = _client([_products_envelope([])])
    c.search("wool trousers")
    assert _sent_attrs(c) == [{"name": "Target gender", "values": ["male"]}]


def test_gender_is_a_caller_parameter_and_translates_at_the_wire():
    """SUPERSEDES `test_gender_cannot_be_overridden_by_a_caller` (board 26/27, Marcus).

    That test pinned the opposite contract — that gender was not a parameter at all — on the
    ground that un-passable beats validated because `mens`/`men` return zero and a typo would
    silently empty a feed. The reasoning was sound and the conclusion is now wrong for one
    measured reason: a women's feed cannot exist while it holds, because every Catalog call in
    both tiers comes back male-filtered. Replaced deliberately, not updated to fit.

    The caller speaks the ENGINE vocabulary; the wire vocabulary stays inside this module.

    BOARD 69: each lane now carries `unisex` alongside its own token. Marcus's rule is that a man
    sees men's AND unisex product, a woman women's AND unisex — on the reasoning that most brands
    are genuinely unisex, so the old single-token filter encoded an assumption that was already
    mostly wrong. Multi-value is an OR on this API and it is ONE call, so the lane widens at no
    cost in spend and with no merge to arrange."""
    c = _client([_products_envelope([]), _products_envelope([])])
    c.search("merino crew", gender="men")
    assert _sent_attrs(c) == [{"name": "Target gender", "values": ["male", "unisex"]}]
    c.search("merino crew", gender="women")
    assert _sent_attrs(c) == [{"name": "Target gender", "values": ["female", "unisex"]}]


def test_an_unknown_gender_raises_rather_than_emptying_the_feed():
    """The old contract's objection, answered on its own terms. `women` and `womens` return ZERO
    rows from the live API — a miss dressed as an honest empty, which would route to SerpAPI as
    though the gated shops simply had nothing. So the typo has to be LOUD.

    Both the plural and the WIRE token are rejected, because both are the one-word-off guesses a
    caller actually makes — and `male`/`female` being refused is the boundary doing its job: the
    caller speaks men/women and only this module knows what goes on the wire. `unisex` is a real
    API value with no engine counterpart today, so it is unreachable rather than special-cased."""
    for bad in ("womens", "mens", "female", "male", "unisex", "man", ""):
        c = _client([_products_envelope([])])
        with pytest.raises(CatalogError) as exc:
            c.search("merino crew", gender=bad)
        assert "men" in str(exc.value), "the error must name the vocabulary it wanted"
        assert not c._session.requests, "a rejected gender must not reach the wire at all"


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


# --- the price ceiling reaches the Catalog call (2026-09-16) --------------------------------


def _sent_catalog(client):
    """The `catalog` argument of the last search_catalog call this client made."""
    search = [r for r in client._session.requests if "auth/access_token" not in r["url"]][-1]
    return search["body"]["params"]["arguments"]["catalog"]


def test_a_ceiling_is_sent_as_the_price_filter_in_minor_units():
    """THE DEFECT, measured against live Catalog 2026-09-16: a $150 knitwear need sent no price
    filter, fetched merino crewnecks at $188-$295 and had every one dropped by the post-fetch
    filter — while the same query with `price.max` returned six in-budget crewnecks. The filter
    takes MINOR units: `max: 150` means $1.50 and answers a sweater query with beanies."""
    c = _client([_products_envelope([])])
    c.search("merino wool crewneck sweater", max_price=150.0)
    assert _sent_catalog(c)["filters"]["price"] == {"min": 0, "max": 15000}


def test_a_fractional_ceiling_rounds_to_whole_cents():
    c = _client([_products_envelope([])])
    c.search("chinos", max_price=82.5)
    assert _sent_catalog(c)["filters"]["price"] == {"min": 0, "max": 8250}


def test_no_ceiling_sends_no_price_filter():
    """Every pre-existing call site (catalog_adjacency, brand_gid_resolve) stays byte-identical."""
    c = _client([_products_envelope([])])
    c.search("field jacket")
    assert "price" not in _sent_catalog(c)["filters"]

    for bad in (0, None, -5):
        c = _client([_products_envelope([])])
        c.search("field jacket", max_price=bad)
        assert "price" not in _sent_catalog(c)["filters"], bad
