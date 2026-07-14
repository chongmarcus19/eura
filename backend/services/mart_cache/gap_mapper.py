"""
Catalog gap mapper — analyzes product_library distribution and generates
targeted SerpAPI queries to fill holes.

The inspo pipeline needs ~10-15 items per (aesthetic, category) cell to
produce varied outfits. Gaps manifest as:
  - Empty cells (no preppy shoes in catalog)
  - Under-represented aesthetics (2 preppy items vs 30 classic)
  - Missing gender coverage (mostly mens, few womens)

This module:
  1. Queries the current catalog distribution
  2. Compares against a target distribution
  3. Uses LLM to generate diverse search queries for gap cells
  4. Returns queries ready to feed into cache_mart_results()

Runs periodically as a maintenance job, not per-user-request. Cost is
amortized across all users since the catalog is shared.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.product_library.constants import ALLOWED_AESTHETICS
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)


# Target counts per (aesthetic, category) cell. Conservative defaults —
# enough for variety but won't blow SerpAPI budget. Tune based on catalog
# size and user distribution.
DEFAULT_TARGET_PER_CELL = 10

# Core categories the inspo pipeline requires for most outfits.
# Accessories and bags are optional — lower priority to fill.
CORE_CATEGORIES = ["top", "pants", "shoes", "outerwear"]
OPTIONAL_CATEGORIES = ["accessories", "bag", "hat"]

# Genders to cover — right now the catalog is heavily mens. Womens coverage
# needs seeding too. Neutral = unisex/universal basics.
GENDERS = ["mens", "womens"]


@dataclass
class CatalogGap:
    """A specific hole in the catalog that needs filling."""

    aesthetic: str
    category: str
    gender: str
    current_count: int
    target_count: int

    @property
    def deficit(self) -> int:
        return max(0, self.target_count - self.current_count)

    @property
    def priority(self) -> int:
        """Higher = more urgent. Empty cells are top priority."""
        if self.current_count == 0:
            return 100 + self.deficit
        return self.deficit


def analyze_catalog_distribution(db: ClosetDatabase) -> dict[tuple[str, str], int]:
    """
    Count active items by (aesthetic, category). Items without an aesthetic
    tag are excluded (they should be re-tagged, not counted as gaps).

    Returns:
        Dict keyed by (aesthetic, category) → count
    """
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT
                attributes->>'aesthetic' AS aesthetic,
                category,
                COUNT(*) AS cnt
            FROM product_library
            WHERE active = TRUE
              AND attributes->>'aesthetic' IS NOT NULL
              AND display_image_data IS NOT NULL
            GROUP BY attributes->>'aesthetic', category
            """
        )
        rows = cur.fetchall()

    return {(r["aesthetic"], r["category"]): r["cnt"] for r in rows}


def identify_gaps(
    distribution: dict[tuple[str, str], int],
    target_per_cell: int = DEFAULT_TARGET_PER_CELL,
    categories: list[str] | None = None,
    genders: list[str] | None = None,
) -> list[CatalogGap]:
    """
    Compare current distribution to target and return gap list sorted by priority.

    Args:
        distribution: Output of analyze_catalog_distribution()
        target_per_cell: How many items we want per (aesthetic, category) cell
        categories: Which categories to check (default: CORE_CATEGORIES)
        genders: Gender coverage to track (default: ["mens"] — womens adds 2x queries)

    Returns:
        List of CatalogGap, sorted by priority DESC (empty cells first)
    """
    cats = categories or CORE_CATEGORIES
    # Gender is tracked per-gap but gaps are currently (aesthetic, category)
    # since product_library doesn't track gender explicitly. We'll generate
    # queries with gender prefixes ("mens X", "womens X") in the query gen step.
    gens = genders or ["mens"]

    gaps: list[CatalogGap] = []
    for aesthetic in ALLOWED_AESTHETICS:
        for category in cats:
            current = distribution.get((aesthetic, category), 0)
            if current >= target_per_cell:
                continue
            for gender in gens:
                # Current count can't be split by gender without a gender column,
                # so we divide evenly. Imperfect but good enough for planning.
                per_gender = current // len(gens) if len(gens) > 0 else current
                gap = CatalogGap(
                    aesthetic=aesthetic,
                    category=category,
                    gender=gender,
                    current_count=per_gender,
                    target_count=target_per_cell // len(gens) if len(gens) > 0 else target_per_cell,
                )
                if gap.deficit > 0:
                    gaps.append(gap)

    gaps.sort(key=lambda g: g.priority, reverse=True)
    return gaps


# Query generation prompt — produces diverse, specific search queries
# for a given (aesthetic, category, gender) cell. Avoids brand bias and
# asks for variety so we don't end up with 10 identical Nike products.
_QUERY_GEN_SYSTEM_PROMPT = """You generate SerpAPI shopping search queries for a fashion catalog.
Each query produces real product results that will be tagged, embedded, and added to a styling app's product library.

Rules:
- Return exactly N queries, as a JSON array of strings
- Each query should be 4-8 words, specific enough to return on-category results but varied across queries
- Mix silhouettes, colors, fits, brands (don't repeat the same brand across queries)
- Queries should match the aesthetic precisely — a "streetwear top" query means graphic tees, hoodies, crewnecks; not polos or dress shirts
- Use natural shopping language ("mens oversized black graphic hoodie") not fashion theory ("avant-garde streetwear top")
- Always start each query with the gender ("mens" or "womens") so results match
"""


def _build_query_prompt(aesthetic: str, category: str, gender: str, count: int) -> str:
    """User prompt for query generation — includes examples per aesthetic."""
    examples = _AESTHETIC_QUERY_EXAMPLES.get(aesthetic, {}).get(category, [])
    examples_str = ""
    if examples:
        examples_str = f"\nExample queries for {aesthetic} {category}:\n" + "\n".join(f"- {e}" for e in examples[:3])

    return f"""Generate {count} diverse SerpAPI shopping search queries for:
- Aesthetic: {aesthetic}
- Category: {category}
- Gender: {gender}
{examples_str}

Return ONLY a JSON array of {count} query strings. No other text."""


# Hand-picked example queries per (aesthetic, category) to anchor the LLM.
# Just 2-3 per cell — enough to establish the vibe without over-constraining.
_AESTHETIC_QUERY_EXAMPLES: dict[str, dict[str, list[str]]] = {
    "streetwear": {
        "top": ["mens oversized graphic tee streetwear", "mens cropped hoodie box logo"],
        "pants": ["mens baggy cargo pants streetwear", "mens wide leg jeans light wash"],
        "shoes": ["mens jordan 1 mid sneakers", "mens nike dunk low sneakers"],
        "outerwear": ["mens varsity bomber jacket", "mens puffer vest streetwear"],
    },
    "edgy": {
        "top": ["mens black motorcycle tee", "mens distressed band tee vintage"],
        "pants": ["mens black skinny jeans distressed", "mens black leather pants slim"],
        "shoes": ["mens black combat boots leather", "mens pointed chelsea boots black"],
        "outerwear": ["mens black leather biker jacket", "mens black distressed denim jacket"],
    },
    "classic": {
        "top": ["mens oxford button down shirt light blue", "mens navy polo ralph lauren"],
        "pants": ["mens khaki chinos classic fit", "mens gray flannel wool trousers"],
        "shoes": ["mens brown penny loafers leather", "mens oxford dress shoes brown"],
        "outerwear": ["mens navy blazer classic fit", "mens cable knit cardigan cotton"],
    },
    "minimalist": {
        "top": ["mens plain white fitted tee premium", "mens gray merino wool crew neck"],
        "pants": ["mens slim black trousers minimal", "mens tapered navy chinos"],
        "shoes": ["mens white leather minimal sneakers", "mens black chelsea boots"],
        "outerwear": ["mens black minimal overcoat wool", "mens navy bomber jacket minimal"],
    },
    "preppy": {
        "top": ["mens pastel pink polo shirt", "mens striped rugby shirt"],
        "pants": ["mens chino shorts flat front khaki", "mens straight leg chinos green"],
        "shoes": ["mens boat shoes leather brown", "mens white tennis sneakers leather"],
        "outerwear": ["mens navy quilted vest", "mens cotton cable knit cardigan"],
    },
    "athleisure": {
        "top": ["mens performance tee dri-fit", "mens zip up hoodie athletic"],
        "pants": ["mens joggers tapered black athletic", "mens athletic sweatpants slim"],
        "shoes": ["mens running shoes nike", "mens adidas ultraboost sneakers"],
        "outerwear": ["mens windbreaker lightweight", "mens track jacket stripe"],
    },
    "rugged": {
        "top": ["mens flannel shirt plaid", "mens henley shirt waffle knit"],
        "pants": ["mens work pants canvas brown", "mens straight leg dark jeans"],
        "shoes": ["mens leather work boots brown", "mens hiking boots waterproof"],
        "outerwear": ["mens waxed cotton jacket field", "mens sherpa lined denim jacket"],
    },
    "bohemian": {
        "top": ["mens linen shirt relaxed fit", "mens embroidered peasant shirt"],
        "pants": ["mens linen drawstring pants", "mens relaxed fit corduroy pants"],
        "shoes": ["mens leather sandals brown", "mens suede ankle boots tan"],
        "outerwear": ["mens open knit cardigan", "mens suede field jacket"],
    },
    "smart-casual": {
        "top": ["mens unstructured button down linen", "mens merino polo slim fit"],
        "pants": ["mens stretch chinos slim fit navy", "mens tailored joggers charcoal"],
        "shoes": ["mens leather sneakers white minimal", "mens suede loafers navy"],
        "outerwear": ["mens unstructured cotton blazer", "mens light knit zip jacket"],
    },
}


async def generate_queries_for_gap(gap: CatalogGap, count: int | None = None) -> list[str]:
    """
    Use LLM to generate N diverse SerpAPI queries for a specific gap.

    Returns:
        List of query strings. Empty list on LLM failure.
    """
    n = count or gap.deficit
    if n <= 0:
        return []

    try:
        from services.llm import get_openai_client

        # Use a mini-model client for cheap query generation
        client = get_openai_client(model="gpt-4o-mini")
        prompt = _build_query_prompt(gap.aesthetic, gap.category, gap.gender, n)

        result = await client.analyze_with_text_async(
            prompt=prompt,
            system_message=_QUERY_GEN_SYSTEM_PROMPT,
            max_tokens=500,
            temperature=0.8,  # Want variety, not deterministic
            response_format={"type": "json_object"},
        )

        # LLM returns {"queries": [...]} or just an array wrapped in an object
        queries = result.get("queries") or result.get("response") or []
        if not isinstance(queries, list):
            # Sometimes the LLM returns the array as the dict value
            for v in result.values():
                if isinstance(v, list):
                    queries = v
                    break

        queries = [str(q).strip() for q in queries if q]
        return queries[:n]

    except Exception as e:
        logger.warning(f"gap_mapper: query gen failed for {gap.aesthetic}/{gap.category}: {e}")
        return []


async def plan_gap_fill(
    db: ClosetDatabase,
    target_per_cell: int = DEFAULT_TARGET_PER_CELL,
    max_gaps: int | None = None,
    genders: list[str] | None = None,
) -> list[tuple[CatalogGap, list[str]]]:
    """
    Analyze catalog, identify gaps, and generate queries for top-priority gaps.

    Args:
        db: ClosetDatabase instance
        target_per_cell: Target items per (aesthetic, category) cell
        max_gaps: Cap number of gaps processed (SerpAPI rate limit protection).
                  None = all gaps.
        genders: ["mens"] | ["mens", "womens"] etc.

    Returns:
        List of (gap, queries) tuples for gaps that got query generation.
    """
    distribution = analyze_catalog_distribution(db)
    gaps = identify_gaps(distribution, target_per_cell, genders=genders)

    logger.info(
        f"gap_mapper: catalog has {sum(distribution.values())} items across "
        f"{len(distribution)} cells; {len(gaps)} gaps identified"
    )

    if max_gaps:
        gaps = gaps[:max_gaps]

    # LLM calls run in parallel — independent gaps, I/O-bound
    import asyncio

    results = await asyncio.gather(
        *(generate_queries_for_gap(gap) for gap in gaps),
        return_exceptions=True,
    )

    plan: list[tuple[CatalogGap, list[str]]] = []
    for gap, queries in zip(gaps, results):
        if isinstance(queries, Exception) or not queries:
            continue
        plan.append((gap, queries))
        logger.info(
            f"gap_mapper: {gap.aesthetic}/{gap.category}/{gap.gender} "
            f"({gap.current_count}→{gap.target_count}) → {len(queries)} queries"
        )

    return plan


async def execute_gap_fill(
    db: ClosetDatabase,
    plan: list[tuple[CatalogGap, list[str]]],
    max_queries_total: int | None = None,
    dry_run: bool = False,
) -> dict:
    """
    Run the generated queries through the mart cache pipeline.

    Args:
        db: ClosetDatabase instance
        plan: Output of plan_gap_fill()
        max_queries_total: Cap total SerpAPI queries (rate limit protection)
        dry_run: If True, print what would be run without hitting SerpAPI

    Returns:
        Summary dict: {"queries_run": N, "inserted": N, "rejected": N, "skipped": N}
    """
    summary = {"queries_run": 0, "inserted": 0, "rejected": 0, "skipped": 0}
    queries_run = 0

    if dry_run:
        for gap, queries in plan:
            for q in queries:
                logger.info(f"[DRY RUN] {gap.aesthetic}/{gap.category}: {q}")
                queries_run += 1
                if max_queries_total and queries_run >= max_queries_total:
                    break
            if max_queries_total and queries_run >= max_queries_total:
                break
        summary["queries_run"] = queries_run
        return summary

    import asyncio

    from services.mart.search_service import SearchService
    from services.mart_cache.pipeline import cache_mart_results

    svc = SearchService()

    # Flatten to (gap, query) tuples, cap at max_queries_total
    todo: list[tuple[CatalogGap, str]] = []
    for gap, queries in plan:
        for q in queries:
            if max_queries_total and len(todo) >= max_queries_total:
                break
            todo.append((gap, q))
        if max_queries_total and len(todo) >= max_queries_total:
            break

    # Bounded concurrency. SerpAPI + Gemini + rembg together can saturate
    # the DB pool (max=30 connections) or rate limits if unbounded.
    _CONCURRENCY = 4
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def _process_one(gap: CatalogGap, query: str) -> dict:
        async with sem:
            try:
                loop = asyncio.get_event_loop()
                # SerpAPI client is sync/blocking — hand to executor
                results = await loop.run_in_executor(None, lambda: svc.search_products(query=query, max_results=2))
                if not results:
                    return {"skipped": 1}

                picked = None
                for r in results:
                    img = r.get("image_url", "")
                    url = r.get("product_url", "")
                    if img and url and "placeholder" not in img:
                        picked = r
                        break
                if not picked:
                    return {"skipped": 1}

                cache_result = await cache_mart_results(
                    [picked],
                    db,
                    category_hint=gap.category,
                    embed=True,
                    tag=True,
                    polish=True,
                )
                return {
                    "inserted": cache_result.get("inserted", 0),
                    "rejected": cache_result.get("rejected_multi", 0),
                    "skipped": cache_result.get("skipped", 0),
                }
            except Exception as e:
                logger.error(f"gap_mapper: query '{query}' failed: {e}")
                return {"skipped": 1}

    results = await asyncio.gather(*(_process_one(g, q) for g, q in todo))

    for r in results:
        for k, v in r.items():
            summary[k] = summary.get(k, 0) + v
    summary["queries_run"] = len(todo)
    return summary
