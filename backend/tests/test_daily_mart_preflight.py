"""The daily Mart cron refuses to run half-configured.

The `mart-cron` Railway service ran 2026-09-01..09-14 with no Shopify Catalog credentials. Every
Catalog call failed its token exchange (HTTP 400 missing_client_credentials_parameters), each need
fell back to SerpAPI, and the queued candidates shipped 1-6 cards instead of 8 — while every run
exited 0. A candidate is promoted on the user's next app open, so a broken run is worse than none.

Run:  cd backend && pytest tests/test_daily_mart_preflight.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import utils.config as cfg
from services.mart.retrieval import factory
from services.mart.retrieval.catalog_client import CATALOG_NOT_CONFIGURED, CatalogClient, CatalogError


@pytest.fixture()
def env(monkeypatch):
    def _set(engine, *, catalog=True, serpapi=True):
        monkeypatch.setattr(cfg, "EURA_RETRIEVAL_ENGINE", engine, raising=False)
        monkeypatch.setattr(cfg, "SHOPIFY_CATALOG_CLIENT_ID", "id" if catalog else "", raising=False)
        monkeypatch.setattr(cfg, "SHOPIFY_CATALOG_CLIENT_SECRET", "secret" if catalog else "", raising=False)
        if serpapi:
            monkeypatch.setenv("SERPAPI_KEY", "k")
        else:
            monkeypatch.delenv("SERPAPI_KEY", raising=False)

    return _set


def test_hybrid_without_catalog_credentials_is_a_problem(env):
    env("hybrid", catalog=False)
    problems = factory.retrieval_config_problems()
    assert len(problems) == 1 and "SHOPIFY_CATALOG_CLIENT_ID" in problems[0]


def test_fully_configured_hybrid_has_no_problems(env):
    env("hybrid")
    assert factory.retrieval_config_problems() == []


def test_serpapi_engine_does_not_need_catalog_but_needs_its_key(env):
    env("serpapi", catalog=False)
    assert factory.retrieval_config_problems() == []
    env("serpapi", catalog=False, serpapi=False)
    assert ["SERPAPI_KEY" in p for p in factory.retrieval_config_problems()] == [True]


def test_catalog_only_engine_does_not_need_serpapi(env):
    env("catalog", serpapi=False)
    assert factory.retrieval_config_problems() == []


def test_cron_exits_nonzero_before_touching_the_db(env, monkeypatch, capsys):
    import scripts.build_daily_marts as cron
    import services.storage.closet_db as closet_db

    env("hybrid", catalog=False)
    monkeypatch.setattr(cfg, "EURA_DAILY_MART_REFRESH_ENABLED", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["build_daily_marts.py"])

    def _no_db(*a, **k):
        raise AssertionError("a half-configured run must not open the DB or build anything")

    monkeypatch.setattr(closet_db, "ClosetDatabase", _no_db)
    assert cron.main() == 2
    err = capsys.readouterr().err
    assert "retrieval_not_configured" in err and "SHOPIFY_CATALOG_CLIENT_SECRET" in err


def test_unconfigured_client_fails_without_a_network_call():
    class _Session:
        def post(self, *a, **k):
            raise AssertionError("no token exchange without credentials")

    client = CatalogClient("", "", session=_Session())
    with pytest.raises(CatalogError, match="not configured"):
        client.search("wool sweater", gender="men")
    assert "SHOPIFY_CATALOG_CLIENT_ID" in CATALOG_NOT_CONFIGURED


def test_retriever_logs_the_configuration_fault_once(monkeypatch, caplog):
    from services.mart.retrieval import catalog_retriever

    monkeypatch.setattr(catalog_retriever, "_UNCONFIGURED_LOGGED", False)
    monkeypatch.setattr(cfg, "SHOPIFY_CATALOG_CLIENT_ID", "", raising=False)
    monkeypatch.setattr(cfg, "SHOPIFY_CATALOG_CLIENT_SECRET", "", raising=False)
    with caplog.at_level("ERROR", logger=catalog_retriever.__name__):
        catalog_retriever.CatalogRetriever().client
        catalog_retriever.CatalogRetriever().client
    errors = [r for r in caplog.records if "catalog_not_configured" in r.getMessage()]
    assert len(errors) == 1
