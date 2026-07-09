"""Slice 1a: the `GET /mart/feed` route's STABLE-DROP cadence contract.

`test_mart_factory.py` proves the cadence at the `Mart` level. This proves it at the ROUTE
level — where the `needs_build` decision, the persist-once write, and the response shape live.
A bug here (inverted needs_build, saving on every open, rebuilding a stored drop) would burn
SerpAPI/LLM and silently advance the no-repeat window on every app open (CD #294).

Offline + deterministic: a fake `db` (no Postgres) and a REAL but offline `Mart`
(raw_serpapi, fake search_fn + fake need completer, taste/vision off). The route's own logic
is exercised for real. Mirrors the minimal-app convention in `test_mart_image_proxy.py`.

Run:  cd backend && pytest tests/test_mart_feed_route.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.mart.mart_factory import build_mart

_FAKE_USER = {"user_id": "11111111-2222-3333-4444-555555555555"}

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": ["flashy"],
    "owns": ["denim jacket"],
}

_NEEDS = json.dumps(
    [
        {"category": "sneakers", "query": "white sneakers", "intent": "open", "origin": "gap", "rationale": "r"},
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "affinity", "rationale": "r"},
    ]
)


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title: str, source: str) -> dict:
    return {
        "product_id": f"pid-{source}-{title}",
        "title": title,
        "brand": title.split()[0],
        "price": "$80.00",
        "price_currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{title}",
        "source": source,
        "extensions": [],
    }


def _query_search(query, brands, max_results, start, max_price=None):
    return [_raw(f"{query} item", "brand-a.com"), _raw(f"{query} alt", "brand-b.com")][: max_results or None]


def _boom_search(*a, **k):
    raise AssertionError("REBUILD: search_fn must not run when a stored drop exists")


class _FakeDb:
    """Stands in for the module-level ClosetDatabase — no Postgres."""

    def __init__(self, state: dict | None = None):
        self.state = state
        self.saved: list[dict] = []
        self.count_calls = 0

    def get_mart_state(self, user_id: str):
        return self.state

    def save_mart_state(self, user_id: str, state: dict) -> bool:
        self.saved.append(state)
        return True

    def count_active_items(self, user_id: str) -> int:
        self.count_calls += 1
        return 4


def _offline_mart(state=None, *, search_fn=_query_search):
    """A REAL Mart with the factory's construction path, all network seams faked."""
    return build_mart(
        dict(_PROFILE),
        looks=[],
        config="raw_serpapi",
        standalone_count=2,
        with_taste=False,
        grade_looks=False,
        use_vision=False,
        resolve_links=False,
        need_completer=_const(_NEEDS),
        search_fn=search_fn,
        state=state,
    )


@pytest.fixture()
def make_client(monkeypatch):
    """Minimal app with only the mart router; `db` and the factory are patched."""
    from api.auth import get_current_user
    from api.routes import mart as mart_module
    from api.routes.mart import router as mart_router

    def _build(fake_db: _FakeDb, *, search_fn=_query_search):
        monkeypatch.setattr(mart_module, "db", fake_db)

        captured: dict = {}

        def _fake_build_mart_for_user(user_id, *, db=None, state=None):
            captured["state"] = state
            return _offline_mart(state=state, search_fn=search_fn)

        import services.mart.mart_factory as factory

        monkeypatch.setattr(factory, "build_mart_for_user", _fake_build_mart_for_user)

        app = FastAPI()
        app.include_router(mart_router)
        app.dependency_overrides[get_current_user] = lambda: _FAKE_USER
        return TestClient(app), captured

    return _build


def test_first_open_builds_and_persists(make_client):
    db = _FakeDb(state=None)  # never opened Mart
    client, captured = make_client(db)

    r = client.get("/mart/feed")
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    data = body["data"]

    # served a real drop
    assert data["items"], "first open must build a drop"
    assert all(it["product_id"] for it in data["items"])
    assert data["page"] == 1 and data["has_more"] is False
    assert data["closet_size"] == 4

    # the factory got state=None, and the built drop was persisted exactly once
    assert captured["state"] is None
    assert len(db.saved) == 1, "the freshly built drop must be persisted (CD #294)"
    assert db.saved[0].get("feed"), "the persisted ledger must carry the drop"


def test_stored_drop_is_served_verbatim_and_not_rebuilt(make_client):
    # Build a ledger the way the route would persist it.
    seed = _offline_mart()
    asyncio.run(seed.ensure_feed())
    ledger = seed.snapshot()["ledger"]
    assert ledger.get("feed")

    # Second open: stored drop present. search_fn BLOWS UP if the route rebuilds.
    db = _FakeDb(state=ledger)
    client, captured = make_client(db, search_fn=_boom_search)

    r = client.get("/mart/feed")
    assert r.status_code == 200
    data = r.json()["data"]

    assert captured["state"] is ledger, "the stored ledger must hydrate the Mart"
    assert db.saved == [], "serving a stored drop must NOT re-persist (no redundant write)"

    # identical items, in order — the user sees the exact drop they left on
    from services.mart.app_feed import build_app_feed_response

    expected = build_app_feed_response(seed.feed)
    assert [i["product_id"] for i in data["items"]] == [i["product_id"] for i in expected["items"]]


def test_legacy_ledger_without_feed_triggers_a_build(make_client):
    # A ledger persisted before the drop was stored (or a cleared feed) must rebuild + save.
    db = _FakeDb(state={"toward": {"old-money": 1}, "away": {}})  # no "feed" key
    client, captured = make_client(db)

    r = client.get("/mart/feed")
    assert r.status_code == 200
    assert r.json()["data"]["items"], "a feedless ledger must trigger a build"
    assert captured["state"] == {"toward": {"old-money": 1}, "away": {}}
    assert len(db.saved) == 1, "the rebuilt drop must be persisted"
    assert db.saved[0].get("feed")


def test_ledger_with_empty_feed_triggers_a_build(make_client):
    # `feed: None` is falsy -> needs_build. Guards against `state.get("feed")` truthiness drift.
    db = _FakeDb(state={"feed": None, "turn": 0})
    client, _ = make_client(db)

    r = client.get("/mart/feed")
    assert r.status_code == 200
    assert r.json()["data"]["items"]
    assert len(db.saved) == 1


def test_response_envelope_and_never_remove_fields(make_client):
    db = _FakeDb(state=None)
    client, _ = make_client(db)
    body = client.get("/mart/feed").json()

    # {success, data, error} envelope (api/CLAUDE.md)
    assert set(body) >= {"success", "data"}
    data = body["data"]
    for f in ("mode", "item_count", "closet_size", "items", "message", "page", "has_more"):
        assert f in data, f"never-remove response field {f!r} missing"
    assert data["mode"] == "starter"  # safe union member — no retired /feed/item scoring fetch
    for it in data["items"]:
        for f in ("product_id", "title", "brand", "price", "currency", "image_url", "product_url", "gap_id", "mode"):
            assert f in it, f"never-remove item field {f!r} missing"


def test_query_params_are_ignored_pagination_retired(make_client):
    # Shipped clients still send ?max_per_gap=3&page=1 — must not 422, must not paginate.
    db = _FakeDb(state=None)
    client, _ = make_client(db)
    r = client.get("/mart/feed", params={"max_per_gap": 3, "page": 2})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["page"] == 1 and data["has_more"] is False


# --------------------------------------------------------------------------- #
# The persistence helpers themselves (users.mart_state) — no Postgres.         #
# --------------------------------------------------------------------------- #
class _FakeCursor:
    def __init__(self, rowcount: int = 1, row=None):
        self.rowcount = rowcount
        self._row = row
        self.executed: list[tuple] = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self._row


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


def _db_with(cursor):
    """A ClosetDatabase with get_connection stubbed — __init__ skipped so no pool is opened."""
    from contextlib import contextmanager

    from services.storage.closet_db import ClosetDatabase

    db = object.__new__(ClosetDatabase)

    @contextmanager
    def _gc():
        yield _FakeConn(cursor)

    db.get_connection = _gc  # type: ignore[method-assign]
    return db


def test_save_mart_state_parameterized_and_returns_true_on_write():
    cur = _FakeCursor(rowcount=1)
    assert _db_with(cur).save_mart_state("u-1", {"feed": {"x": 1}}) is True
    sql, params = cur.executed[0]
    assert "%s" in sql and "mart_state" in sql  # parameterized, never an f-string
    assert params[1] == "u-1"  # scoped by user_id


def test_save_mart_state_returns_false_when_no_user_row(caplog):
    # rowcount==0 -> the drop was NOT persisted; must not fail silently (every open would rebuild).
    cur = _FakeCursor(rowcount=0)
    assert _db_with(cur).save_mart_state("u-2", {"feed": {}}) is False
    assert "not persisted" in caplog.text.lower() or "save_mart_state" in caplog.text


def test_get_mart_state_returns_dict_none_and_tolerates_null_column():
    assert _db_with(_FakeCursor(row={"mart_state": {"feed": {"a": 1}}})).get_mart_state("u") == {"feed": {"a": 1}}
    assert _db_with(_FakeCursor(row=None)).get_mart_state("u") is None  # no users row
    assert _db_with(_FakeCursor(row={"mart_state": None})).get_mart_state("u") is None  # never opened Mart
