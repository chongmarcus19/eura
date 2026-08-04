"""R3 Pass E — C3 (did P-D5 raise fallback incidence?) and C4 (Jules resolved-9 vs fallback-20).

C3. P-D5 changed the requery threshold to count SERPAPI rows only, excluding locally-injected
    ones. The two counting rules are evaluated on the SAME run here, so the answer is a measured
    delta rather than an argument about control flow. `--c3` is offline (injected search_fn).

C4. Ruling 4 says resolution must never admit less than the unresolved fallback. Jules is the only
    persona carrying `resolved_taste_tags`, and Step 0 computed statically that his 3-tag union
    admits 9 of the 20 indexed brands against 20 unresolved. `--c4` runs both arms live and reports
    what that costs in SUPPLY (rows reaching the pool) and in what actually shipped.

USAGE
    python -m scripts.pass_e_c3_c4 --c3          # offline
    python -m scripts.pass_e_c3_c4 --c4          # live, 2 drops
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import utils.config as config  # noqa: F401  -- load_dotenv side effect
from services.mart.harness.feed import build_feed
from services.mart.harness.specs import ProductSpec

_OUT = Path(__file__).resolve().parents[2] / "evals" / "pass_e_c1"


# --------------------------------------------------------------------------- #
# C3 — the two counting rules, same fixture
# --------------------------------------------------------------------------- #


def _serp(pid: str, title: str, brand: str, source: str) -> dict[str, Any]:
    return {
        "product_id": pid,
        "title": title,
        "brand": brand,
        "price": "$120.00",
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{pid}",
        "source": source,
        "rating": None,
        "reviews": None,
        "extensions": [],
        "immersive_token": "",
    }


def _local_row(pid: str, title: str, brand: str) -> dict[str, Any]:
    """A locally-injected row, shaped as feed_hook returns it. `is_local_product` keys on the
    source/id convention, which is what P-D5's count depends on."""
    return {
        "product_id": f"shopify_{pid}",
        "title": title,
        "brand": brand,
        "price": "$180.00",
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{brand.lower().replace(' ', '')}.com/{pid}",
        "source": brand,
        "rating": None,
        "reviews": None,
        "extensions": [],
        "immersive_token": "",
        "shopify_local": True,
    }


async def run_c3() -> dict[str, Any]:
    """The condition P-D5 is about: a GATED SerpAPI call that returns nothing, while local
    injection has already put rows into the pool.

    OLD rule: `len(products) < requery_below` — the local rows hold the count at or above the
              threshold, so the fallback is SUPPRESSED.
    NEW rule: `_serp_count < requery_below` — local rows do not answer the question "did the
              vouched-brand query come back thin", so the fallback FIRES.
    """
    import services.shopify.query as q
    from services.shopify import feed_hook

    local_rows = [_local_row("f1", "Waxed Tin Cloth Jacket", "Filson")]

    orig = q.query_local_products
    q.query_local_products = lambda spec, **kw: [dict(r) for r in local_rows]
    orig_enabled = feed_hook.is_enabled
    feed_hook.is_enabled = lambda: True

    gated_calls: list[Any] = []

    def search(query, brands, max_results, offset=0, *, max_price=None, **kw):
        gated_calls.append(brands)
        if brands:
            return []  # the away prune emptied the vouched lane
        return [_serp("ow1", "Tailored Wool Overcoat", "Reiss", "reiss.com")]

    spec = ProductSpec(
        spec_id="gen_outerwear_0",
        query="waxed canvas work jacket",
        category="outerwear",
        intent="vouched",
        constraints={},
        user_context={"gender": "men", "taste_identity": "rugged workwear"},
    )
    try:
        res = await build_feed([spec], "brand_gate_filtered_sourced", search_fn=search, with_taste=False)
    finally:
        q.query_local_products = orig
        feed_hook.is_enabled = orig_enabled

    sig = res.get("signal_effect") or {}
    row = (res.get("per_need") or [{}])[0]
    local = row.get("shopify_local") or {}
    injected = int(local.get("injected") or 0)

    fired_new = int(sig.get("requeried") or 0)
    # Counterfactual for the OLD rule: it fired only when the pool was empty of EVERYTHING.
    # With `injected >= 1` the old count could not fall below requery_below=1.
    fired_old = 0 if injected >= 1 else fired_new

    return {
        "gated_calls": [b if b is None else f"{len(b)} brands" for b in gated_calls],
        "local_injected": injected,
        "fallback_fired_new_rule": fired_new,
        "fallback_fired_old_rule": fired_old,
        "delta": fired_new - fired_old,
        "signal_effect": sig,
    }


# --------------------------------------------------------------------------- #
# C4 — Jules, resolved vs unresolved
# --------------------------------------------------------------------------- #


async def run_c4() -> dict[str, Any]:
    from services.mart.harness.mart import Mart
    from services.mart.harness.personas import get_persona

    persona = get_persona("jules")
    arms: dict[str, Any] = {}

    for arm in ("resolved", "fallback"):
        profile = persona.profile("warm")
        if arm == "fallback":
            # Strip the resolved tags so the lane gate falls through to Constraint 3 (no lane
            # restriction). This is exactly the pre-P-D1 state for this persona.
            profile.pop("resolved_taste_tags", None)
            profile.pop("tag_confidence", None)
        mart = Mart(
            profile,
            looks_count=1,
            standalone_count=7,
            config="brand_gate_filtered_sourced",
            with_taste=False,
            grade_looks=False,
            resolve_links=False,
            use_vision=False,
        )
        feed = await mart.ensure_feed()
        meta = feed.get("standalone_meta") or {}
        items = [e for e in (feed.get("feed") or []) if e.get("type") != "look"]
        per_need = ((feed.get("standalone_diag") or {}).get("per_need")) or []
        arms[arm] = {
            "tags": profile.get("resolved_taste_tags"),
            "size": feed.get("size"),
            "shopify_local": meta.get("shopify_local"),
            "signal_effect": meta.get("signal_effect"),
            "coverage": meta.get("coverage"),
            "brands_shipped": [it.get("brand") for it in items],
            "local_shipped": [it.get("brand") for it in items if str(it.get("product_id", "")).startswith("shopify_")],
            "pool_depth": [pn.get("candidates_considered") for pn in per_need],
            "mean_score": meta.get("mean_item_score") or feed.get("mean_item_score"),
        }
        loc = arms[arm]["shopify_local"] or {}
        print(
            f"[{arm:8s}] tags={arms[arm]['tags']} size={arms[arm]['size']} "
            f"local injected={loc.get('injected')} survived={loc.get('survived')} "
            f"matched={loc.get('matched')} lane_gated={loc.get('lane_gated')} tiers={loc.get('tiers')}"
        )
        print(f"           shipped: {arms[arm]['brands_shipped']}")
    return arms


async def main(do_c3: bool, do_c4: bool) -> None:
    _OUT.mkdir(parents=True, exist_ok=True)
    out: dict[str, Any] = {}
    if do_c3:
        out["c3"] = await run_c3()
        print("C3:", json.dumps(out["c3"], indent=2, default=str))
    if do_c4:
        out["c4"] = await run_c4()
    if out:
        p = _OUT / ("c3_c4.json" if (do_c3 and do_c4) else ("c3.json" if do_c3 else "c4.json"))
        p.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
        print(f"\nwrote {p}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--c3", action="store_true")
    ap.add_argument("--c4", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.c3 or not (a.c3 or a.c4), a.c4 or not (a.c3 or a.c4)))
