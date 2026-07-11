"""DbStateStore — the DB-backed sandbox StateStore that CONVERGES onto the prod seam (CD #294).

DbStateStore SPLITS the wrapped `{slug, ledger, meta}` payload:
  - ledger -> users.mart_state (the exact save_mart_state/get_mart_state the app route uses)
  - meta   -> the sandbox_state table (sandbox-only experiment bookkeeping)

Fully offline: a fake DB backs both homes (a mart_state dict + a sandbox_state dict) and simulates
the JSONB round-trip for meta. `resolve_uuid` is injected so no heavy eura_mcp import is pulled.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from services.sim.harness.state_store import DbStateStore, StateStoreError


class _FakeCursor:
    def __init__(self, sandbox_meta: dict, mart_state: dict, log: list):
        self._meta = sandbox_meta
        self._mart = mart_state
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
            self._meta[slug] = json.loads(wrapped.dumps(wrapped.adapted))  # simulate JSONB normalize
            self.rowcount = 1
        elif s.startswith("select payload from sandbox_state where slug"):
            (slug,) = params
            self._result = [{"payload": self._meta[slug]}] if slug in self._meta else []
        elif s.startswith("delete from sandbox_state where slug"):
            (slug,) = params
            self.rowcount = 1 if slug in self._meta else 0
            self._meta.pop(slug, None)
        elif s.startswith("update users set mart_state = null where user_id"):
            (uuid,) = params
            self.rowcount = 1 if uuid in self._mart else 0
            self._mart.pop(uuid, None)
        elif s.startswith("select 1 from sandbox_state where slug"):
            (slug,) = params
            self._result = [{"one": 1}] if slug in self._meta else []
        elif s.startswith("select slug from sandbox_state"):
            self._result = [{"slug": k} for k in sorted(self._meta)]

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
        self.sandbox_meta: dict = {}  # slug -> meta (the sandbox_state table)
        self.mart_state: dict = {}  # uuid -> ledger (users.mart_state)
        self.log: list = []

    def get_connection(self):
        return _FakeConn(_FakeCursor(self.sandbox_meta, self.mart_state, self.log))

    # The prod ledger seam the store now converges onto.
    def save_mart_state(self, uuid, ledger):
        self.mart_state[uuid] = ledger
        return True

    def get_mart_state(self, uuid):
        return self.mart_state.get(uuid)


def _store(db=None):
    return DbStateStore(db=db or _FakeDB(), resolve_uuid=lambda slug: f"uuid::{slug}")


def test_ledger_goes_to_mart_state_meta_goes_to_sandbox_state():
    db = _FakeDB()
    s = _store(db)
    s.save("test_sim_a", {"slug": "test_sim_a", "ledger": {"turn": 3, "feed": [1]}, "meta": {"persona_id": "rugged"}})
    # Convergence: the LEDGER lands in users.mart_state (the prod column), keyed by the user uuid.
    assert db.mart_state["uuid::test_sim_a"] == {"turn": 3, "feed": [1]}
    # The META lands in sandbox_state, keyed by slug — and NOT the ledger.
    assert db.sandbox_meta["test_sim_a"] == {"persona_id": "rugged"}


def test_roundtrip_reassembles_both_halves():
    s = _store()
    assert s.load("test_sim_a") is None
    payload = {"slug": "test_sim_a", "ledger": {"turn": 5, "toward": {"navy": 2}}, "meta": {"variant": "A"}}
    s.save("test_sim_a", payload)
    assert s.load("test_sim_a") == payload


def test_create_with_null_ledger_writes_meta_only():
    db = _FakeDB()
    s = _store(db)
    # create() persists {ledger: None, meta} before the first feed.
    s.save("test_sim_a", {"slug": "test_sim_a", "ledger": None, "meta": {"seed": {"occasion": "wedding"}}})
    assert "uuid::test_sim_a" not in db.mart_state  # no ledger write yet
    assert db.sandbox_meta["test_sim_a"] == {"seed": {"occasion": "wedding"}}
    # load reflects the pre-feed state.
    assert s.load("test_sim_a") == {"slug": "test_sim_a", "ledger": None, "meta": {"seed": {"occasion": "wedding"}}}


def test_load_none_when_neither_home_has_state():
    s = _store()
    assert s.load("test_sim_ghost") is None


def test_delete_clears_both_homes():
    db = _FakeDB()
    s = _store(db)
    s.save("test_sim_a", {"ledger": {"turn": 1}, "meta": {"x": 1}})
    assert s.delete("test_sim_a") is True
    assert "test_sim_a" not in db.sandbox_meta
    assert "uuid::test_sim_a" not in db.mart_state
    assert s.load("test_sim_a") is None
    assert s.delete("test_sim_a") is False  # idempotent


def test_meta_datetime_stringifies():
    s = _store()
    dt = datetime(2026, 7, 10, tzinfo=timezone.utc)
    s.save("test_sim_a", {"ledger": None, "meta": {"last_delta_at": dt}})
    loaded = s.load("test_sim_a")
    assert isinstance(loaded["meta"]["last_delta_at"], str)
    assert "2026-07-10" in loaded["meta"]["last_delta_at"]


def test_exists_and_list_track_the_sandbox_roster():
    db = _FakeDB()
    s = _store(db)
    assert s.exists("test_sim_a") is False
    s.save("test_sim_b", {"ledger": None, "meta": {}})
    s.save("test_sim_a", {"ledger": None, "meta": {}})
    assert s.exists("test_sim_a") is True
    # A stray non-test row in the meta table is filtered out defensively.
    db.sandbox_meta["prod_user_1"] = {}
    assert s.list_slugs() == ["test_sim_a", "test_sim_b"]


def test_backcompat_unwraps_old_full_payload_row():
    # #369 briefly stored the FULL {slug, ledger, meta} in sandbox_state before the split.
    # load() must unwrap it: take inner meta, and recover the inner ledger when mart_state is empty.
    db = _FakeDB()
    s = _store(db)
    db.sandbox_meta["test_sim_a"] = {
        "slug": "test_sim_a",
        "ledger": {"turn": 9, "feed": ["old"]},
        "meta": {"persona_id": "legacy"},
    }
    loaded = s.load("test_sim_a")
    assert loaded == {"slug": "test_sim_a", "ledger": {"turn": 9, "feed": ["old"]}, "meta": {"persona_id": "legacy"}}


def test_backcompat_prefers_migrated_mart_state_ledger_over_old_blob():
    # If the ledger has since been written to users.mart_state, that wins over the stale inner one.
    db = _FakeDB()
    s = _store(db)
    db.mart_state["uuid::test_sim_a"] = {"turn": 20}  # freshly migrated
    db.sandbox_meta["test_sim_a"] = {"slug": "test_sim_a", "ledger": {"turn": 9}, "meta": {"variant": "B"}}
    loaded = s.load("test_sim_a")
    assert loaded["ledger"] == {"turn": 20}
    assert loaded["meta"] == {"variant": "B"}


@pytest.mark.parametrize("slug", ["prod_user", "../escape", "test_sim/x", "", "nope"])
def test_guardrail_rejects_non_test_and_unsafe_slugs(slug):
    s = _store()
    for op in (lambda: s.save(slug, {}), lambda: s.load(slug), lambda: s.delete(slug), lambda: s.exists(slug)):
        with pytest.raises(StateStoreError):
            op()
