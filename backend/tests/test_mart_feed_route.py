"""Slice 1a: the `GET /mart/feed` route — STABLE-DROP cadence + BACKGROUND first build.

`test_mart_factory.py` proves the cadence at the `Mart` level. This proves it at the ROUTE
level, where three things live that nothing else covers:

  1. The first build runs OFF the request path. A real drop measured ~50s (need-gen LLM +
     concurrent SerpAPI sweep + judge) against the iOS client's 60s timeout — blocking the
     open on it fails every new user's first visit. The route returns `building: true` and an
     empty drop, and a background task persists the real one.
  2. The in-flight guard: repeat opens while a build runs must NOT kick off a second build
     (double SerpAPI+LLM spend + a race on the mart_state write).
  3. A stored drop is served verbatim — no rebuild (CD #294: a rebuild advances the no-repeat
     window and burns cost before the user has acted) and no redundant re-save.

Offline + deterministic: a fake `db` (no Postgres) and a REAL but offline `Mart` (raw_serpapi,
fake search_fn + fake need completer). The route's own logic is exercised for real.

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

_UID = "11111111-2222-3333-4444-555555555555"
_FAKE_USER = {"user_id": _UID}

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

    def __init__(self, state: dict | None = None, favorites: list[str] | None = None):
        self.state = state
        self.saved: list[dict] = []
        self.favorites = favorites or []

    def get_mart_state(self, user_id: str):
        return self.state

    def save_mart_state(self, user_id: str, state: dict) -> bool:
        self.saved.append(state)
        return True

    def count_active_items(self, user_id: str) -> int:
        return 4

    def get_favorite_brand_names(self, user_id: str) -> list[str]:
        return list(self.favorites)


def _offline_mart(state=None, *, search_fn=_query_search):
    """A REAL Mart via the factory's construction path, all network seams faked."""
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
def route(monkeypatch):
    """Patch the route's `db` + the factory; hand back the route module and a call helper."""
    import services.mart.mart_factory as factory
    from api.routes import mart as mart_module

    def _setup(fake_db: _FakeDb, *, search_fn=_query_search, build_error: Exception | None = None):
        monkeypatch.setattr(mart_module, "db", fake_db)
        mart_module._BUILDS_IN_FLIGHT.clear()
        calls: list[dict] = []

        def _fake_build_mart_for_user(user_id, *, db=None, state=None, favorite_brands=None):
            calls.append({"state": state, "favorite_brands": favorite_brands})
            if build_error:
                raise build_error
            return _offline_mart(state=state, search_fn=search_fn)

        monkeypatch.setattr(factory, "build_mart_for_user", _fake_build_mart_for_user)
        return mart_module, calls

    return _setup


async def _drain(mart_module):
    """Await whatever background build the route kicked off."""
    task = mart_module._BUILDS_IN_FLIGHT.get(_UID)
    if task:
        await task


# --------------------------------------------------------------------------- #
# 1. First open: background build, empty drop + building flag                  #
# --------------------------------------------------------------------------- #
def test_first_open_returns_building_and_persists_via_background_task(route):
    db = _FakeDb(state=None)
    mart_module, _calls = route(db)

    async def go():
        resp = await mart_module.get_feed(current_user=_FAKE_USER)
        data = resp["data"]

        # returned IMMEDIATELY — no blocking on the ~50s build
        assert data["building"] is True
        assert data["items"] == [] and data["looks"] == []
        assert data["page"] == 1 and data["has_more"] is False
        assert data["closet_size"] == 4
        assert db.saved == [], "nothing persisted yet — the build is still running"

        await _drain(mart_module)

        # the background task built + persisted the real drop, exactly once
        assert len(db.saved) == 1
        assert db.saved[0].get("feed"), "the persisted ledger must carry the drop"
        assert _UID not in mart_module._BUILDS_IN_FLIGHT, "in-flight guard must clear"

    asyncio.run(go())


def test_repeat_opens_while_building_do_not_spawn_a_second_build(route):
    db = _FakeDb(state=None)
    mart_module, calls = route(db)

    async def go():
        r1 = await mart_module.get_feed(current_user=_FAKE_USER)
        r2 = await mart_module.get_feed(current_user=_FAKE_USER)  # user taps again / re-opens
        r3 = await mart_module.get_feed(current_user=_FAKE_USER)
        assert all(r["data"]["building"] is True for r in (r1, r2, r3))
        assert len(mart_module._BUILDS_IN_FLIGHT) == 1, "only ONE build may be in flight per user"

        await _drain(mart_module)
        assert len(calls) == 1, "the drop must be built once, not once per open (SerpAPI+LLM spend)"
        assert len(db.saved) == 1, "and persisted once (no racing writes)"

    asyncio.run(go())


def test_background_build_failure_leaves_state_untouched_for_a_clean_retry(route):
    db = _FakeDb(state=None)
    mart_module, _ = route(db, build_error=RuntimeError("serpapi down"))

    async def go():
        resp = await mart_module.get_feed(current_user=_FAKE_USER)
        assert resp["success"] is True and resp["data"]["building"] is True  # open never 500s
        await _drain(mart_module)
        assert db.saved == [], "a failed build must not persist a partial/empty drop"
        assert _UID not in mart_module._BUILDS_IN_FLIGHT, "guard must clear so the next open retries"

    asyncio.run(go())


# --------------------------------------------------------------------------- #
# 2. Stored drop: served verbatim, no rebuild, no re-save                      #
# --------------------------------------------------------------------------- #
def test_stored_drop_is_served_verbatim_and_never_rebuilt(route):
    seed = _offline_mart()
    asyncio.run(seed.ensure_feed())
    ledger = seed.snapshot()["ledger"]
    assert ledger.get("feed")

    db = _FakeDb(state=ledger)
    mart_module, calls = route(db, search_fn=_boom_search)  # blows up if the route rebuilds

    async def go():
        resp = await mart_module.get_feed(current_user=_FAKE_USER)
        data = resp["data"]
        assert data["building"] is False
        assert calls[0]["state"] is ledger, "the stored ledger must hydrate the Mart"
        assert db.saved == [], "serving a stored drop must NOT re-persist"
        assert mart_module._BUILDS_IN_FLIGHT == {}, "no background build for a stored drop"

        from services.mart.app_feed import build_app_feed_response

        expected = build_app_feed_response(seed.feed)
        assert [i["product_id"] for i in data["items"]] == [i["product_id"] for i in expected["items"]]

    asyncio.run(go())


def test_background_build_then_next_open_serves_the_stored_drop(route):
    """The full first-open → build → second-open journey."""
    db = _FakeDb(state=None)
    mart_module, _ = route(db)

    async def go():
        first = await mart_module.get_feed(current_user=_FAKE_USER)
        assert first["data"]["building"] is True
        await _drain(mart_module)
        db.state = db.saved[0]  # what the DB now holds

        second = await mart_module.get_feed(current_user=_FAKE_USER)
        data = second["data"]
        assert data["building"] is False
        assert data["items"], "the built drop is now served"
        assert all(it["product_id"] for it in data["items"])
        assert len(db.saved) == 1, "the second open must not re-persist"

    asyncio.run(go())


@pytest.mark.parametrize(
    "state",
    [
        {"toward": {"old-money": 1}, "away": {}},  # legacy ledger, no `feed` key
        {"feed": None, "turn": 0},  # feed explicitly empty
    ],
)
def test_feedless_ledger_triggers_a_background_build(route, state):
    db = _FakeDb(state=state)
    mart_module, calls = route(db)

    async def go():
        resp = await mart_module.get_feed(current_user=_FAKE_USER)
        assert resp["data"]["building"] is True
        await _drain(mart_module)
        assert calls[0]["state"] == state, "the existing ledger must hydrate (signals preserved)"
        assert len(db.saved) == 1 and db.saved[0].get("feed")

    asyncio.run(go())


# --------------------------------------------------------------------------- #
# 3. HTTP surface: envelope, never-remove fields, retired pagination           #
# --------------------------------------------------------------------------- #
@pytest.fixture()
def client(route):
    seed = _offline_mart()
    asyncio.run(seed.ensure_feed())
    db = _FakeDb(state=seed.snapshot()["ledger"])
    _mart_module, _ = route(db)  # patches db + factory

    from api.auth import get_current_user
    from api.routes.mart import router as mart_router

    app = FastAPI()
    app.include_router(mart_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_response_envelope_and_never_remove_fields(client):
    body = client.get("/mart/feed").json()
    assert set(body) >= {"success", "data"}  # {success, data, error} — api/CLAUDE.md
    data = body["data"]
    for f in ("mode", "item_count", "closet_size", "items", "message", "page", "has_more"):
        assert f in data, f"never-remove response field {f!r} missing"
    assert data["mode"] == "starter"  # safe union member — no retired /feed/item scoring fetch
    assert data["items"]
    for it in data["items"]:
        for f in ("product_id", "title", "brand", "price", "currency", "image_url", "product_url", "gap_id", "mode"):
            assert f in it, f"never-remove item field {f!r} missing"


def test_retired_pagination_params_are_ignored_not_rejected(client):
    # Shipped clients still send ?max_per_gap=3&page=2 — must not 422, must not paginate.
    r = client.get("/mart/feed", params={"max_per_gap": 3, "page": 2})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["page"] == 1 and data["has_more"] is False


# --------------------------------------------------------------------------- #
# 4. The persistence helpers themselves (users.mart_state) — no Postgres       #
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


def test_save_mart_state_is_parameterized_scoped_and_returns_true_on_write():
    cur = _FakeCursor(rowcount=1)
    assert _db_with(cur).save_mart_state("u-1", {"feed": {"x": 1}}) is True
    sql, params = cur.executed[0]
    assert "%s" in sql and "mart_state" in sql  # parameterized, never an f-string
    assert params[1] == "u-1"  # scoped by user_id


def test_save_mart_state_returns_false_when_no_user_row(caplog):
    # rowcount==0 -> the drop was NOT persisted; failing silently means every open rebuilds.
    cur = _FakeCursor(rowcount=0)
    assert _db_with(cur).save_mart_state("u-2", {"feed": {}}) is False
    assert "save_mart_state" in caplog.text


def test_get_mart_state_returns_dict_none_and_tolerates_null_column():
    assert _db_with(_FakeCursor(row={"mart_state": {"feed": {"a": 1}}})).get_mart_state("u") == {"feed": {"a": 1}}
    assert _db_with(_FakeCursor(row=None)).get_mart_state("u") is None  # no users row
    assert _db_with(_FakeCursor(row={"mart_state": None})).get_mart_state("u") is None  # never opened Mart


def test_mart_state_migration_is_additive_and_registered():
    """The real prod-breaking failure mode isn't the SQL — it's forgetting to register the
    migration in main.py, so `users.mart_state` never exists and every feed request 500s.
    (CI's Postgres has no schema step, so this can't be an integration test.)"""
    backend = Path(__file__).parent.parent
    sql_path = backend / "migrations" / "043_add_users_mart_state.sql"
    assert sql_path.exists(), "migration file missing"

    # Strip `--` comments before scanning for destructive DDL: the header comment legitimately
    # contains the word "DROP" (the feed drop), which a naive substring check would trip on.
    body = "\n".join(line.split("--", 1)[0] for line in sql_path.read_text().splitlines()).lower()
    assert "alter table users" in body
    assert "add column if not exists mart_state" in body  # idempotent
    assert "drop table" not in body and "drop column" not in body, "migration must be additive only"

    main_py = (backend / "api" / "main.py").read_text()
    assert "043_add_users_mart_state.sql" in main_py, (
        "migration must be listed in api/main.py `migration_files` or it never runs on startup"
    )


# --------------------------------------------------------------------------- #
# 5. Favorite brands — a SOFT lean on the next drop + the is_favorite_brand badge
# --------------------------------------------------------------------------- #
def test_favorite_brands_join_preferences_as_a_soft_lean():
    import services.closet.profile as profile_mod
    from services.mart.mart_factory import MAX_FAVORITE_BRAND_LEAN, build_mart_for_user

    class _Reader:
        def read_identity(self, u):
            return {"gender": "men", "taste_identity": "old money"}

        def read_preferences(self, u):
            return ["earthy tones"]

        def read_rejections(self, u):
            return []

        def read_owns(self, u):
            return []

    orig = profile_mod.DbProfileReader
    profile_mod.DbProfileReader = lambda db=None: _Reader()  # type: ignore[assignment]
    try:
        mart = build_mart_for_user("u", favorite_brands=["A.P.C.", "  ", "Drake's"])
        assert mart.profile["preferences"] == ["earthy tones", "A.P.C.", "Drake's"]  # blank dropped

        # capped so a long favorites list can't crowd out taste identity
        many = [f"Brand{i}" for i in range(MAX_FAVORITE_BRAND_LEAN + 5)]
        capped = build_mart_for_user("u", favorite_brands=many)
        assert len(capped.profile["preferences"]) == 1 + MAX_FAVORITE_BRAND_LEAN
    finally:
        profile_mod.DbProfileReader = orig  # type: ignore[assignment]


def test_route_passes_favorites_to_the_factory_and_badges_the_stored_drop(route):
    seed = _offline_mart()
    asyncio.run(seed.ensure_feed())
    db = _FakeDb(state=seed.snapshot()["ledger"], favorites=["brand-a.com item", "Nope"])
    mart_module, calls = route(db, search_fn=_boom_search)

    async def go():
        data = (await mart_module.get_feed(current_user=_FAKE_USER))["data"]
        assert calls[0]["favorite_brands"] == ["brand-a.com item", "Nope"]  # soft lean -> next drop
        # every item carries the badge field (never-remove), set from the LIVE favorites
        assert all("is_favorite_brand" in it for it in data["items"])

    asyncio.run(go())


def test_favorites_read_failure_never_breaks_the_feed(route):
    seed = _offline_mart()
    asyncio.run(seed.ensure_feed())
    db = _FakeDb(state=seed.snapshot()["ledger"])
    db.get_favorite_brand_names = lambda uid: (_ for _ in ()).throw(RuntimeError("db blip"))
    mart_module, _ = route(db, search_fn=_boom_search)

    async def go():
        resp = await mart_module.get_feed(current_user=_FAKE_USER)
        assert resp["success"] is True and resp["data"]["items"], "favorites are decoration, not a dependency"

    asyncio.run(go())


def test_is_favorite_brand_badge_is_set_case_insensitively():
    from services.mart.app_feed import serialize_item

    entry = {"type": "item", "title": "Coat", "brand": "A.P.C.", "source": "apc.com", "product_id": "p1"}
    assert serialize_item(entry, {"a.p.c."})["is_favorite_brand"] is True
    assert serialize_item(entry, {"drake's"})["is_favorite_brand"] is False
    assert serialize_item(entry)["is_favorite_brand"] is False  # no favorites -> False, never absent
