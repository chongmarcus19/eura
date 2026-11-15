"""The customer's mart page API: GET /marts/{id} with the magic-link token.

What matters here, in order:
  1. Only the right token for a DELIVERED mart opens it; every miss (wrong/missing token,
     unknown id, not yet delivered, archived) is the same 404, so nothing leaks.
  2. The answer holds only what the page shows: approved finds in order, line budgets —
     never the email, preferences, answers or rejected finds.
  3. The answer isn't cached, and the link publish() mints is the one the page reads.

Offline: the DB is faked.
Run:  cd backend && pytest tests/test_marts_view.py -q
"""

from __future__ import annotations

import hashlib
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.marts as marts_route
from services.mart_intake import review, view

MART = str(uuid.uuid4())
TOKEN = "t" * 43
DELIVERED = datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc)


class FakeDB:
    """Stands in for ClosetDatabase: every statement goes to `handler(sql, params)`."""

    def __init__(self, handler):
        self.handler = handler

    def __call__(self):
        return self

    @contextmanager
    def get_connection(self):
        yield self

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.rows = list(self.handler(" ".join(sql.split()), params) or [])

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def _handler(status="delivered", token_hash=None, items=None):
    stored = token_hash if token_hash is not None else hashlib.sha256(TOKEN.encode()).hexdigest()

    def handler(sql, params):
        if sql.startswith("SELECT id, name, lines, status"):
            if params[0] != MART:
                return []
            return [
                {
                    "id": MART,
                    "name": "Italy in June",
                    "lines": [
                        {"label": "Italy in June", "max_price_usd": 100, "question": "Which cities?", "answer": "Rome"},
                        {"label": "White sneakers", "max_price_usd": None},
                    ],
                    "status": status,
                    "delivered_at": DELIVERED,
                    "access_token_hash": stored,
                    "email": "secret@example.com",
                }
            ]
        if sql.startswith("SELECT id, line_index, title"):
            assert "status = 'approved'" in sql
            return (
                items
                if items is not None
                else [
                    {
                        "id": uuid.uuid4(),
                        "line_index": 0,
                        "title": "Linen shirt",
                        "brand": "Brand",
                        "price_usd": Decimal("89.50"),
                        "url": "https://shop.example/a",
                        "image_url": "https://img.example/a.jpg",
                    },
                    {
                        "id": uuid.uuid4(),
                        "line_index": 1,
                        "title": "Sneaker",
                        "brand": None,
                        "price_usd": None,
                        "url": "https://shop.example/b",
                        "image_url": None,
                    },
                ]
            )
        return []

    return handler


@pytest.fixture
def db(monkeypatch):
    def install(handler):
        fake = FakeDB(handler)
        monkeypatch.setattr(review, "_db", fake)
        return fake

    return install


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(marts_route.router)
    limited = {"on": False}
    monkeypatch.setattr(marts_route.rate_limiter, "is_rate_limited", lambda k, n, w: (limited["on"], 0, 0))
    c = TestClient(app)
    c.limited = limited
    return c


# ---------------------------------------------------------------- 1. who gets in


def test_right_token_opens_a_delivered_mart(db):
    db(_handler())
    out = view.get_delivered(MART, TOKEN)
    assert out["name"] == "Italy in June"
    assert [i["title"] for i in out["items"]] == ["Linen shirt", "Sneaker"]
    assert out["items"][0]["price_usd"] == 89.5 and out["items"][1]["price_usd"] is None
    assert out["delivered_at"] == DELIVERED.isoformat()


@pytest.mark.parametrize(
    ("mart_id", "token", "handler"),
    [
        (MART, "wrong-token", _handler()),
        (MART, None, _handler()),
        (MART, "", _handler()),
        (MART, "t" * 500, _handler()),
        (str(uuid.uuid4()), TOKEN, _handler()),
        (MART, TOKEN, _handler(status="in_review")),
        (MART, TOKEN, _handler(status="archived")),
        (MART, TOKEN, _handler(token_hash="")),
    ],
    ids=["wrong", "missing", "empty", "oversized", "unknown-id", "not-delivered", "archived", "no-hash"],
)
def test_every_miss_is_the_same_not_found(db, mart_id, token, handler):
    db(handler)
    with pytest.raises(review.NotFound):
        view.get_delivered(mart_id, token)


def test_route_misses_are_identical_404s(client, db):
    db(_handler(status="in_review"))
    not_delivered = client.get(f"/marts/{MART}", headers={"X-Mart-Token": TOKEN})
    db(_handler())
    wrong = client.get(f"/marts/{MART}", headers={"X-Mart-Token": "nope"})
    missing = client.get(f"/marts/{MART}")
    assert not_delivered.status_code == wrong.status_code == missing.status_code == 404
    assert not_delivered.json() == wrong.json() == missing.json()


def test_route_rejects_non_uuid_and_rate_limits(client, db):
    db(_handler())
    assert client.get("/marts/not-a-uuid", headers={"X-Mart-Token": TOKEN}).status_code == 422
    client.limited["on"] = True
    assert client.get(f"/marts/{MART}", headers={"X-Mart-Token": TOKEN}).status_code == 429


# ---------------------------------------------------------------- 2. only what the page shows


def test_route_returns_only_page_fields_and_no_store(client, db):
    db(_handler())
    r = client.get(f"/marts/{MART}", headers={"X-Mart-Token": TOKEN})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    data = r.json()["data"]
    assert set(data) == {"id", "name", "delivered_at", "last_refresh_at", "lines", "items", "updates_enabled"}
    assert data["lines"] == [
        {"label": "Italy in June", "max_price_usd": 100},
        {"label": "White sneakers", "max_price_usd": None},
    ]
    assert set(data["items"][0]) == {"id", "line_index", "title", "brand", "price_usd", "url", "image_url"}
    body = r.text
    assert "secret@example.com" not in body and "Rome" not in body and "access_token_hash" not in body


def test_empty_mart_still_opens(db):
    db(_handler(items=[]))
    assert view.get_delivered(MART, TOKEN)["items"] == []


# ---------------------------------------------------------------- 3. the link publish mints


def test_publish_link_round_trips_into_the_view(db):
    """publish() writes the hash; the page parses ?id= and #t= from the link; view accepts it."""
    state: dict = {}

    def handler(sql, params):
        if sql.startswith("SELECT id, email, name, status FROM marts"):
            return [{"id": MART, "email": "a@example.com", "name": "n", "status": "in_review"}]
        if "count(*)" in sql:
            return [{"n": 1}]
        if sql.startswith("UPDATE marts SET status = 'delivered'"):
            state["hash"] = params[0]
            return []
        return _handler(token_hash=state.get("hash"))(sql, params)

    db(handler)
    link = review.publish(MART, "https://eura.style", None)["link"]
    parts = urlparse(link)
    assert parts.path == "/m/"
    assert parse_qs(parts.query) == {"id": [MART]}
    token = parse_qs(parts.fragment)["t"][0]
    assert view.get_delivered(parse_qs(parts.query)["id"][0], token)["name"] == "Italy in June"


def test_cors_allows_the_token_header():
    src = (Path(__file__).parent.parent / "api" / "main.py").read_text(encoding="utf-8")
    assert '"X-Mart-Token"' in src
