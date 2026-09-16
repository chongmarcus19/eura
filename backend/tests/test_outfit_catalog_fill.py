from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.look_board.catalog_fill import fill_missing_slots
from services.look_board.retrieval import OutfitSlotRequest


def _request(index: int, phrase: str, category: str) -> OutfitSlotRequest:
    return OutfitSlotRequest(index, phrase, "base", category, core=True)


def test_catalog_fill_is_capped_at_two_core_slots(monkeypatch):
    import services.look_board.catalog_fill as fill
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_OUTFIT_CATALOG_FILL_MAX_CALLS", 9)
    monkeypatch.setattr(fill, "_cache_get", lambda _key: None)
    monkeypatch.setattr(fill, "_cache_put", lambda *args: None)

    class _Client:
        configured = True

    monkeypatch.setattr("services.mart.retrieval.catalog_client.CatalogClient", _Client)
    calls = []

    def rows(request, gender, deadline):
        calls.append((request.index, gender))
        return [
            {
                "product_id": str(request.index),
                "title": request.phrase.title(),
                "image_url": f"https://img/{request.index}.jpg",
                "extensions": [],
                "brand": "Test",
            }
        ]

    monkeypatch.setattr(fill, "_catalog_rows", rows)
    candidates, diagnostics = asyncio.run(
        fill_missing_slots(
            [
                _request(0, "navy shirt", "shirt"),
                _request(1, "black pants", "pant"),
                _request(2, "white sneakers", "sneaker"),
            ],
            gender="men",
            style=SimpleNamespace(taste_tags=frozenset()),
            timeout_seconds=1,
        )
    )
    assert diagnostics["calls"] == 2
    assert len(calls) == 2
    assert set(candidates) == {0, 1}


def test_catalog_fill_returns_cleanly_when_credentials_are_absent(monkeypatch):
    class _Client:
        configured = False

    monkeypatch.setattr("services.mart.retrieval.catalog_client.CatalogClient", _Client)
    candidates, diagnostics = asyncio.run(
        fill_missing_slots([_request(0, "navy shirt", "shirt")], gender="men", style=None, timeout_seconds=1)
    )
    assert candidates == {}
    assert diagnostics["reason"] == "catalog_unconfigured"


def test_cache_miss_is_not_confused_with_an_empty_cached_result(monkeypatch):
    import services.look_board.catalog_fill as fill

    class _Cursor:
        def execute(self, *_args):
            return None

        def fetchone(self):
            return None

    class _Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def cursor(self):
            return _Cursor()

    class _Database:
        def get_connection(self):
            return _Connection()

    monkeypatch.setattr("services.storage.closet_db.ClosetDatabase", _Database)
    assert fill._cache_get("missing") is None


def test_catalog_fill_suppresses_recently_seen_external_image(monkeypatch):
    import services.look_board.catalog_fill as fill

    monkeypatch.setattr(fill, "_cache_get", lambda _key: None)
    monkeypatch.setattr(fill, "_cache_put", lambda *args: None)

    class _Client:
        configured = True

    monkeypatch.setattr("services.mart.retrieval.catalog_client.CatalogClient", _Client)
    monkeypatch.setattr(
        fill,
        "_catalog_rows",
        lambda *_args: [
            {
                "product_id": "1",
                "title": "Navy Shirt",
                "image_url": "https://img/recent.jpg",
                "extensions": [],
                "brand": "Test",
            }
        ],
    )
    candidates, _diagnostics = asyncio.run(
        fill_missing_slots(
            [_request(0, "navy shirt", "shirt")],
            gender="men",
            style=SimpleNamespace(taste_tags=frozenset()),
            timeout_seconds=1,
            seen_images=frozenset({"https://img/recent.jpg"}),
        )
    )
    assert candidates == {}
