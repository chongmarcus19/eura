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

from services.mart.harness import grader, runner
from services.mart.harness.engine import Product
from services.mart.harness.frozen import (
    _call_key,
    frozen_judge,
    frozen_search,
    load_fixture,
    recording_judge,
    recording_search,
    save_fixture,
)
from services.mart.harness.specs import ProductSpec


def _deterministic_real_fn(calls: list | None = None):
    """A fake 'SerpAPI' whose output depends only on its inputs (so it's stable),
    but which RECORDS each call so we can prove the recorder dedupes."""

    def _fn(query, brands, max_results, start, max_price=None):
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


# --- frozen TASTE judge (the 40% LLM axis) --------------------------------------


def test_recording_judge_dedupes_by_prompt():
    calls: list = []

    async def real(prompt):
        calls.append(prompt)
        return '{"score": 0.5}'

    store: dict = {}
    rj = recording_judge(real, store)
    asyncio.run(rj("PROMPT A"))
    asyncio.run(rj("PROMPT A"))  # same prompt -> served from store
    asyncio.run(rj("PROMPT B"))
    assert len(calls) == 2 and len(store) == 2


def test_frozen_judge_miss_empty_and_raise():
    fz = frozen_judge({})
    assert asyncio.run(fz("never recorded")) == "{}"  # degrades, doesn't crash
    assert fz.misses == ["never recorded"]
    fzr = frozen_judge({}, on_miss="raise")
    with pytest.raises(KeyError):
        asyncio.run(fzr("x"))


def test_grade_taste_uses_injected_judge_deterministically():
    """A frozen judge replays recorded content keyed by the (deterministic) prompt,
    so the taste axis is reproducible with no LLM call."""
    spec = ProductSpec(spec_id="t", query="a knit", intent="vouched", user_context={"taste_identity": "old-money"})
    products = [
        Product.from_raw(
            {"product_id": "a", "title": "Lambswool Sweater", "brand": "A.P.C.", "price": "$200", "source": "apc.com"}
        )
    ]
    prompt = grader.build_taste_prompt(products, spec)
    store = {prompt: '{"score": 0.73, "reasoning": "fits old-money", "per_item": []}'}
    fz = frozen_judge(store, on_miss="raise")
    res = asyncio.run(grader.grade_taste(products, spec, judge_fn=fz))
    assert res.applicable and abs(res.score - 0.73) < 1e-9
    assert res.detail["frozen"] is True


def test_every_engine_config_has_fixture_coverage():
    """Any arm named in ENGINE_CONFIGS must be recordable, or it cannot be A/B'd offline.

    THE DEFECT THIS PINS, found 2026-08-27: `brand_gate_filtered_sourced` — the MART FEED's
    own ship config, the one `mart_factory.MART_CONFIG` points at — was absent from
    `record_fixture._CONFIGS`. So the config production actually runs had never been
    evaluable on a frozen replay at all, and nobody noticed because a missed fixture returns
    [] rather than raising: the arm scores 0 on every missed call and reads as a coverage
    failure instead of a missing recording.

    Deliberately a coverage assertion and not an equality one — an arm may legitimately be
    exploratory and un-recorded. What must never happen again is the SHIP config being the
    one that is missing, so ship configs are named explicitly.
    """
    from services.mart.harness.engine import ENGINE_CONFIGS
    from services.mart.harness.record_fixture import _CONFIGS
    from services.mart.mart_factory import MART_CONFIG

    assert MART_CONFIG in ENGINE_CONFIGS, f"{MART_CONFIG!r} is not a registered engine config"
    assert MART_CONFIG in _CONFIGS, (
        f"the mart feed ships {MART_CONFIG!r} but record_fixture._CONFIGS does not record it, "
        f"so that arm cannot be frozen and every offline comparison against it is invalid. "
        f"_CONFIGS = {list(_CONFIGS)}"
    )
    unknown = [c for c in _CONFIGS if c not in ENGINE_CONFIGS]
    assert not unknown, f"record_fixture._CONFIGS names configs that do not exist: {unknown}"
