"""Frozen search fixtures — make the harness's search layer deterministic.

The harness A/Bs engine configs by running the SAME spec set through each and
diffing scores. But the search call is LIVE SerpAPI: it times out intermittently
(an empty result tanks that spec's score) and reranks between calls, so the raw
baseline drifted ~0.013 run-to-run — about the size of the effects we measure.
Cross-run deltas were unreliable (see DESIGN_LOG, 2026-06-16).

Fix: record every distinct search call's raw results ONCE, then replay them for
every config. Same inputs in -> deterministic scores out -> a real A/B.

  store = {}
  rec = recording_search(default_search_fn(), store)   # wraps real SerpAPI
  await run_spec_set("starter_v1", "raw_serpapi",  search_fn=rec, with_taste=False)
  await run_spec_set("starter_v1", "brand_gate",   search_fn=rec, with_taste=False)
  save_fixture(store, path)                            # capture once

  fz = frozen_search(load_fixture(path))               # replay, offline
  cmp = await compare_engines("starter_v1", "raw_serpapi", "brand_gate", search_fn=fz)

NOTE: this freezes the SEARCH layer only. The taste axis is a separate LLM call
and still varies — run with_taste=False for a fully deterministic A/B, or freeze
taste separately (a later pass).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from services.mart.harness.engine import SearchFn


def _call_key(
    query: str, brands: list[str] | None, max_results: int, start: int, max_price: float | None = None
) -> str:
    """Stable string key for one search call. Same (query, brands, max_results, start,
    max_price) -> same key, so every config requesting that call gets the identical
    recorded results. brands kept in order (the selector is deterministic); max_price
    is part of the key (a budget-capped search returns different items)."""
    return json.dumps([query, list(brands) if brands else None, max_results, start, max_price], ensure_ascii=False)


def recording_search(real_search_fn: SearchFn, store: dict[str, list[dict[str, Any]]]) -> SearchFn:
    """Wrap a real search_fn so each DISTINCT call is fetched once and cached into
    `store` (keyed by call signature). Running several configs through this dedupes
    shared calls — raw and brand_gate's bypass both hit (query, None) just once."""

    def _search(
        query: str, brands: list[str] | None, max_results: int, start: int, max_price: float | None = None
    ) -> list[dict[str, Any]]:
        key = _call_key(query, brands, max_results, start, max_price)
        if key not in store:
            store[key] = list(real_search_fn(query, brands, max_results, start, max_price=max_price) or [])
        return [dict(r) for r in store[key]]  # copy so callers can't mutate the fixture

    return _search


def frozen_search(store: dict[str, list[dict[str, Any]]], *, on_miss: str = "empty") -> SearchFn:
    """Serve recorded results from `store` — offline, deterministic. A call not in
    the fixture is a MISS: with on_miss='empty' (default) it returns [] and is
    appended to `.misses` so the caller can assert completeness; on_miss='raise'
    fails loudly. A clean record-then-replay of the same configs has zero misses."""
    if on_miss not in ("empty", "raise"):
        raise ValueError(f"on_miss must be 'empty' or 'raise', got {on_miss!r}")

    def _search(
        query: str, brands: list[str] | None, max_results: int, start: int, max_price: float | None = None
    ) -> list[dict[str, Any]]:
        key = _call_key(query, brands, max_results, start, max_price)
        if key in store:
            return [dict(r) for r in store[key]]
        if on_miss == "raise":
            raise KeyError(f"frozen_search: no recorded results for {key} — fixture incomplete")
        _search.misses.append(key)  # type: ignore[attr-defined]
        return []

    _search.misses = []  # type: ignore[attr-defined]
    return _search


def recording_judge(real_judge_fn: Any, store: dict[str, str]) -> Any:
    """Wrap the async taste judge so each DISTINCT prompt is scored once and cached
    into `store` (prompt -> raw JSON content). The prompt is fully determined by the
    spec + surfaced products, so it's a complete cache key."""

    async def _judge(prompt: str) -> str:
        if prompt not in store:
            store[prompt] = await real_judge_fn(prompt)
        return store[prompt]

    return _judge


def frozen_judge(store: dict[str, str], *, on_miss: str = "empty") -> Any:
    """Serve recorded taste judgments from `store` — offline, deterministic. A miss
    (on_miss='empty') returns '{}' so the taste axis degrades to not-applicable rather
    than crashing, and the prompt is appended to `.misses`; on_miss='raise' fails loud.
    A clean record-then-replay of the same configs + frozen search has zero misses."""
    if on_miss not in ("empty", "raise"):
        raise ValueError(f"on_miss must be 'empty' or 'raise', got {on_miss!r}")

    async def _judge(prompt: str) -> str:
        if prompt in store:
            return store[prompt]
        if on_miss == "raise":
            raise KeyError("frozen_judge: no recorded judgment for this prompt — fixture incomplete")
        _judge.misses.append(prompt)  # type: ignore[attr-defined]
        return "{}"

    _judge.misses = []  # type: ignore[attr-defined]
    return _judge


def save_fixture(store: dict[str, Any], path: str | Path) -> Path:
    """Write the recorded store to JSON (one fixture per spec set)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_fixture(path: str | Path) -> dict[str, Any]:
    """Load a recorded store from JSON (search store or taste store)."""
    return json.loads(Path(path).read_text(encoding="utf-8"))
