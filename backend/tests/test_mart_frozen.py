"""Tests for the frozen search fixtures (deterministic A/B).

Offline: a deterministic FAKE real_fn stands in for SerpAPI (varies by query/brands
so the cache is actually exercised). with_taste=False keeps the LLM out, so a frozen
replay is fully deterministic — which is exactly what these assert.

Run:  cd backend && pytest tests/test_mart_frozen.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness import runner
from services.mart.harness.frozen import (
    _call_key,
    frozen_search,
    load_fixture,
    recording_search,
    save_fixture,
)


def _deterministic_real_fn(calls: list | None = None):
    """A fake 'SerpAPI' whose output depends only on its inputs (so it's stable),
    but which RECORDS each call so we can prove the recorder dedupes."""

    def _fn(query, brands, max_results, start):
        if calls is not None:
            calls.append((query, tuple(brands) if brands else None))
        b = ",".join(brands) if brands else "open"
        return [
            {
                "product_id": f"{query[:6]}|{b}|{i}",
                "title": f"{query} result {i}",
                "brand": (brands[0] if brands else "Generic"),
                "price": "$100.00",
                "currency": "USD",
                "image_url": "https://img/x.jpg",
                "product_url": f"https://shop.com/{i}",
                "source": "shop.com",
                "rating": 4.5,
                "reviews": 10,
            }
            for i in range(2)
        ]

    return _fn


def test_recording_dedupes_distinct_calls():
    """The recorder fetches each distinct (query, brands) ONCE; repeats are served
    from the store, so running several configs doesn't re-hit the real API."""
    calls: list = []
    store: dict = {}
    rec = recording_search(_deterministic_real_fn(calls), store)
    rec("black boots", None, 10, 0)
    rec("black boots", None, 10, 0)  # same call -> no second real fetch
    rec("black boots", ["dr_martens"], 10, 0)  # different brands -> new key
    assert len(calls) == 2  # only two real fetches despite three calls
    assert len(store) == 2


def test_frozen_serves_and_tracks_misses():
    store: dict = {}
    recording_search(_deterministic_real_fn(), store)("knit sweater", None, 10, 0)
    fz = frozen_search(store)
    assert fz("knit sweater", None, 10, 0)[0]["title"] == "knit sweater result 0"
    # A call not in the fixture is a tracked miss (returns empty by default).
    assert fz("never recorded", None, 10, 0) == []
    assert fz.misses == [_call_key("never recorded", None, 10, 0)]


def test_frozen_raise_on_miss():
    fz = frozen_search({}, on_miss="raise")
    with pytest.raises(KeyError):
        fz("anything", None, 10, 0)


def test_save_load_roundtrip(tmp_path):
    store: dict = {}
    recording_search(_deterministic_real_fn(), store)("q", ["b1", "b2"], 10, 0)
    path = save_fixture(store, tmp_path / "fix" / "set.json")
    assert path.exists()
    assert load_fixture(path) == store


def test_frozen_replay_is_deterministic_across_runs():
    """The headline guarantee: record once, then two compare_engines runs over the
    frozen fixture produce IDENTICAL deltas — no live/timeout variance. (with_taste
    off; the brand graph used by the gate/grader is read-only + deterministic.)"""
    store: dict = {}
    rec = recording_search(_deterministic_real_fn(), store)
    # Record the two configs we'll A/B so every call they make is captured.
    for cfg in ("raw_serpapi", "brand_gate"):
        asyncio.run(runner.run_spec_set("starter_v1", cfg, search_fn=rec, with_taste=False))

    fz1 = frozen_search(store, on_miss="raise")  # raise => proves the fixture is complete
    fz2 = frozen_search(store, on_miss="raise")
    cmp1 = asyncio.run(
        runner.compare_engines("starter_v1", "raw_serpapi", "brand_gate", search_fn=fz1, with_taste=False)
    )
    cmp2 = asyncio.run(
        runner.compare_engines("starter_v1", "raw_serpapi", "brand_gate", search_fn=fz2, with_taste=False)
    )
    assert cmp1["mean_overall_delta"] == cmp2["mean_overall_delta"]
    assert cmp1["by_axis_delta"] == cmp2["by_axis_delta"]
    assert cmp1["per_spec_delta"] == cmp2["per_spec_delta"]
