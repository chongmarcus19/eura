"""DbStateStore — the DB-backed sandbox StateStore (CD #294 "DB later").

Fully offline: a fake DB simulates the JSONB round-trip (serialize-with-default=str -> parse-back)
so the store's SQL, guardrail, and payload handling are exercised without a real Postgres. Mirrors
the JsonStateStore contract in test_sim_sandbox.py.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from services.sim.harness.state_store import DbStateStore, StateStoreError


class _FakeCursor:
    def __init__(self, store: dict, log: list):
        self._store = store
        self._log = log
        self._result: list | None = None
        self.rowcount = 0

    def execute(self, sql, params=None):
        s = " ".join(sql.split()).lower()
        self._log.append(s)
        self._result = None
        self.rowcount = 0
        if s.startswith("create table"):
            return
        if s.startswith("insert into sandbox_state"):
            slug, wrapped = params
            # Simulate JSONB: serialize via the store's own dumps (default=str), parse back to a dict.
            self._store[slug] = json.loads(wrapped.dumps(wrapped.adapted))
            self.rowcount = 1
        elif s.startswith("select payload from sandbox_state where slug"):
            (slug,) = params
            self._result = [{"payload": self._store[slug]}] if slug in self._store else []
        elif s.startswith("delete from sandbox_state where slug"):
            (slug,) = params
            self.rowcount = 1 if slug in self._store else 0
            self._store.pop(slug, None)
        elif s.startswith("select 1 from sandbox_state where slug"):
            (slug,) = params
            self._result = [{"one": 1}] if slug in self._store else []
        elif s.startswith("select slug from sandbox_state"):
            self._result = [{"slug": k} for k in sorted(self._store)]

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return list(self._result or [])


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self._cursor


class _FakeDB:
    def __init__(self):
        self.store: dict = {}
        self.log: list = []

    def get_connection(self):
        return _FakeConn(_FakeCursor(self.store, self.log))


def _store():
    return DbStateStore(db=_FakeDB())


def test_roundtrip():
    s = _store()
    assert s.load("test_sim_a") is None
    s.save("test_sim_a", {"ledger": {"feed": [1, 2], "turn": 3}, "meta": {"persona": "rugged"}})
    assert s.load("test_sim_a") == {"ledger": {"feed": [1, 2], "turn": 3}, "meta": {"persona": "rugged"}}


def test_save_overwrites_in_place():
    s = _store()
    s.save("test_sim_a", {"turn": 1})
    s.save("test_sim_a", {"turn": 2})
    assert s.load("test_sim_a") == {"turn": 2}


def test_datetime_payload_stringifies_not_raises():
    # JsonStateStore uses default=str; DbStateStore must match so a datetime in the ledger persists.
    s = _store()
    dt = datetime(2026, 7, 10, tzinfo=timezone.utc)
    s.save("test_sim_a", {"meta": {"last_delta_at": dt}})
    loaded = s.load("test_sim_a")
    assert isinstance(loaded["meta"]["last_delta_at"], str)
    assert "2026-07-10" in loaded["meta"]["last_delta_at"]


def test_delete_is_idempotent():
    s = _store()
    s.save("test_sim_a", {"x": 1})
    assert s.delete("test_sim_a") is True
    assert s.delete("test_sim_a") is False  # already gone -> clean False, no error
    assert s.load("test_sim_a") is None


def test_exists():
    s = _store()
    assert s.exists("test_sim_a") is False
    s.save("test_sim_a", {"x": 1})
    assert s.exists("test_sim_a") is True


def test_list_slugs_sorted_and_filtered():
    db = _FakeDB()
    s = DbStateStore(db=db)
    s.save("test_sim_b", {"x": 1})
    s.save("test_sim_a", {"x": 1})
    # A non-test row can't be written through the guard; inject one to prove the read filters it.
    db.store["prod_user_1"] = {"x": 1}
    assert s.list_slugs() == ["test_sim_a", "test_sim_b"]


def test_ensure_table_is_created():
    s = _store()
    s.save("test_sim_a", {"x": 1})
    # The store's fake db logs SQL onto a fresh cursor each connection; assert a CREATE TABLE fired.
    # (Use a shared-db instance so the log persists across the save's connection.)
    db = _FakeDB()
    DbStateStore(db=db).save("test_sim_z", {"x": 1})
    assert any(sql.startswith("create table") for sql in db.log)


@pytest.mark.parametrize("slug", ["prod_user", "../escape", "test_sim/x", "", "nope"])
def test_guardrail_rejects_non_test_and_unsafe_slugs(slug):
    s = _store()
    for op in (lambda: s.save(slug, {}), lambda: s.load(slug), lambda: s.delete(slug), lambda: s.exists(slug)):
        with pytest.raises(StateStoreError):
            op()
