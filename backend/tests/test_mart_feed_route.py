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
import threading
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
    """Stands in for the module-level ClosetDatabase — no Postgres.

    A SAVE IS VISIBLE TO THE NEXT READ, because that is what a database does.
    This used to append to `saved` without updating `state`, which modelled a
    store that forgets its writes — and that made the in-flight-guard test
    timing-dependent for a reason production does not have. If the background
    build finished between two opens, the fake still answered "no drop", so the
    second open rebuilt; against Postgres it would have read the drop the build
    had just persisted and served it. The fake was the thing that was wrong.
    """

    def __init__(
        self,
        state: dict | None = None,
        *,
        onboarding_ready: bool = True,
        profile_version: int = 0,
    ):
        self.state = state
        self.saved: list[dict] = []
        self.onboarding_ready = onboarding_ready
        self.profile_version = profile_version

    def get_mart_state(self, user_id: str):
        return self.state

    def save_mart_state(self, user_id: str, state: dict) -> bool:
        self.state = state
        self.saved.append(state)
        return True

    def get_mart_build_context(self, user_id: str):
        return {"ready": self.onboarding_ready, "profile_version": self.profile_version}

    def count_active_items(self, user_id: str) -> int:
        return 4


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
    """Patch the route's `db` + the factory; hand back the route module and a call helper.

    `route.gate` HOLDS THE BACKGROUND BUILD OPEN. A test that asserts something
    about repeat opens "while building" has to make that true rather than hope
    the scheduler cooperates: clear the gate, do the opens, then set it.

    Without it the assertion depended on the build being slower than two route
    calls, which is true on a fast laptop and not on a loaded 2-core CI runner —
    the build would finish mid-test, clear the in-flight guard, and the next open
    would legitimately start a second one. The build runs in a worker thread via
    `asyncio.to_thread`, so a threading.Event blocks it without blocking the loop.
    """
    import services.mart.mart_factory as factory
    from api.routes import mart as mart_module

    gate = threading.Event()
    gate.set()  # default: the build runs to completion unimpeded

    def _setup(fake_db: _FakeDb, *, search_fn=_query_search, build_error: Exception | None = None):
        monkeypatch.setattr(mart_module, "db", fake_db)
        mart_module._BUILDS_IN_FLIGHT.clear()
        mart_module._BUILD_FAILURES.clear()
        calls: list[dict] = []

        def _fake_build_mart_for_user(user_id, *, db=None, state=None):
            calls.append({"state": state})
            if build_error:
                raise build_error
            # Held open only when a test clears the gate; the timeout means a
            # test that forgets to release it fails loudly instead of hanging CI.
            if not gate.wait(timeout=30):
                raise AssertionError("route.gate was never released — the test must set() it")
            return _offline_mart(state=state, search_fn=search_fn)

        monkeypatch.setattr(factory, "build_mart_for_user", _fake_build_mart_for_user)
        return mart_module, calls

    _setup.gate = gate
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


def test_first_open_waits_for_server_onboarding_readiness_without_starting_build(route):
    db = _FakeDb(state=None, onboarding_ready=False, profile_version=2)
    mart_module, calls = route(db)

    response = asyncio.run(mart_module.get_feed(current_user=_FAKE_USER))

    assert response["data"]["building"] is True
    assert calls == []
    assert _UID not in mart_module._BUILDS_IN_FLIGHT


def test_new_drop_is_stamped_with_profile_version(route):
    db = _FakeDb(state=None, profile_version=7)
    mart_module, _calls = route(db)

    async def go():
        await mart_module.get_feed(current_user=_FAKE_USER)
        await _drain(mart_module)

    asyncio.run(go())
    assert db.state["_eura_drop_meta"]["profile_version"] == 7
    assert db.state["_eura_drop_meta"]["drop_id"]


def test_version_mismatch_rebuilds_instead_of_serving_stale_drop(route):
    old = _offline_mart()
    asyncio.run(old.ensure_feed())
    state = old.snapshot()["ledger"]
    state["_eura_drop_meta"] = {"profile_version": 1}
    db = _FakeDb(state=state, profile_version=2)
    mart_module, calls = route(db)

    async def go():
        response = await mart_module.get_feed(current_user=_FAKE_USER)
        assert response["data"]["building"] is True
        await _drain(mart_module)

    asyncio.run(go())
    assert calls and not calls[0]["state"].get("feed")
    assert db.state["_eura_drop_meta"]["profile_version"] == 2


def test_profile_update_rebuilds_an_unstamped_legacy_drop(route):
    old = _offline_mart()
    asyncio.run(old.ensure_feed())
    state = old.snapshot()["ledger"]
    db = _FakeDb(state=state, profile_version=1)
    mart_module, calls = route(db)

    async def go():
        response = await mart_module.get_feed(current_user=_FAKE_USER)
        assert response["data"]["building"] is True
        await _drain(mart_module)

    asyncio.run(go())
    assert calls and not calls[0]["state"].get("feed")
    assert db.state["_eura_drop_meta"]["profile_version"] == 1


def test_repeat_opens_while_building_do_not_spawn_a_second_build(route):
    db = _FakeDb(state=None)
    route.gate.clear()  # the build stays IN FLIGHT for the whole of the three opens
    mart_module, calls = route(db)

    async def go():
        r1 = await mart_module.get_feed(current_user=_FAKE_USER)
        r2 = await mart_module.get_feed(current_user=_FAKE_USER)  # user taps again / re-opens
        r3 = await mart_module.get_feed(current_user=_FAKE_USER)
        assert all(r["data"]["building"] is True for r in (r1, r2, r3))
        assert len(mart_module._BUILDS_IN_FLIGHT) == 1, "only ONE build may be in flight per user"

        route.gate.set()  # let it finish, then check it only ever ran once
        await _drain(mart_module)
        assert len(calls) == 1, "the drop must be built once, not once per open (SerpAPI+LLM spend)"
        assert len(db.saved) == 1, "and persisted once (no racing writes)"

    asyncio.run(go())


def test_background_build_failure_latches_until_explicit_retry(route):
    db = _FakeDb(state=None)
    mart_module, calls = route(db, build_error=RuntimeError("serpapi down"))

    async def go():
        resp = await mart_module.get_feed(current_user=_FAKE_USER)
        assert resp["success"] is True and resp["data"]["building"] is True  # open never 500s
        await _drain(mart_module)
        assert db.saved == [], "a failed build must not persist a partial/empty drop"
        assert _UID not in mart_module._BUILDS_IN_FLIGHT
        assert _UID in mart_module._BUILD_FAILURES

        # Automatic polls see the failure and never start another expensive build.
        failed = await mart_module.get_feed(current_user=_FAKE_USER)
        assert failed["data"]["building"] is False
        assert failed["data"]["build_failed"] is True
        assert len(calls) == 1

        failed_again = await mart_module.get_feed(current_user=_FAKE_USER)
        assert failed_again["data"]["build_failed"] is True
        assert len(calls) == 1, "ordinary polls must remain latched after a failed build"

        # A user-triggered retry clears the latch and permits exactly one fresh attempt.
        retrying = await mart_module.get_feed(retry=True, current_user=_FAKE_USER)
        assert retrying["data"]["building"] is True
        assert retrying["data"]["build_failed"] is False
        await _drain(mart_module)
        assert len(calls) == 2

    asyncio.run(go())


class _CasDb(_FakeDb):
    """A fake with the real compare-and-set install and a revision that coaching turns move.

    `moves` is a list of callables run once each, in order, just before an install is
    attempted — each simulates something that happened while the build was in flight."""

    def __init__(self, *, moves=(), **kw):
        super().__init__(**kw)
        self.input_revision = 5
        self.last_built_revision = None
        self.active_drop_id = None
        self.moves = list(moves)
        self.install_attempts = 0

    def get_mart_build_context(self, user_id: str):
        return {
            "ready": self.onboarding_ready,
            "profile_version": self.profile_version,
            "input_revision": self.input_revision,
            "active_drop_id": self.active_drop_id,
        }

    def save_initial_mart_state_if_current(
        self, user_id, baseline_revision, state, drop_id, drop_date, built_from_revision=None
    ):
        self.install_attempts += 1
        if self.moves:
            self.moves.pop(0)(self)
        if self.input_revision != baseline_revision:
            return False
        self.state = state
        self.saved.append(state)
        self.active_drop_id = drop_id
        self.last_built_revision = baseline_revision if built_from_revision is None else built_from_revision
        return True


def _taste_turn(db):  # taste extraction on a live coaching turn: revision only
    db.input_revision += 1


def test_first_drop_survives_a_revision_move_during_the_build_without_rebuilding(route):
    """THE BUG: a finished first drop was discarded when a coaching turn moved the revision,
    the in-flight guard cleared, and the next poll restarted the whole build — so the client's
    "building your Mart" loader timed out while the server kept starting over."""
    db = _CasDb(state=None, moves=[_taste_turn])
    mart_module, calls = route(db)

    async def go():
        await mart_module.get_feed(current_user=_FAKE_USER)
        await _drain(mart_module)

    asyncio.run(go())
    assert len(calls) == 1, "a revision-only move must not cost a second SerpAPI+LLM build"
    assert len(db.saved) == 1 and db.state.get("feed")
    assert db.last_built_revision == 5, "the drop records the input it was built from"
    assert db.input_revision == 6, "so the daily refresh still sees the newer input"
    assert _UID not in mart_module._BUILD_FAILURES

    # and the next poll serves it rather than starting another build
    served = asyncio.run(mart_module.get_feed(current_user=_FAKE_USER))
    assert served["data"]["building"] is False and served["data"]["items"]
    assert _UID not in mart_module._BUILDS_IN_FLIGHT, "serving hydrates the stored drop, no build task"
    assert len(db.saved) == 1


def test_first_drop_rebuilds_once_when_the_profile_changed_during_the_build(route):
    def profile_write(db):
        db.input_revision += 1
        db.profile_version += 1

    db = _CasDb(state=None, moves=[profile_write], profile_version=1)
    mart_module, calls = route(db)

    async def go():
        await mart_module.get_feed(current_user=_FAKE_USER)
        await _drain(mart_module)

    asyncio.run(go())
    assert len(calls) == 2, "a real profile change makes the drop stale: rebuild inside the same task"
    assert db.state["_eura_drop_meta"]["profile_version"] == 2
    assert db.last_built_revision == 6


def test_first_drop_rebuilds_from_the_new_ledger_when_the_ledger_changed_during_the_build(route):
    """A revision move that DID write the stored ledger (e.g. a Mart signal from chat) makes the built
    drop stale even with an unchanged profile: installing it would overwrite that write. Rebuild from
    the ledger as it now is."""

    def ledger_write(db):
        db.input_revision += 1
        db.state = {**(db.state or {}), "brand_scores": {"filson": 1.0}}

    db = _CasDb(state={}, moves=[ledger_write])
    mart_module, calls = route(db)

    async def go():
        await mart_module.get_feed(current_user=_FAKE_USER)
        await _drain(mart_module)

    asyncio.run(go())
    assert len(calls) == 2, "a ledger change is a real change: rebuild, never install over it"
    assert calls[1]["state"].get("brand_scores") == {"filson": 1.0}, "the rebuild starts from the new ledger"
    assert db.last_built_revision == 6


def test_the_first_drop_build_turns_off_the_empty_need_retry_and_nothing_else_does(route, monkeypatch):
    """A user watches the loader for this build: no 15-75s end-of-build pause. The switch is scoped to
    the build task, so the request that started it — and every other caller — keeps the default."""
    import services.mart.mart_factory as factory
    from services.mart.harness import feed_blend

    db = _FakeDb(state=None)
    mart_module, _calls = route(db)
    seen = []
    inner = factory.build_mart_for_user

    def _record(user_id, *, db=None, state=None):
        seen.append(feed_blend.EMPTY_NEED_RETRY_ENABLED.get())  # runs in to_thread: the task's context
        return inner(user_id, db=db, state=state)

    monkeypatch.setattr(factory, "build_mart_for_user", _record)

    async def go():
        await mart_module.get_feed(current_user=_FAKE_USER)
        await _drain(mart_module)
        assert feed_blend.EMPTY_NEED_RETRY_ENABLED.get() is True, "must not leak out of the build task"

    asyncio.run(go())
    assert seen == [False]
    assert feed_blend.EMPTY_NEED_RETRY_ENABLED.get() is True


def test_first_drop_does_not_overwrite_a_drop_installed_by_another_path(route):
    def other_install(db):
        db.input_revision += 1
        db.active_drop_id = "someone-else"

    db = _CasDb(state=None, moves=[other_install])
    mart_module, calls = route(db)

    async def go():
        await mart_module.get_feed(current_user=_FAKE_USER)
        await _drain(mart_module)

    asyncio.run(go())
    assert db.saved == [] and db.active_drop_id == "someone-else"
    assert _UID not in mart_module._BUILD_FAILURES
    assert len(calls) == 1


def test_first_drop_latches_failure_when_input_never_settles(route):
    def profile_write(db):
        db.input_revision += 1
        db.profile_version += 1

    db = _CasDb(state=None, moves=[profile_write] * 10)
    mart_module, calls = route(db)

    async def go():
        await mart_module.get_feed(current_user=_FAKE_USER)
        await _drain(mart_module)

    asyncio.run(go())
    assert len(calls) == mart_module._FIRST_BUILD_MAX_BUILDS, "bounded — never an unbounded paid loop"
    assert db.saved == []
    assert _UID in mart_module._BUILD_FAILURES, "the client gets build_failed + Retry, not a silent restart"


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
    mart_module._BUILD_FAILURES.add(_UID)  # stale process-local latch; stored state is authoritative

    async def go():
        resp = await mart_module.get_feed(current_user=_FAKE_USER)
        data = resp["data"]
        assert data["building"] is False
        assert calls[0]["state"] is ledger, "the stored ledger must hydrate the Mart"
        assert db.saved == [], "serving a stored drop must NOT re-persist"
        assert mart_module._BUILDS_IN_FLIGHT == {}, "no background build for a stored drop"
        assert _UID not in mart_module._BUILD_FAILURES, "a real stored drop clears any stale failure latch"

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
        for f in ("product_id", "title", "brand", "price", "currency", "image_url", "product_url", "origin", "mode"):
            assert f in it, f"never-remove item field {f!r} missing"


def test_retired_pagination_params_are_ignored_not_rejected(client):
    # Shipped clients still send ?max_per_gap=3&page=2 — must not 422, must not paginate.
    r = client.get("/mart/feed", params={"max_per_gap": 3, "page": 2})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["page"] == 1 and data["has_more"] is False


def test_retired_feed_item_route_is_gone(client):
    # The inline mart-kitchen's per-card scoring endpoint (GET /mart/feed/item/{id})
    # was deleted (PR #345). The route must no longer be mounted — a hit returns 404,
    # never 200/500. Locks the deletion so nothing silently re-adds it.
    r = client.get("/mart/feed/item/some-product-id")
    assert r.status_code == 404
    # And it is absent from the router's own path table.
    from fastapi.routing import APIRoute

    from api.routes.mart import router as mart_router

    paths = {rt.path for rt in mart_router.routes if isinstance(rt, APIRoute)}
    assert not any("/feed/item" in p for p in paths), f"retired /feed/item still mounted: {paths}"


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
