"""
Pre-warm Tavily's server-side cache for popular fashion entities.

Cold Tavily searches take 3-10s and exceed the 4s production enrichment deadline,
so first-asks for popular entities tend to fall back to base model. Tavily's
server-side cache is fast (<0.1s for warm queries); firing searches for likely
entities ahead of time means real user queries hit warm cache.

Standalone utility — NOT wired into the app. Run manually before TestFlight
sessions or on a daily cron.

Usage:
    python -m services.fashion.prewarm_cache
    python -m services.fashion.prewarm_cache --dry-run     # list entities, no searches
    python -m services.fashion.prewarm_cache --limit 5     # warm only the first 5 per type
"""

from __future__ import annotations

import argparse
import logging
import time

import utils.config as cfg  # triggers load_dotenv so TAVILY_API_KEY is available
from services.fashion.tavily_search import TavilyFashionSearch

logger = logging.getLogger("prewarm_cache")

# Curated list of entities likely to be asked about. Expand over time based on
# ACTUAL user queries (mine the web_enrichment decision logs).
PREWARM_ENTITIES = {
    "celebrity": [
        # Well-known style icons not in the curated knowledge layer.
        "Pedro Pascal",
        "Timothée Chalamet",
        "Bad Bunny",
        "Steve Lacy",
        "Dev Hynes",
        "Jenna Ortega",
        "LeBron James",
        "Ryan Gosling",
        "Pharrell Williams",
        "Travis Scott",
        "Playboi Carti",
        "Kendrick Lamar",
        "Frank Ocean",
        "Zendaya",
        "Harry Styles",
        "Rihanna",
        "Hailey Bieber",
        "Bella Hadid",
        "Jeremy Allen White",
        "Paul Mescal",
        "Michael B. Jordan",
        "Glen Powell",
        "Colman Domingo",
        # Expand based on actual user queries.
    ],
    "brand": [
        # Brands NOT in brand_graph.jsonl that users might ask about.
        "Jacquemus",
        "Chrome Hearts",
        "Auralee",
        "Aimé Leon Dore",
        "The Row",
        "Lemaire",
        "Our Legacy",
        "Stüssy",
        "Rick Owens",
        "Balenciaga",
        "Bottega Veneta",
        "Acne Studios",
        "Marni",
        "Issey Miyake",
        "Bode",
        "Stone Island",
        "Wales Bonner",
        # Expand based on actual user queries.
    ],
    "trend": [
        # Trends/aesthetics NOT covered by curated entries.
        "mob wife aesthetic",
        "coastal cowboy",
        "blokecore",
        "clean girl aesthetic",
        "dark academia",
        "old money aesthetic",
        "quiet luxury",
        # Expand based on actual user queries.
    ],
}


def prewarm(dry_run: bool = False, limit: int | None = None) -> None:
    """Fire Tavily searches for all entities to warm the server-side cache."""
    if dry_run:
        total = sum(len(v[:limit] if limit else v) for v in PREWARM_ENTITIES.values())
        print(f"Would pre-warm {total} entities:")
        for qtype, entities in PREWARM_ENTITIES.items():
            for e in entities[:limit] if limit else entities:
                print(f"  [{qtype}] {e}")
        return

    search = TavilyFashionSearch(api_key=cfg.TAVILY_API_KEY)
    results = {"success": 0, "failed": 0, "total_latency": 0.0}
    method_for = {
        "celebrity": search.search_celebrity_style,
        "brand": search.search_brand,
        "trend": search.search_trend,
    }

    for qtype, entities in PREWARM_ENTITIES.items():
        method = method_for[qtype]
        for entity in entities[:limit] if limit else entities:
            try:
                r = method(entity)
                latency = r.get("latency_seconds", 0)
                n = len(r.get("results", []))
                if r.get("success"):
                    results["total_latency"] += latency
                    results["success"] += 1
                    logger.info(f"[{qtype}] {entity}: {n} results in {latency:.1f}s")
                else:
                    results["failed"] += 1
                    logger.error(f"[{qtype}] {entity}: FAILED — {r.get('error')}")
            except Exception as e:
                results["failed"] += 1
                logger.error(f"[{qtype}] {entity}: FAILED — {e}")

            # Don't hammer Tavily — 1s between calls.
            time.sleep(1.0)

    total = results["success"] + results["failed"]
    avg = results["total_latency"] / max(results["success"], 1)
    logger.info(
        f"Pre-warm complete: {results['success']}/{total} succeeded, avg latency {avg:.1f}s, {results['failed']} failed"
    )
    # Estimate credits: advanced = 2 per search.
    logger.info(f"Tavily credits used: ~{results['success'] * 2}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="list entities without searching")
    parser.add_argument("--limit", type=int, default=None, help="warm only the first N per type")
    args = parser.parse_args()
    if not cfg.TAVILY_API_KEY and not args.dry_run:
        print("TAVILY_API_KEY not set — nothing to do. (Use --dry-run to list entities.)")
        return
    prewarm(dry_run=args.dry_run, limit=args.limit)


if __name__ == "__main__":
    main()
