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


# Local rows are minted with this `product_id` prefix (normalize.row_to_feed_dict). It is the
# only provenance marker a candidate carries once merged into the engine's pool.
_LOCAL_ID_PREFIX = "shopify_"


def is_local_product(p: Any) -> bool:
    """True when `p` (a Product object or a raw dict) came from the local index.

    R3 Pass D (P-D5). ONE definition, deliberately: this test was written by hand in
    `runner.py` and P-D5 needed a second site in `engine.py`, which is exactly the
    producer/consumer pair that drifts — one side changes the prefix, the other keeps matching
    the old one, and the mismatch reads as "no local rows" rather than as an error. Same class as
    the brand-set bug 02ae1b77 fixed.
    """
    pid = p.get("product_id") if isinstance(p, dict) else getattr(p, "product_id", "")
    return str(pid or "").startswith(_LOCAL_ID_PREFIX)


# Merge policy — which source LEADS the merged list, chosen EXPLICITLY per surface (CD board id
# 37), never inferred from spec_id shape. Because ties are near-universal (74% measured) and the
# engine's final tiebreak is list index, the leader wins the pick, so this is a policy, not a knob.
#   ALTERNATE  — standalone feed: lead by need position (even-index -> local, odd -> serp), so no
#                source sweeps and contested needs split ~half. This is the C1 behavior.
#   SERP_LEADS — SerpAPI always leads (local appended). Looks run this today; it is the A/B control.
#   LOCAL_LEADS— local always leads (prepend). The looks A/B alternative (set coherence, CD id 37).
ALTERNATE, SERP_LEADS, LOCAL_LEADS = "alternate", "serp_leads", "local_leads"


def _alternate_leads_local(spec: Any) -> bool:
    """The ALTERNATE policy's per-need decision: need-gen assigns spec_id = "gen_<cat>_<idx>", so an
    even trailing index lets local lead, odd lets serp lead (CD's call over a hash, which can skew
    6/1 by chance). A spec with no trailing index -> serp leads (conservative, never a local sweep).
    Only meaningful for standalone Needs; look-role spec_ids carry no index (which is exactly why the
    surface policy is now explicit rather than read off the spec_id)."""
    tail = str(getattr(spec, "spec_id", "")).rsplit("_", 1)[-1]
    return tail.isdigit() and int(tail) % 2 == 0


def _local_leads(spec: Any, policy: str) -> bool:
    """Resolve the merge leader for `spec` under the surface's explicit `policy`."""
    if policy == LOCAL_LEADS:
        return True
    if policy == SERP_LEADS:
        return False
    return _alternate_leads_local(spec)  # ALTERNATE (default)


def augment_search_fn(
    base_fn: Callable[..., list[dict]], spec: Any, *, counters: dict | None = None, policy: str = ALTERNATE
):
    """Wrap `base_fn` so it also returns matching local_products rows for `spec`. `policy` is the
    surface's explicit merge policy (ALTERNATE for the standalone feed, SERP_LEADS/LOCAL_LEADS for
    looks — passed by the caller, not inferred)."""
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
    lead_local = _local_leads(spec, policy)  # explicit per-surface policy (CD board id 37)

    def _augmented(query, brands, max_results, offset=0, *, max_price=None, **kwargs):
        rows = base_fn(query, brands, max_results, offset, max_price=max_price, **kwargs) or []
        budget = min([b for b in (ceiling, max_price) if b is not None], default=None)
        # R3 Pass D (P-D2): the counters sub-dict IS the trace. `query_local_products` accumulates
        # matched / lane_gated / tier straight onto it, so the WHY travels with the WHAT instead of
        # living in a second structure that could drift out of step with `injected`.
        c = counters.setdefault("shopify_local", {"injected": 0}) if counters is not None else None
        try:
            local = query_local_products(spec, gender=gender, max_price=budget, limit=_INJECT_CAP, trace=c)
        except Exception as e:  # additive path — never break search on a local error
            logger.warning("shopify_local injection failed (skipping): %s", e)
            # R3 Pass D (P-D2). The swallow STAYS — local is additive and must never break search
            # — but it no longer swallows silently. This handler catches programming errors as
            # readily as transient ones (it caught a signature mismatch during this very change,
            # and turned it into a clean-looking `injected: 0`), which is the same
            # indistinguishable-zero that let P-D1 run for a round. A failed injection and an
            # empty index now say different things on the report.
            if c is not None:
                c["error"] = type(e).__name__
            local = []
        # Instrumentation (spec §11): record injected (0 when nothing matched) BEFORE the early
        # return, so every need that runs the wrap reports a uniform {injected, survived} shape —
        # the runner always sets survived (CD board id 18, defect 7).
        if c is not None:
            c["injected"] = c.get("injected", 0) + len(local)
        if not local:
            return rows
        logger.info(
            "shopify_local: injected %d local candidate(s) for need spec_id=%s",
            len(local),
            getattr(spec, "spec_id", "?"),
        )
        # The merged-list ORDER decides the pick (ties near-universal; the engine's final tiebreak is
        # list index `i`, engine.py:744). `lead_local` is the surface's explicit policy (above). The
        # sort KEY is untouched — a higher-taste SerpAPI item still wins, off-graph local still sinks,
        # per_need=1 + max_per_brand + dedup cap it to one local per need; only the index tiebreak flips.
        return (local + list(rows)) if lead_local else (list(rows) + local)

    # Inherit the `need_category` capability from the wrapped fn. `_augmented` already
    # forwards **kwargs to base_fn, so the kwarg reaches the engine either way — but
    # `engine._call_search` only SENDS it to a fn that advertises it, and without this the
    # wrapper would silently swallow the capability whenever the local index is enabled.
    # That would leave the Catalog engine with no taxonomy filter on exactly the feeds that
    # mix local product in, which is the configuration prod actually runs.
    if getattr(base_fn, "accepts_need_category", False):
        _augmented.accepts_need_category = True  # type: ignore[attr-defined]
    return _augmented
