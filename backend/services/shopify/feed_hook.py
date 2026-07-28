"""The single feed-integration seam for the local product index.

`augment_search_fn` wraps the engine's injected `search_fn` so each per-need search
returns `local_rows + serpapi_rows` (local PREPENDED — Phase 2, so in-graph local wins a
genuine tie via the engine's original-index tiebreak). Local rows then flow through the
ENTIRE untouched per-need pipeline (gender / constraint / fit guard / source quality /
grader) and the downstream blend (max_per_brand, dedup, feed judge) exactly like a SerpAPI
row — nothing in engine.py or the locked gate changes.

Gated by SHOPIFY_LOCAL_INDEX_ENABLED, read at CALL time (via the config module attribute)
so a build-loop MCP / test can monkeypatch it per run, and so with it OFF the frozen A/B
harness and shop-eval fixtures stay byte-identical.

Injecting on every search_fn call is safe: the engine's requery fallbacks REPLACE the
product list (not append), so a local row is never double-counted.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import utils.config as config

logger = logging.getLogger(__name__)


def is_enabled() -> bool:
    """Call-time read of the feature flag (monkeypatchable via utils.config)."""
    return bool(getattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", False))


def augment_search_fn(base_fn: Callable[..., list[dict]], spec: Any, *, counters: dict | None = None):
    """Wrap `base_fn` so it also returns matching local_products rows for `spec`."""
    from services.mart.harness.engine import resolve_query_gender

    from .query import query_local_products

    account_gender = (getattr(spec, "user_context", None) or {}).get("gender")
    gender = resolve_query_gender(getattr(spec, "query", "") or "", account_gender)

    def _augmented(query, brands, max_results, offset=0, *, max_price=None, **kwargs):
        rows = base_fn(query, brands, max_results, offset, max_price=max_price, **kwargs) or []
        try:
            local = query_local_products(spec, gender=gender, max_price=max_price)
        except Exception as e:  # additive path — never break search on a local error
            logger.warning("shopify_local injection failed (skipping): %s", e)
            local = []
        # Instrumentation (spec §11): record injected (0 when nothing matched) BEFORE the early
        # return, so every need that runs the wrap reports a uniform {injected, survived} shape —
        # the runner always sets survived (CD board id 18, defect 7).
        if counters is not None:
            c = counters.setdefault("shopify_local", {"injected": 0})
            c["injected"] = c.get("injected", 0) + len(local)
        if not local:
            return rows
        logger.info(
            "shopify_local: injected %d local candidate(s) for need spec_id=%s",
            len(local),
            getattr(spec, "spec_id", "?"),
        )
        # Phase 2 (CD board id 25): PREPEND local, don't append. The engine builds Product objects
        # in list order and _apply_taste_sourcing's final tiebreak is the original list index `i`
        # (engine.py:744), so a lower index wins genuine ties. Prepending gives an in-graph local
        # product a lower `i`, so it beats a SerpAPI item it ties on (in_graph, taste, retailer_rank)
        # — defensible on direct-brand-URL + affiliate attribution. The sort KEY is untouched: a
        # higher-taste SerpAPI item still wins, off-graph local (Alex Mill) still sinks on not_in_graph,
        # and per_need=1 + max_per_brand + dedup still cap it to one local per need.
        return local + list(rows)

    return _augmented
