"""Mart persistence contract — CD #294 fix (a): snapshot/load_state must restore feed + turn +
dirty so REOPENING a persisted user does NOT regenerate the feed (which burns SerpAPI/LLM and
advances the no-repeat window before the user acts). This is the load-bearing fix for the sandbox.

Fully offline: a deterministic search_fn + fixed need completer, with_taste off. No LLM, no network.

Run:  cd backend && pytest tests/test_mart_persistence.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import Mart

_PROFILE = {
    "gender": "men",
    "taste_identity": "rugged-casual menswear",
    "preferences": ["earthy tones"],
    "rejections": ["flashy"],
    "owns": ["denim jacket"],
}

_NEEDS = json.dumps(
    [
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "x"},
        {"category": "knitwear", "query": "wool sweater", "intent": "open", "origin": "affinity", "rationale": "x"},
    ]
)


def _const(content: str):
    async def fn(prompt: str) -> str:
        return content

    return fn


class _CountingSearch:
    """A deterministic search_fn that COUNTS how many times it is invoked — the probe for
    'did reopening regenerate the feed?' (a regen fires fresh search calls)."""

    def __init__(self):
        self.calls = 0

    def __call__(self, query, brands, max_results, start, max_price=None):
        self.calls += 1
        return [
            {
                "product_id": f"{query} item",
                "title": f"{query} item",
                "brand": (query.split()[0] if query else "b"),
                "price": "$80.00",
                "currency": "USD",
                "image_url": "",
                "product_url": f"https://b.com/{query}",
                "source": "b.com",
                "extensions": [],
            }
        ][:max_results]


def _mart(search, *, state=None):
    return Mart(
        _PROFILE,
        with_taste=False,
        grade_looks=False,
        resolve_links=False,
        use_vision=False,
        search_fn=search,
        need_completer=_const(_NEEDS),
        feedback_completer=_const(json.dumps({"toward": ["old-money"]})),
        state=state,
    )


def test_snapshot_ledger_carries_feed_turn_dirty():
    m = _mart(_CountingSearch())

    async def go():
        await m.ensure_feed()
        await m.apply_feedback("more old money")  # advances turn, dirties
        return m.snapshot()

    snap = asyncio.run(go())
    ledger = snap["ledger"]
    assert "feed" in ledger and ledger["feed"] is not None
    assert ledger["turn"] == m.turn and ledger["turn"] >= 1
    assert "dirty" in ledger


def test_reopen_does_not_regenerate_the_feed():
    # THE LOAD-BEARING FIX: hydrate a fresh Mart from a persisted ledger and read the feed —
    # it must return the SAME feed with ZERO new search calls (no silent regen).
    search1 = _CountingSearch()
    m1 = _mart(search1)
    snap = asyncio.run(m1.ensure_feed()) and m1.snapshot()
    built_calls = search1.calls
    assert built_calls > 0  # the first build DID search

    search2 = _CountingSearch()
    m2 = _mart(search2, state=snap["ledger"])
    reopened = asyncio.run(m2.ensure_feed())
    assert search2.calls == 0, "reopening regenerated the feed (fix a regression)"
    assert reopened == m1.feed  # byte-identical restored drop


def test_reopen_preserves_no_repeat_window():
    # the no-repeat window (drops_shown) must survive the round-trip, else a reopened user
    # re-sees items the pre-reopen session already showed.
    m1 = _mart(_CountingSearch())
    asyncio.run(m1.ensure_feed())
    snap = m1.snapshot()
    assert snap["ledger"]["drops_shown"], "the first drop recorded no shown ids"
    m2 = _mart(_CountingSearch(), state=snap["ledger"])
    assert m2.drops_shown == m1.drops_shown
    assert m2.shown_total() == m1.shown_total()


def test_load_state_unwraps_a_full_snapshot():
    # a caller may hand load_state the FULL snapshot() (not just its ledger) — it unwraps to the
    # ledger, so toward is the real value, not the lossy state-view (which filters away < promote).
    m = _mart(_CountingSearch())

    async def go():
        await m.ensure_feed()
        await m.apply_feedback("more old money")
        return m.snapshot()

    snap = asyncio.run(go())
    m2 = _mart(_CountingSearch(), state=snap)  # the WHOLE snapshot, not snap["ledger"]
    assert m2.toward.get("old-money") == 1
    assert m2.feed is not None and m2.feed == m.feed


def test_legacy_ledger_without_feed_defaults_clean():
    # a pre-#294 ledger (no feed/turn/dirty keys) hydrates to the constructor defaults, so an old
    # persisted user still loads — feed None (will build on first ensure_feed), turn 0, dirty True.
    m = _mart(_CountingSearch(), state={"toward": {"x": 1}})
    assert m.feed is None
    assert m.turn == 0
    assert m.dirty is True
    assert m.toward == {"x": 1}
