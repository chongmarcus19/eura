"""Commit 1 gate: the retriever refactor is a NO-OP with the flag unset.

The plan claimed "byte-identical" and a claim is not a test. This asserts it: the factory
with EURA_RETRIEVAL_ENGINE unset resolves to SerpAPI, calls the same underlying
`SearchService.search_products`, and passes the same arguments through. `test_mart_frozen.py`
is the other half of this gate — it replays the frozen A/B configs and would move if the
refactor changed engine behaviour.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval import (
    ENGINE_CATALOG,
    ENGINE_SERPAPI,
    PRODUCT_FIELDS,
    factory,
)


@pytest.fixture
def fake_serp(monkeypatch):
    """Replace the real SerpAPI search_fn; record what the retriever passes down."""
    calls = []

    def _fake_default_search_fn(timeout=None, max_retries=None):
        def _search(query, brands, max_results, start, max_price=None):
            calls.append(
                {
                    "query": query,
                    "brands": brands,
                    "max_results": max_results,
                    "start": start,
                    "max_price": max_price,
                    "timeout": timeout,
                    "max_retries": max_retries,
                }
            )
            return [{"product_id": "p1", "title": "Waxed Jacket", "source": "Filson", "price": "$350.00"}]

        return _search

    import services.mart.harness.engine as eng

    monkeypatch.setattr(eng, "default_search_fn", _fake_default_search_fn)
    return calls


def test_default_engine_is_serpapi(monkeypatch, fake_serp):
    """Unset flag -> SerpAPI. This is the rollback value, so the default must be the safe one."""
    monkeypatch.delattr("utils.config.EURA_RETRIEVAL_ENGINE", raising=False)
    assert factory.get_retriever().name == ENGINE_SERPAPI


def test_serpapi_passthrough_is_argument_identical(monkeypatch, fake_serp):
    """Every positional argument reaches SearchService unchanged. A silent reorder here would
    be invisible downstream and would corrupt every A/B baseline."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "serpapi")
    fn = factory.get_search_fn(timeout=12.0, max_retries=1)
    fn("waxed jacket", ["filson"], 10, 0, max_price=400.0, need_category="outerwear")
    assert fake_serp == [
        {
            "query": "waxed jacket",
            "brands": ["filson"],
            "max_results": 10,
            "start": 0,
            "max_price": 400.0,
            "timeout": 12.0,
            "max_retries": 1,
        }
    ]


def test_need_category_is_not_forwarded_to_serpapi(monkeypatch, fake_serp):
    """SerpAPI's signature has no need_category. Forwarding it would TypeError on the real
    search_fn, so the retriever must absorb it — this is the compatibility guarantee that
    lets need_category be added without touching any existing caller."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "serpapi")
    fn = factory.get_search_fn()
    rows = fn("chinos", None, 5, 0, need_category="chinos")
    assert "need_category" not in fake_serp[0]
    assert rows[0]["need_category"] == "chinos"  # stamped on the way OUT, not passed down


def test_serpapi_rows_carry_contract_fields(monkeypatch, fake_serp):
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "serpapi")
    row = factory.get_search_fn()("jacket", None, 5, 0, need_category="outerwear")[0]
    for field in ("engine", "seller_domain", "need_category"):
        assert field in row, field
    assert row["engine"] == ENGINE_SERPAPI


def test_unknown_engine_falls_back_to_serpapi_not_an_exception(monkeypatch, fake_serp, caplog):
    """A typo in the flag must degrade to today's behaviour, never fail closed. The whole
    point of a flag is that a bad value is recoverable without a deploy."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "catalogue")  # British spelling typo
    assert factory.get_retriever().name == ENGINE_SERPAPI


def test_engine_constants_are_distinct():
    assert ENGINE_SERPAPI != ENGINE_CATALOG


def test_product_fields_contract_has_no_duplicates():
    assert len(PRODUCT_FIELDS) == len(set(PRODUCT_FIELDS))
