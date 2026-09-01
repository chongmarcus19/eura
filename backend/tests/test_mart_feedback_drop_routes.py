"""Slice 2, PR-2: `POST /mart/feedback` and `POST /mart/drop`.

A gesture is free — `apply_signal` runs off a stored drop with no network — which is what let PR-1
do the whole thing inside a row lock. These two are not free, and the tests that matter here are
the ones about WHERE the expensive part happens:

  FEEDBACK classifies through an LLM. The route makes that call OUTSIDE the lock and REPLAYS the
  captured response inside it, so `apply_feedback` runs for real against the locked blob with no
  network in the transaction. `test_feedback_makes_exactly_one_model_call` is the assertion that
  the replay is real: a second call would mean the LLM is being hit while the row is held.

  DROP is a ~50s rebuild, so it runs in a background task like the first build. Its write is
  guarded by the ledger's `turn`: a gesture landing mid-rebuild means the fresh drop is DISCARDED
  rather than written over it. `test_drop_is_discarded_when_a_gesture_landed_mid_rebuild` pins that
  trade, because it is the one place this slice deliberately throws work away.

Offline + deterministic: fake db, fake completers, real Mart.

Run:  cd backend && pytest tests/test_mart_feedback_drop_routes.py -q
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

from services.mart.mart_factory import build_mart

_UID = "11111111-2222-3333-4444-555555555555"
_FAKE_USER = {"user_id": _UID}

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": [],
    "rejections": [],
    "owns": [],
}

_NEEDS = json.dumps(
    [{"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "r"}]
)

# What the feedback classifier is asked to produce, and what the replay must reproduce byte-for-byte.
_FEEDBACK_JSON = json.dumps({"toward": ["old money"], "away": ["streetwear"], "target_negative": []})


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


def _raw(title: str, source: str) -> dict:
    return {
        "product_id": f"pid-{source}",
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
    return [_raw(f"{query} jacket", "filson.com"), _raw(f"{query} coat", "kapital.com")][: max_results or None]


def _offline_mart(state: dict | None = None, **kw):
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
        **kw,
    )


def _stored_state() -> dict:
    mart = _offline_mart()
    asyncio.run(mart.ensure_feed())
    return mart.snapshot()["ledger"]


class _FakeDb:
    def __init__(self, state: dict | None = None):
        self.state = state
        self.writes: list[dict] = []
        self.candidate: dict | None = None
        self.revision = 0

    def get_mart_state(self, user_id: str):
        return self.state

    def apply_mart_state(self, user_id: str, mutate) -> bool:
        from services.storage.closet_db import MartStateMutation

        result = mutate(self.state)
        new_state = result.state if isinstance(result, MartStateMutation) else result
        if new_state is None:
            return False
        if isinstance(result, MartStateMutation) and result.affects_next_drop:
            self.revision += 1
        self.state = new_state
        self.writes.append(new_state)
        return True

    def get_mart_daily_context(self, user_id: str):
        return {
            "mart_state": self.state,
            "mart_candidate_state": self.candidate,
            "mart_input_revision": self.revision,
        }

    def save_mart_candidate_if_current(
        self, user_id, baseline_revision, target_day, drop_id, candidate_state, delta
    ) -> bool:
        if self.revision != baseline_revision or self.candidate is not None:
            return False
        self.candidate = candidate_state
        self.writes.append(candidate_state)
        return True

    def record_unchanged_mart_attempt(self, *args) -> bool:
        return self.revision == args[1]


@pytest.fixture()
def route(monkeypatch):
    import services.mart.harness.mart as harness_mart
    import services.mart.mart_factory as factory
    import utils.config as cfg
    from api.routes import mart as mart_module

    monkeypatch.setattr(cfg, "EURA_MART_SURFACE_ENABLED", True)

    calls: dict[str, int] = {"model": 0}

    def _setup(fake_db: _FakeDb, *, model_response: str | Any = _FEEDBACK_JSON):
        monkeypatch.setattr(mart_module, "db", fake_db)
        mart_module._DROPS_IN_FLIGHT.clear()

        monkeypatch.setattr(
            factory, "build_mart_for_user", lambda user_id, *, db=None, state=None: _offline_mart(state=state)
        )
        monkeypatch.setattr(
            factory, "build_mart", lambda profile, *, state=None, **kw: _offline_mart(state=state, **kw)
        )

        async def _model(prompt: str) -> str:
            calls["model"] += 1
            if isinstance(model_response, Exception):
                raise model_response
            return model_response

        monkeypatch.setattr(harness_mart, "_default_completer", _model)
        return mart_module, calls

    return _setup


def _feedback(mart_module, message: str) -> dict[str, Any]:
    from api.routes.mart import MartFeedbackRequest

    return asyncio.run(mart_module.post_feedback(body=MartFeedbackRequest(message=message), current_user=_FAKE_USER))


def _drop(mart_module) -> dict[str, Any]:
    async def go():
        resp = await mart_module.post_drop(current_user=_FAKE_USER)
        task = mart_module._DROPS_IN_FLIGHT.get(_UID)
        if task:
            await task
        return resp

    return asyncio.run(go())


# --------------------------------------------------------------------------- #
# the gate + the request contract                                             #
# --------------------------------------------------------------------------- #
def test_both_routes_are_dark_when_the_flag_is_off(route, monkeypatch):
    import utils.config as cfg

    mart_module, _ = route(_FakeDb(_stored_state()))
    monkeypatch.setattr(cfg, "EURA_MART_SURFACE_ENABLED", False)

    for call in (lambda: _feedback(mart_module, "less streetwear"), lambda: _drop(mart_module)):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 404
        assert e.value.headers["X-Error-Code"] == "MART_SIGNALS_DISABLED"


@pytest.mark.parametrize("message", ["", "   "])
def test_empty_feedback_is_rejected(route, message):
    mart_module, _ = route(_FakeDb(_stored_state()))
    with pytest.raises(HTTPException) as e:
        _feedback(mart_module, message)
    assert e.value.status_code == 400


def test_no_stored_drop_writes_nothing(route):
    db = _FakeDb(None)
    mart_module, calls = route(db)

    fb = _feedback(mart_module, "less streetwear")
    drop = _drop(mart_module)

    assert fb["data"]["unresolved"] is True
    assert drop["data"]["building"] is False
    assert db.writes == []
    assert calls["model"] == 0, "no drop -> the model is never called either"


# --------------------------------------------------------------------------- #
# feedback: classify outside the lock, replay inside it                        #
# --------------------------------------------------------------------------- #
def test_feedback_applies_the_nudge_to_the_ledger(route):
    db = _FakeDb(_stored_state())
    mart_module, _ = route(db)

    resp = _feedback(mart_module, "less streetwear, more old-money")

    assert resp["success"] is True
    assert len(db.writes) == 1
    ledger = db.writes[0]
    assert ledger["toward"], "the nudge's toward half landed"
    assert ledger["away"], "the nudge's away half landed"
    assert ledger["turn"] == 1


def test_feedback_makes_exactly_one_model_call(route):
    """THE REPLAY ASSERTION. The classify happens outside the lock and its raw response is replayed
    inside; a second call here would mean the LLM is being hit while the row is held — the one
    thing `apply_mart_state`'s contract forbids."""
    db = _FakeDb(_stored_state())
    mart_module, calls = route(db)

    _feedback(mart_module, "less streetwear, more old-money")

    assert calls["model"] == 1


def test_feedback_does_not_regen_on_the_request(route):
    """`apply_feedback` defaults `regen_now=True` — correct for the harness, a ~50s rebuild here.
    The stored feed must come back untouched, with the ledger dirtied for the next drop."""
    state = _stored_state()
    before = json.dumps(state["feed"])
    db = _FakeDb(state)
    mart_module, _ = route(db)

    resp = _feedback(mart_module, "more old-money")

    assert json.dumps(db.writes[0]["feed"]) == before
    assert db.writes[0]["dirty"] is True
    assert resp["data"]["dirty"] is True, "the client is told the drop is now stale"


def test_feedback_records_nothing_when_the_model_is_unreachable(route):
    """`classify_feedback` degrades to an empty Feedback on failure — a turn that changed nothing,
    which would read to the user as "heard, and ignored". Say it wasn't heard, and write nothing."""
    db = _FakeDb(_stored_state())
    mart_module, _ = route(db, model_response=RuntimeError("model down"))

    resp = _feedback(mart_module, "less streetwear")

    assert resp["data"]["unresolved"] is True
    assert "couldn't read that" in resp["data"]["reply"]
    assert db.writes == []


# --------------------------------------------------------------------------- #
# drop: rebuild outside the lock, guard the write                              #
# --------------------------------------------------------------------------- #
def test_drop_rebuilds_and_persists(route):
    db = _FakeDb(_stored_state())
    mart_module, _ = route(db)

    resp = _drop(mart_module)

    assert resp["data"]["building"] is True
    assert len(db.writes) == 1
    assert db.candidate is db.writes[0], "the rebuilt drop is queued, not written active"
    assert db.writes[0]["turn"] == 1  # commit_drop counted a turn
    assert db.writes[0]["drops_shown"], "the rebuilt drop entered the no-repeat window"


def test_drop_is_idempotent_while_one_is_in_flight(route):
    db = _FakeDb(_stored_state())
    mart_module, _ = route(db)

    async def go():
        first = await mart_module.post_drop(current_user=_FAKE_USER)
        second = await mart_module.post_drop(current_user=_FAKE_USER)
        assert first["data"]["building"] and second["data"]["building"]
        task = mart_module._DROPS_IN_FLIGHT.get(_UID)
        if task:
            await task

    asyncio.run(go())
    assert len(db.writes) == 1, "a second request must not start a second sweep"


def test_drop_is_discarded_when_a_gesture_landed_mid_rebuild(route):
    """THE TRADE, PINNED. A rebuild takes ~50s and a tap can land inside that window. Writing the
    fresh drop would erase the tap silently; discarding it costs a SerpAPI sweep and one more press
    of the button, and the user can see that nothing changed. If this test is ever inverted, that
    ruling is what changed."""
    state = _stored_state()
    db = _FakeDb(state)
    mart_module, _ = route(db)

    async def go():
        await mart_module.post_drop(current_user=_FAKE_USER)
        # A gesture lands while the sweep runs: the stored ledger's turn moves.
        moved = json.loads(json.dumps(db.state))
        moved["turn"] = (moved.get("turn") or 0) + 1
        db.state = moved
        db.revision += 1
        task = mart_module._DROPS_IN_FLIGHT.get(_UID)
        if task:
            await task

    asyncio.run(go())

    assert db.writes == [], "the candidate must not overwrite the gesture"
    assert db.state["turn"] == (state.get("turn") or 0) + 1


def test_a_failed_rebuild_writes_nothing_and_frees_the_guard(route, monkeypatch):
    """SerpAPI down, the LLM refusing, a bug in the blend — the sweep raises. The stored drop must
    survive untouched (the user still has something to look at) and the in-flight guard must clear,
    or the user can never ask for a drop again until the process restarts."""
    import services.mart.mart_factory as factory

    state = _stored_state()
    db = _FakeDb(state)
    mart_module, _ = route(db)

    def _explodes(user_id, *, db=None, state=None):
        mart = _offline_mart(state=state)

        async def _boom(*a, **k):
            raise RuntimeError("SerpAPI is down")

        mart.commit_drop = _boom
        return mart

    monkeypatch.setattr(factory, "build_mart_for_user", _explodes)

    resp = _drop(mart_module)

    assert resp["data"]["building"] is True  # the client was told a sweep started, which it did
    assert db.writes == []
    assert db.state == state, "the drop the user already had must survive a failed rebuild"
    assert _UID not in mart_module._DROPS_IN_FLIGHT, "a failed sweep must not wedge the guard"


def test_drop_history_is_capped_before_it_is_persisted(route):
    from api.routes.mart import _HISTORY_CAP

    state = _stored_state()
    state["history"] = [{"turn": i, "kind": "drop", "reply": "x"} for i in range(_HISTORY_CAP + 20)]
    db = _FakeDb(state)
    mart_module, _ = route(db)

    _drop(mart_module)

    assert len(db.writes[0]["history"]) == _HISTORY_CAP


def test_drop_in_flight_guard_clears_after_completion(route):
    db = _FakeDb(_stored_state())
    mart_module, _ = route(db)

    _drop(mart_module)

    assert _UID not in mart_module._DROPS_IN_FLIGHT
