"""Validation run for the hybrid Catalog engine (CD board id 16). Runs existing code only.

Two parts:
  PART 1  static feeds for two personas with different taste directions
  PART 2  the signal loop — build, nudge, regen, confirm accumulation

TWO THINGS THIS HARNESS HAS TO ARRANGE, both because of decisions taken earlier:

1. GIDs COME FROM THE PROBE FIXTURE, not the brand graph. The graph migration is a separate
   data-only PR (the curated-data hook refuses it on a feature branch) and it is gated on
   human vouching. Without an overlay every need takes Branch A and nothing reaches Catalog,
   so the branch would be testable but not validatable. `probes/shopify_catalog/brand_shop_gids.json`
   is not under the guard, so the overlay reads it and leaves the real graph untouched.

2. ONE RETRIEVER INSTANCE, so `stats_summary` is readable. The factory builds a retriever per
   call; the counters live on the instance. This pins a singleton for the run.

SerpAPI is currently returning 429 (quota exhausted — the condition that started this whole
investigation), so every fallback is expected-empty. That is reported as EXPECTED, not as a
failure, per the spec.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

os.environ.setdefault("EURA_RETRIEVAL_ENGINE", "hybrid")

OUT = Path(__file__).parent.parent / "probes" / "shopify_catalog"
EXCLUDED = {"arcteryx", "levis"}  # brand-operated resale, excluded pending a founder ruling


class _GraphOverlay:
    """The real brand graph plus shopify_gid / seller_class from the probe fixture.

    Read-only and additive: every other field passes through untouched, so brand steering,
    taste directions and price tiers behave exactly as they do in production.
    """

    def __init__(self, real: Any, gids: dict[str, list[dict[str, str]]]):
        self._real = real
        self.brands: dict[str, dict[str, Any]] = {}
        base = dict(getattr(real, "brands", {}) or {})
        for slug, row in base.items():
            self.brands[slug] = dict(row)
        for slug, entries in gids.items():
            row = self.brands.setdefault(slug, {})
            row["shopify_gid"] = entries[0]["gid"]
            row["seller_class"] = "excluded" if slug in EXCLUDED else "first_party"
            row["retrievable_via"] = ["catalog", "serpapi"]

    def __getattr__(self, item):  # delegate everything else to the real graph
        return getattr(self._real, item)


def install_overlay_and_singleton():
    """Patch the router's graph source and pin one retriever. Returns the retriever."""
    from services.fashion.brand_graph import get_brand_graph
    from services.mart.retrieval import factory
    from services.mart.retrieval import router as router_mod
    from services.mart.retrieval.catalog_retriever import CatalogRetriever

    gids = json.loads((OUT / "brand_shop_gids.json").read_text())
    overlay = _GraphOverlay(get_brand_graph(), gids)
    router_mod._safe_graph = lambda: overlay  # type: ignore[assignment]

    singleton = CatalogRetriever(fallback_enabled=True, graph=overlay)
    factory.get_retriever = lambda **_kw: singleton  # type: ignore[assignment]
    return singleton, overlay


def _feed_items(persona_id: str, tier: str = "cold", set_id: str = "eura_mart_looks") -> list[dict[str, Any]]:
    """The real feed entries off the live Mart object.

    The mart_surface RESPONSE carries only `feed_digest` — a list of display strings. The
    engine/provenance fields this validation turns on live on the Mart's own feed entries,
    so read those rather than the digest.
    """
    from mart_mcp.server import _MART_SESSIONS, _session_key

    mart = _MART_SESSIONS.get(_session_key(persona_id, None, tier, set_id))
    feed = (getattr(mart, "feed", None) or {}).get("feed") or []
    out = []
    for entry in feed:
        product = entry.get("product") or entry
        out.append({**product, "type": entry.get("type"), "origin": entry.get("origin") or product.get("origin")})
    return out


def _row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": item.get("title"),
        "brand": item.get("brand"),
        "price": item.get("price"),
        "engine": item.get("engine"),
        "seller_domain": item.get("seller_domain"),
        "need_category": item.get("need_category"),
        "origin": item.get("origin"),
        "image_url": item.get("image_url"),
        "url": item.get("retailer_url") or item.get("url") or item.get("product_url"),
    }


async def run_feed(persona_id: str, retriever, *, label: str) -> dict[str, Any]:
    from mart_mcp.server import mart_surface

    retriever.stats.clear()
    result = await mart_surface(
        persona_id=persona_id,
        tier="cold",
        looks_count=0,  # standalone only: looks are authored, not retrieved, so they dilute this
        standalone_count=7,
        with_taste=True,
        grade_looks=False,
        resolve_links=False,  # SerpAPI immersive calls; quota is dead and it is not under test
        reset=True,
    )
    items = _feed_items(persona_id)
    stats = retriever.stats_summary()
    catalog = [_row(i) for i in items if (i.get("engine") or "") == "catalog"]
    other = [_row(i) for i in items if (i.get("engine") or "") != "catalog"]
    return {
        "label": label,
        "persona": persona_id,
        "items_total": len(items),
        "catalog_items": catalog,
        "non_catalog_items": other,
        "stats": stats,
        "judge": result.get("feed_judge") or result.get("judge") or {},
        "raw_keys": sorted(result.keys()),
    }


async def signal_loop(persona_id: str, retriever) -> list[dict[str, Any]]:
    """Build -> typed nudge -> regen -> second nudge. Typed feedback regens on the spot."""
    from mart_mcp.server import mart_surface

    steps = []
    retriever.stats.clear()
    base = await mart_surface(
        persona_id=persona_id,
        tier="cold",
        looks_count=0,
        standalone_count=7,
        with_taste=True,
        grade_looks=False,
        resolve_links=False,
        reset=True,
    )
    steps.append(
        {
            "step": "baseline",
            "feedback": None,
            "result": base,
            "items": _feed_items(persona_id),
            "stats": retriever.stats_summary(),
        }
    )

    for nudge in ("less rugged, more refined", "more refined tailoring"):
        retriever.stats.clear()
        res = await mart_surface(
            persona_id=persona_id,
            tier="cold",
            looks_count=0,
            standalone_count=7,
            with_taste=True,
            grade_looks=False,
            resolve_links=False,
            feedback=nudge,
        )
        steps.append(
            {
                "step": f"feedback:{nudge}",
                "feedback": nudge,
                "result": res,
                "items": _feed_items(persona_id),
                "stats": retriever.stats_summary(),
            }
        )
    return steps


def summarize_steps(steps):
    out = []
    for s in steps:
        items = s.get("items") or []
        out.append(
            {
                "step": s["step"],
                "items": [_row(i) for i in items],
                "catalog_count": sum(1 for i in items if (i.get("engine") or "") == "catalog"),
                "delta": s["result"].get("delta") or {},
                "stats": s["stats"],
            }
        )
    return out


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", choices=["1", "2", "both"], default="both")
    ap.add_argument("--personas", default="marcus,theo")
    args = ap.parse_args()

    retriever, overlay = install_overlay_and_singleton()
    routable = [b for b, r in overlay.brands.items() if r.get("shopify_gid") and r.get("seller_class") != "excluded"]
    print(f"engine=hybrid | graph overlay: {len(routable)} Catalog-routable brands ({len(EXCLUDED)} excluded)\n")

    report: dict[str, Any] = {"routable_brands": sorted(routable)}

    if args.part in ("1", "both"):
        report["part1"] = []
        for persona in args.personas.split(","):
            print(f"--- PART 1: {persona} ---")
            feed = await run_feed(persona.strip(), retriever, label=f"{persona} cold")
            report["part1"].append(feed)
            print(
                f"  items={feed['items_total']} catalog={len(feed['catalog_items'])} "
                f"other={len(feed['non_catalog_items'])}"
            )
            for c in feed["catalog_items"]:
                print(
                    f"    [catalog] {str(c['title'])[:48]:<48} {c['price']!s:>9}  {c['brand']} / {c['need_category']}"
                )
            print(f"  stats: {json.dumps({k: v for k, v in feed['stats'].items() if v})}\n")

    if args.part in ("2", "both"):
        print("--- PART 2: signal loop (marcus) ---")
        steps = await signal_loop("marcus", retriever)
        report["part2"] = summarize_steps(steps)
        for s in report["part2"]:
            print(f"  {s['step']:<40} items={len(s['items'])} catalog={s['catalog_count']}")

    (OUT / "validation_run.json").write_text(json.dumps(report, indent=1, default=str))
    print(f"\nwrote {OUT / 'validation_run.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
