"""Slice 2, PR-1: `POST /mart/signal` — the shaping loop's production entry point.

The engine half of this has been built and validated for five rounds; what did not exist was a way
for a phone to reach it. `apply_signal`'s only caller in the tree was the harness MCP, so a user
could see a drop and not shape it — no tap persisted, and the feed on day one was the feed on day
thirty. These tests cover the ROUTE, which is where everything new lives.

FOUR THINGS NOTHING ELSE COVERS, and each one is a way this could ship looking healthy:

  1. RESOLUTION IS BY `product_id`, NOT BY TITLE. Since R6 C4 the app renders a CLEANED title while
     `_resolve_card`'s identity path matches the RAW one — so a route that forwarded the displayed
     string would no-op EVERY gesture and still answer 200. The C4-guard test below sends a card
     whose raw title carries a SKU tail and asserts both halves: the id resolves, and the rendered
     title does not.
  2. THE READ THAT COUNTS IS THE LOCKED ONE. The route reads state twice — once cheaply, once
     inside the transaction — and only the second may be applied to. The stale-read test hands the
     mutation a NEWER blob than the outer read saw and asserts the newer one survives.
  3. NOTHING IS WRITTEN WHEN NOTHING HAPPENED. An unresolvable id and a missing drop both answer
     honestly and skip the write, rather than burning a turn and re-persisting an unchanged ledger.
  4. `history` IS CAPPED AT THE PERSISTENCE BOUNDARY. It grows per turn and the whole ledger is one
     JSONB column; the harness never felt this because its history dies with the process.

Offline + deterministic: a fake db (no Postgres) and a REAL Mart (raw_serpapi, fake search + fake
need completer), so `apply_signal` runs for real against a real stored drop.

Run:  cd backend && pytest tests/test_mart_signal_route.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import HTTPException

from services.mart.app_feed import serialize_item
from services.mart.mart_factory import build_mart

_UID = "11111111-2222-3333-4444-555555555555"
_FAKE_USER = {"user_id": _UID}

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": [],
    "owns": ["denim jacket"],
}

_NEEDS = json.dumps(
    [
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "r"},
    ]
)

# A raw merchant title with a SKU tail — `display_title` strips it, so the served title and the
# stored title DIFFER. That difference is the whole point of the C4 guard below.
_RAW_TITLE = "Filson Mackinaw Wool Cruiser | TB0A6VG6"


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title: str, source: str) -> dict:
    return {
        "product_id": "",  # no SerpAPI id -> app_feed mints the `syn_` hash, the harder case
        "title": title,
        "brand": "Filson",
        "price": "$120.00",
        "price_currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/p",
        "source": source,
        "extensions": [],
    }


def _search(query, brands, max_results, start, max_price=None):
    return [_raw(_RAW_TITLE, "filson.com"), _raw("Kapital Ring Coat", "kapital.com")][: max_results or None]


def _offline_mart(state: dict | None = None):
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
        search_fn=_search,
        state=state,
    )


def _stored_state() -> dict:
    """A real persisted ledger: build a drop offline and serialize it exactly as the route does."""
    mart = _offline_mart()
    asyncio.run(mart.ensure_feed())
    return mart.snapshot()["ledger"]


class _FakeDb:
    """The two methods the route uses, with `apply_mart_state`'s real contract.

    `apply_mart_state` hands `mutate` the CURRENTLY STORED blob (that is what SELECT … FOR UPDATE
    does) and writes only when it returns one — so a test can make the stored blob differ from what
    the outer read saw and find out which one the route actually applied to.
    """

    def __init__(self, state: dict | None = None):
        self.state = state
        self.outer_state = state  # what get_mart_state hands back; diverges only in the stale test
        self.writes: list[dict] = []
        self.mutate_calls = 0

    def get_mart_state(self, user_id: str):
        return self.outer_state

    def apply_mart_state(self, user_id: str, mutate) -> bool:
        from services.storage.closet_db import MartStateMutation

        self.mutate_calls += 1
        result = mutate(self.state)
        new_state = result.state if isinstance(result, MartStateMutation) else result
        if new_state is None:
            return False
        self.state = new_state
        self.writes.append(new_state)
        return True


@pytest.fixture()
def route(monkeypatch):
    """The route module with `db` and both factory doors patched to offline construction."""
    import services.mart.mart_factory as factory
    import utils.config as cfg
    from api.routes import mart as mart_module

    monkeypatch.setattr(cfg, "EURA_MART_SURFACE_ENABLED", True)

    def _setup(fake_db: _FakeDb):
        monkeypatch.setattr(mart_module, "db", fake_db)
        monkeypatch.setattr(
            factory, "build_mart_for_user", lambda user_id, *, db=None, state=None: _offline_mart(state=state)
        )
        monkeypatch.setattr(factory, "build_mart", lambda profile, *, state=None, **kw: _offline_mart(state=state))
        return mart_module

    return _setup


def _call(mart_module, **body_kw) -> dict[str, Any]:
    from api.routes.mart import MartSignalRequest

    return asyncio.run(mart_module.post_signal(body=MartSignalRequest(**body_kw), current_user=_FAKE_USER))


def _first_pid(state: dict) -> str:
    """The `product_id` the app was served for the first standalone card in the stored drop."""
    entry = next(e for e in state["feed"]["feed"] if e.get("type") != "look")
    return serialize_item(entry)["product_id"]


# --------------------------------------------------------------------------- #
# The gate + the request contract                                             #
# --------------------------------------------------------------------------- #
def test_route_is_dark_when_the_flag_is_off(route, monkeypatch):
    import utils.config as cfg

    mart_module = route(_FakeDb(_stored_state()))
    monkeypatch.setattr(cfg, "EURA_MART_SURFACE_ENABLED", False)

    with pytest.raises(HTTPException) as e:
        _call(mart_module, signal="positive", product_id="anything")
    assert e.value.status_code == 404
    assert e.value.headers["X-Error-Code"] == "MART_SIGNALS_DISABLED"


@pytest.mark.parametrize("signal", ["", "love", "POSITIVE!", "feedback", "regen"])
def test_unknown_signal_is_rejected(route, signal):
    mart_module = route(_FakeDb(_stored_state()))
    with pytest.raises(HTTPException) as e:
        _call(mart_module, signal=signal, product_id="p")
    assert e.value.status_code == 400


def test_signal_kind_is_case_and_space_forgiving(route):
    """A client sending "Positive" is not a protocol violation worth losing a tap over."""
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)
    resp = _call(mart_module, signal="  Positive ", product_id=_first_pid(state))
    assert resp["data"]["saved"] is True


@pytest.mark.parametrize(
    "kw",
    [
        {},  # neither
        {"product_id": "p", "look_id": "l"},  # both
    ],
)
def test_exactly_one_ref_is_required(route, kw):
    mart_module = route(_FakeDb(_stored_state()))
    with pytest.raises(HTTPException) as e:
        _call(mart_module, signal="positive", **kw)
    assert e.value.status_code == 400


# --------------------------------------------------------------------------- #
# 1. resolution is by product_id, never by the rendered title (the C4 guard)   #
# --------------------------------------------------------------------------- #
def test_positive_on_a_served_product_id_resolves_and_persists(route):
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)
    pid = _first_pid(state)

    resp = _call(mart_module, signal="positive", product_id=pid)

    assert resp["success"] is True
    assert resp["data"]["unresolved"] is False
    assert resp["data"]["saved"] is True
    assert "Saved" in resp["data"]["reply"]
    assert len(db.writes) == 1
    ledger = db.writes[0]
    assert ledger["saved"], "a positive gesture puts the item on the saved shelf"
    assert ledger["saved"][0]["title"] == _RAW_TITLE  # the RAW record, not the rendered one
    assert ledger["turn"] == 1


def test_the_rendered_title_does_not_resolve(route):
    """THE C4 GUARD. `display_title` cleans the served title, so the string the user is looking at
    is NOT the stored identity. If a future change ever makes the route match on it, this passes
    silently in production and every gesture is lost — so it is asserted from the other side."""
    state = _stored_state()
    served = serialize_item(next(e for e in state["feed"]["feed"] if e.get("type") != "look"))
    assert served["title"] != _RAW_TITLE, "fixture is pointless unless the title is actually cleaned"

    db = _FakeDb(state)
    mart_module = route(db)
    resp = _call(mart_module, signal="positive", product_id=served["title"])

    assert resp["data"]["unresolved"] is True
    assert db.writes == [], "an unresolvable ref must not write"


# --------------------------------------------------------------------------- #
# 3. nothing is written when nothing happened                                  #
# --------------------------------------------------------------------------- #
def test_no_stored_drop_answers_honestly_and_never_locks(route):
    db = _FakeDb(None)
    mart_module = route(db)

    resp = _call(mart_module, signal="positive", product_id="whatever")

    assert resp["data"]["unresolved"] is True
    assert db.mutate_calls == 0, "no drop -> the row is never even locked"
    assert db.writes == []


def test_a_looks_own_product_id_is_routed_to_the_look_ref(route):
    """`serialize_look` puts `look:<id>` on the SAME `product_id` field every card uses, so a
    client sending "the product_id of the thing that was tapped" will hand us one eventually. It
    must not fall into the item lookup, which skips look entries and would lose the gesture."""
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)

    resp = _call(mart_module, signal="positive", product_id="look:rugged_casual_fall")

    # No look is in this offline drop (looks=[]), so it still resolves to nothing — the assertion
    # is that it took the LOOK path to get there, not the item path.
    assert resp["data"]["unresolved"] is True
    assert db.mutate_calls == 1, "a look ref reaches the engine rather than the item lookup"


@pytest.mark.parametrize(
    "kw",
    [
        # The rewrite moves a value between fields, so a check placed after it would let a
        # self-contradicting request through by silently discarding `look_id`.
        {"product_id": "look:x", "look_id": "y"},
        {"product_id": "look:"},  # identifies nothing once the prefix is removed
    ],
)
def test_the_look_prefix_rewrite_does_not_widen_the_contract(route, kw):
    mart_module = route(_FakeDb(_stored_state()))
    with pytest.raises(HTTPException) as e:
        _call(mart_module, signal="positive", **kw)
    assert e.value.status_code == 400


def test_a_drop_that_vanished_mid_request_is_reported_unresolved(route):
    """The cheap read saw a drop, the locked read did not. `unresolved` is the client's only
    signal that a tap did not land, so it must not answer False over an empty reply."""
    db = _FakeDb(_stored_state())
    mart_module = route(db)
    db.state = {}  # gone by the time the lock is taken

    resp = _call(mart_module, signal="positive", product_id="anything")

    assert resp["data"]["unresolved"] is True
    assert resp["data"]["reply"]
    assert db.writes == []


def test_unknown_product_id_records_nothing(route):
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)

    resp = _call(mart_module, signal="negative", product_id="syn_deadbeefdeadbeef")

    assert resp["data"]["unresolved"] is True
    assert resp["data"]["saved"] is False
    assert db.writes == []


# --------------------------------------------------------------------------- #
# 2. the read that counts is the locked one                                    #
# --------------------------------------------------------------------------- #
def test_the_mutation_applies_to_the_locked_read_not_the_outer_one(route):
    """Between the cheap read and the lock, another tap can land. The route must build its Mart
    from the blob the transaction read, or it silently reverts whatever arrived in between."""
    old = _stored_state()
    newer = json.loads(json.dumps(old))
    newer["toward"] = {"already-here": 3}  # a signal that landed after the outer read

    db = _FakeDb(newer)
    db.outer_state = old  # what the route saw before taking the lock
    mart_module = route(db)

    _call(mart_module, signal="positive", product_id=_first_pid(old))

    assert db.writes, "the gesture should have landed"
    assert db.writes[0]["toward"].get("already-here") == 3, "the interleaved signal was overwritten"


def test_two_signals_accumulate(route):
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)
    pids = [serialize_item(e)["product_id"] for e in state["feed"]["feed"] if e.get("type") != "look"]

    _call(mart_module, signal="positive", product_id=pids[0])
    _call(mart_module, signal="positive", product_id=pids[1])

    assert len(db.writes) == 2
    assert len(db.writes[-1]["saved"]) == 2, "the second gesture read the first one's write"
    assert db.writes[-1]["turn"] == 2


# --------------------------------------------------------------------------- #
# the seam the fake hides: route -> REAL closet_db -> REAL users.mart_state     #
# --------------------------------------------------------------------------- #
def test_a_tap_lands_in_the_real_column(monkeypatch):
    """Everything above drives a `_FakeDb`, which proves the ROUTE and proves nothing about the
    SQL. This one runs the route against the live database: real get_mart_state, real
    `apply_mart_state` transaction, real JSONB write, read back through the real reader.

    It is the check that catches a fake that has drifted from production — the failure mode this
    codebase has hit before, where a harness observation and the production path turned out to be
    different code."""
    import services.mart.mart_factory as factory
    import utils.config as cfg
    from api.routes import mart as mart_module
    from api.routes.mart import MartSignalRequest
    from services.storage.closet_db import ClosetDatabase

    monkeypatch.setattr(cfg, "EURA_MART_SURFACE_ENABLED", True)
    monkeypatch.setattr(
        factory, "build_mart_for_user", lambda user_id, *, db=None, state=None: _offline_mart(state=state)
    )
    monkeypatch.setattr(factory, "build_mart", lambda profile, *, state=None, **kw: _offline_mart(state=state))

    real_db = ClosetDatabase()
    monkeypatch.setattr(mart_module, "db", real_db)
    uid = real_db.create_user("ship-ready signal probe")
    try:
        state = _stored_state()
        assert real_db.save_mart_state(uid, state) is True

        resp = asyncio.run(
            mart_module.post_signal(
                body=MartSignalRequest(signal="positive", product_id=_first_pid(state)),
                current_user={"user_id": uid},
            )
        )

        assert resp["data"]["saved"] is True
        stored = real_db.get_mart_state(uid)
        assert stored["saved"], "the like never reached the column"
        assert stored["saved"][0]["title"] == _RAW_TITLE
        assert stored["turn"] == 1
        assert stored["feed"] == state["feed"], "a gesture must not disturb the stored drop"
    finally:
        with real_db.get_connection() as conn:
            conn.cursor().execute("DELETE FROM users WHERE user_id = %s", (uid,))


# --------------------------------------------------------------------------- #
# 4. history is capped at the persistence boundary                             #
# --------------------------------------------------------------------------- #
def test_history_is_capped_before_it_is_persisted(route):
    from api.routes.mart import _HISTORY_CAP

    state = _stored_state()
    state["history"] = [{"turn": i, "kind": "positive", "reply": "x"} for i in range(_HISTORY_CAP + 40)]
    db = _FakeDb(state)
    mart_module = route(db)

    _call(mart_module, signal="positive", product_id=_first_pid(state))

    history = db.writes[0]["history"]
    assert len(history) == _HISTORY_CAP
    assert history[-1]["kind"] == "positive"  # the newest turn is the one kept, not the oldest
    assert history[0]["turn"] != 0, "the cap trims from the FRONT — old turns go, recent ones stay"


# --------------------------------------------------------------------------- #
# a negative is a different write                                              #
# --------------------------------------------------------------------------- #
def test_negative_excludes_the_item_and_does_not_save_it(route):
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)

    resp = _call(mart_module, signal="negative", product_id=_first_pid(state))

    assert resp["data"]["saved"] is False
    ledger = db.writes[0]
    assert ledger["disliked_items"], "a card dislike is a terminal per-item exclude"
    assert not ledger["saved"]


# --------------------------------------------------------------------------- #
# 6. undo — the client contract                                                #
#                                                                               #
# The engine's undo is covered in test_mart_undo.py. What is only observable    #
# HERE is the response shape the app drives its controls from.                  #
# --------------------------------------------------------------------------- #


def test_undo_reverses_a_like_and_says_which_way_it_went(route):
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)
    pid = _first_pid(state)

    _call(mart_module, signal="positive", product_id=pid)
    db.state = db.writes[-1]  # the undo runs against the ledger the like just wrote

    resp = _call(mart_module, signal="undo", product_id=pid)

    assert resp["data"]["unresolved"] is False
    assert resp["data"]["undid"] == "positive", "the client cannot tell a restored like from a lifted dislike otherwise"
    assert resp["data"]["saved"] is False, "an undo must never re-assert the state it just removed"
    assert resp["data"]["reply"] == "", "an undo is a toggle; Eura does not narrate a button press"
    assert db.writes[-1]["saved"] == [], "the shelf is actually cleared"


def test_undo_of_something_never_reacted_to_writes_nothing(route):
    state = _stored_state()
    db = _FakeDb(state)
    mart_module = route(db)

    resp = _call(mart_module, signal="undo", product_id=_first_pid(state))

    assert resp["data"]["unresolved"] is True
    assert db.writes == [], "nothing to undo must not write a ledger"


def test_undo_is_an_accepted_signal_kind(route):
    """`SIGNAL_KINDS` gates the route before the engine ever sees it — a kind the engine handles
    but the route rejects fails with a 400 that looks like a client bug."""
    from api.routes.mart import SIGNAL_KINDS

    assert "undo" in SIGNAL_KINDS
