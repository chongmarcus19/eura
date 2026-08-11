"""`ClosetDatabase.apply_mart_state` — the locked read-modify-write behind the signal routes.

THESE RUN AGAINST THE REAL DATABASE, on purpose, and it is the only way this method can be
validated. Every route test in this slice drives a `_FakeDb` that re-implements the contract in
Python — which proves the ROUTE is correct and proves nothing at all about the SQL. The failure
this method exists to prevent is a lost update between two real transactions, and no fake can
exhibit it: a fake is single-threaded and always "serialises". So the test that matters here is
two real writers racing one row.

`test_the_row_lock_serialises_two_writers` fails on the unlocked version of this method — B reads
0, A and B both write 1, and one tap is gone with nothing in the logs. That is the whole reason
`save_mart_state` was not simply reused.

Each test owns a throwaway `users` row and deletes it, per backend/CLAUDE.md (tests share the real
database — no test DB).

Run:  cd backend && pytest tests/test_mart_state_locked_write.py -q
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.storage.closet_db import ClosetDatabase


@pytest.fixture()
def db() -> ClosetDatabase:
    return ClosetDatabase()


@pytest.fixture()
def user_id(db: ClosetDatabase):
    """A throwaway user row, removed afterwards whatever the test did."""
    uid = db.create_user("ship-ready mart_state probe")
    try:
        yield uid
    finally:
        with db.get_connection() as conn:
            conn.cursor().execute("DELETE FROM users WHERE user_id = %s", (uid,))


def test_write_round_trips_through_the_column(db, user_id):
    wrote = db.apply_mart_state(user_id, lambda _state: {"toward": {"old-money": 2}, "turn": 1})
    assert wrote is True
    assert db.get_mart_state(user_id) == {"toward": {"old-money": 2}, "turn": 1}


def test_mutate_is_handed_the_currently_stored_blob(db, user_id):
    db.save_mart_state(user_id, {"turn": 7})
    seen: list[Any] = []

    def _mutate(state):
        seen.append(state)
        return {"turn": (state or {}).get("turn", 0) + 1}

    db.apply_mart_state(user_id, _mutate)
    assert seen == [{"turn": 7}]
    assert db.get_mart_state(user_id) == {"turn": 8}


def test_none_from_mutate_aborts_the_write(db, user_id):
    db.save_mart_state(user_id, {"turn": 3})
    wrote = db.apply_mart_state(user_id, lambda _state: None)
    assert wrote is False
    assert db.get_mart_state(user_id) == {"turn": 3}, "an aborted mutation must not clear the row"


def test_a_missing_user_row_never_calls_mutate(db):
    """`FOR UPDATE` matches nothing for a user that does not exist. The callback must not run —
    it would build a Mart and compute a ledger that has nowhere to go."""
    called: list[int] = []

    def _mutate(_state):
        called.append(1)
        return {"turn": 1}

    wrote = db.apply_mart_state("00000000-0000-0000-0000-000000000000", _mutate)
    assert wrote is False
    assert called == []


def test_the_row_lock_serialises_two_writers(db, user_id):
    """THE POINT OF THE METHOD. Two writers, one row, overlapping.

    Without `FOR UPDATE` both read 0, both write 1, and one gesture is silently lost. With it, B
    blocks at the SELECT until A commits, then reads what A wrote.
    """
    db.save_mart_state(user_id, {"count": 0})

    a_inside = threading.Event()
    release_a = threading.Event()
    order: list[tuple[str, Any]] = []

    def _slow(state):
        a_inside.set()
        assert release_a.wait(timeout=15), "test never released writer A"
        order.append(("a", (state or {}).get("count")))
        return {"count": (state or {}).get("count", 0) + 1}

    def _fast(state):
        order.append(("b", (state or {}).get("count")))
        return {"count": (state or {}).get("count", 0) + 1}

    ta = threading.Thread(target=db.apply_mart_state, args=(user_id, _slow), daemon=True)
    ta.start()
    assert a_inside.wait(timeout=15), "writer A never entered its mutation"

    tb = threading.Thread(target=db.apply_mart_state, args=(user_id, _fast), daemon=True)
    tb.start()
    time.sleep(0.75)  # let B reach the SELECT ... FOR UPDATE and block there

    assert order == [], "B ran its mutation while A held the row — the lock is not holding"

    release_a.set()
    ta.join(timeout=20)
    tb.join(timeout=20)
    assert not ta.is_alive() and not tb.is_alive()

    assert order == [("a", 0), ("b", 1)], "B must read the value A committed, not the one A read"
    assert db.get_mart_state(user_id) == {"count": 2}, "a lost update — one writer's work vanished"


def test_a_raising_mutation_rolls_back_and_releases_the_row(db, user_id):
    """A bug inside the callback must not leave the row locked for the next request."""
    db.save_mart_state(user_id, {"turn": 1})

    def _boom(_state):
        raise ValueError("engine blew up mid-mutation")

    with pytest.raises(ValueError):
        db.apply_mart_state(user_id, _boom)

    assert db.get_mart_state(user_id) == {"turn": 1}  # rolled back
    # And the row is writable again — this call would hang if the lock had leaked.
    assert db.apply_mart_state(user_id, lambda s: {"turn": s["turn"] + 1}) is True
    assert db.get_mart_state(user_id) == {"turn": 2}
