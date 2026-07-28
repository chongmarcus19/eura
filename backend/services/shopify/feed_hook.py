"""The single feed-integration seam for the local product index.

`augment_search_fn` wraps the engine's injected `search_fn` so each per-need search returns
local + SerpAPI rows with the LEADER alternated by need index (C1 — even-index needs let local
lead and win a genuine tie via the engine's original-index tiebreak, odd-index needs let SerpAPI
lead). Local rows then flow through the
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

# C2 (CD board id 28): cap local candidates injected per need. 20 candidates that all sort high
# turned a tiebreak into a takeover; a small cap bounds local's share of the pool. Applied AFTER
# colorway dedup, so it is this many DISTINCT products.
_INJECT_CAP = 4


def is_enabled() -> bool:
    """Call-time read of the feature flag (monkeypatchable via utils.config)."""
    return bool(getattr(config, "SHOPIFY_LOCAL_INDEX_ENABLED", False))


def _leads_local(spec: Any) -> bool:
    """C1 (CD board id 32): PER-NEED ALTERNATION of which source leads the merged list.

    Ties are near-universal (74% measured), so whoever holds list index 0 wins the pick — an
    all-or-nothing lever, not a tiebreak. Prepend (local always leads) was a 100% takeover;
    append (serp always leads) was 0%. Alternate by the need's POSITION (CD's call over a
    spec_id hash, which can land 6/1 by chance): need-gen assigns spec_id = "gen_<cat>_<idx>"
    where idx is the enumerate index, so even-index needs let local lead, odd-index needs let
    serp lead — near-exact balance within every feed, deterministic. All-local / all-serp top
    buckets are unaffected (the leader only decides CONTESTED mixed buckets). A spec with no
    trailing index defaults to serp-leads (conservative — never a local sweep)."""
    tail = str(getattr(spec, "spec_id", "")).rsplit("_", 1)[-1]
    return tail.isdigit() and int(tail) % 2 == 0


def augment_search_fn(base_fn: Callable[..., list[dict]], spec: Any, *, counters: dict | None = None):
    """Wrap `base_fn` so it also returns matching local_products rows for `spec`."""
    from services.mart.harness.brand_gate import resolve_budget_ceiling
    from services.mart.harness.engine import resolve_query_gender

    from .query import query_local_products

    account_gender = (getattr(spec, "user_context", None) or {}).get("gender")
    gender = resolve_query_gender(getattr(spec, "query", "") or "", account_gender)
    # F1 (CD board id 28/29): the mart feed config has budget_cap=False, so the engine passes
    # max_price=None and local would NEVER be budget-filtered. Resolve the per-need ceiling ourselves
    # and enforce it on local regardless of the config flag. ASYMMETRY (CD called out): the brand gate
    # filters SerpAPI at BRAND level (an over-ceiling product still returns if the brand entry-price
    # clears the ceiling), while this filters local at PRODUCT level — so local ends up STRICTER than
    # SerpAPI. Safe direction, intentional; costs local a few legitimate slots.
    ceiling = resolve_budget_ceiling(spec)
    lead_local = _leads_local(spec)  # C1: even need-index -> local leads (holds i=0), else serp leads

    def _augmented(query, brands, max_results, offset=0, *, max_price=None, **kwargs):
        rows = base_fn(query, brands, max_results, offset, max_price=max_price, **kwargs) or []
        budget = min([b for b in (ceiling, max_price) if b is not None], default=None)
        try:
            local = query_local_products(spec, gender=gender, max_price=budget, limit=_INJECT_CAP)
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
        # C1 (CD board id 32): the merged-list ORDER decides the pick because ties are near-universal
        # and _apply_taste_sourcing's final tiebreak is list index `i` (engine.py:744). Alternate by
        # need index (`lead_local`): on even-index needs local leads (holds i=0 -> wins a genuine tie),
        # on odd-index needs serp leads. This replaced Phase 2's unconditional prepend (a 100% local
        # takeover). The sort KEY is untouched — a higher-taste SerpAPI item still wins, off-graph local
        # still sinks, per_need=1 + max_per_brand + dedup cap it to one local per need; only the
        # last-resort index tiebreak flips, and only on CONTESTED (mixed top-bucket) needs.
        return (local + list(rows)) if lead_local else (list(rows) + local)

    return _augmented
