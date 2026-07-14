#!/usr/bin/env python3
"""
Persona outfit diversity experiment.

Seeds ONE shared catalog (~20-30 diverse Mart items spanning streetwear,
minimalist, and classic aesthetics), then runs 3 user personas against it:
  - Streetwear user (aesthetics: streetwear, edgy)
  - Minimalist user (aesthetics: minimalist, smart-casual)
  - Classic user (aesthetics: classic, preppy)

Each persona generates 3 outfits. All 9 outfits rendered as Gemini Depop
flat-lays for side-by-side comparison.

If scoring works: same catalog, different outfits per persona.
If scoring doesn't differentiate: all personas get similar outfits → fix needed.

Usage:
    cd backend && python3 -m scripts.test_persona_outfits

Outputs:
    /persona_<name>_<N>.png  (9 flat-lay PNGs at project root)

Cleans up seeded products after run.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
_project_root = _backend_root.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv

load_dotenv(_backend_root / ".env")

import psycopg2
from psycopg2.extras import RealDictCursor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("persona_outfits")


# ============================================================================
# Shared catalog: diverse Mart queries across aesthetics
# ============================================================================

CATALOG_QUERIES = [
    # Streetwear items
    ("top", "mens oversized graphic tee black"),
    ("top", "mens cropped hoodie streetwear"),
    ("pants", "mens cargo pants black streetwear"),
    ("pants", "mens wide leg jeans baggy"),
    ("shoes", "mens jordan 1 sneakers"),
    ("shoes", "mens chunky sneakers white platform"),
    ("outerwear", "mens varsity bomber jacket"),
    # Minimalist items
    ("top", "mens plain white fitted t shirt"),
    ("top", "mens gray crew neck sweater minimal"),
    ("pants", "mens slim black trousers minimal"),
    ("pants", "mens tapered chinos navy"),
    ("shoes", "mens white leather minimal sneakers"),
    ("shoes", "mens black chelsea boots"),
    ("outerwear", "mens black minimal overcoat"),
    # Classic/preppy items
    ("top", "mens light blue oxford shirt"),
    ("top", "mens navy polo shirt ralph lauren"),
    ("pants", "mens khaki chinos classic fit"),
    ("pants", "mens gray flannel trousers"),
    ("shoes", "mens brown penny loafers"),
    ("shoes", "mens white canvas sneakers"),
    ("outerwear", "mens navy blazer classic"),
    ("outerwear", "mens cable knit cardigan"),
]

PERSONAS = [
    {
        "name": "streetwear",
        "aesthetics": ["streetwear", "edgy"],
        "label": "Streetwear User",
    },
    {
        "name": "minimalist",
        "aesthetics": ["minimalist", "smart-casual"],
        "label": "Minimalist User",
    },
    {
        "name": "classic",
        "aesthetics": ["classic", "preppy"],
        "label": "Classic User",
    },
]


def _fetch_and_cache_one(category: str, query: str, retries: int = 3) -> bool:
    """Try to cache one real Mart product for this query. Returns True if inserted."""
    from services.mart.search_service import SearchService

    svc = SearchService()
    for attempt in range(retries):
        results = svc.search_products(query=query, max_results=5)
        for r in results:
            img = r.get("image_url", "")
            url = r.get("product_url", "")
            if img and url and "placeholder" not in img:
                return r
    return None


async def seed_catalog() -> int:
    """Seed the shared catalog. Returns count of items inserted."""
    from services.mart_cache.pipeline import cache_mart_results
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    inserted = 0

    for cat, query in CATALOG_QUERIES:
        product = _fetch_and_cache_one(cat, query)
        if not product:
            logger.warning(f"  SKIP: no Mart result for '{query}'")
            continue

        summary = await cache_mart_results([product], db, category_hint=cat, embed=True, tag=True, polish=True)
        if summary["inserted"] >= 1:
            inserted += 1
            logger.info(f"  [{cat}] {product.get('title', '')[:45]} -> cached")
        elif summary["rejected_multi"]:
            logger.info(f"  [{cat}] {product.get('title', '')[:45]} -> rejected (multi-garment)")
        elif summary["bumped"]:
            inserted += 1  # Already exists, still usable
            logger.info(f"  [{cat}] {product.get('title', '')[:45]} -> bumped (exists)")

    logger.info(f"\nCatalog seeded: {inserted} items from {len(CATALOG_QUERIES)} queries")
    return inserted


async def generate_persona_outfits(persona: dict) -> list[dict]:
    """Generate 3 outfits for a persona from the shared catalog."""
    from methods.generation.inspo import create_inspo_outfits, product_to_generation_item
    from services.outfit_candidates import discover_candidates
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()

    # Pull from the full shared catalog (no user-specific filtering —
    # we want to test whether SCORING differentiates, not filtering)
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, name, brand, category, subcategory, color, style, price,
                   currency, image_url, affiliate_url, merchant, attributes,
                   times_shown, image_embedding
            FROM product_library
            WHERE active = TRUE AND source_type = 'mart_cached'
              AND display_image_data IS NOT NULL
            ORDER BY created_at DESC
            LIMIT 50
            """
        )
        rows = cur.fetchall()

    candidates = [dict(r) for r in rows]
    pool = [product_to_generation_item(c) for c in candidates]

    logger.info(f"\n{'=' * 60}")
    logger.info(f"  {persona['label']} — aesthetics: {persona['aesthetics']}")
    logger.info(f"  pool: {len(pool)} items")

    outfits = create_inspo_outfits(
        pool,
        count=3,
        user_aesthetics=persona["aesthetics"],
    )

    for i, outfit in enumerate(outfits):
        items_summary = [(it["category"], it.get("name", "?")[:30]) for it in outfit["items"]]
        logger.info(f"  outfit {i + 1}: score={outfit['score']:.3f} items={items_summary}")

    return outfits


async def render_flatlay(outfit: dict, label: str) -> Path | None:
    """Render one outfit as a Gemini Depop flat-lay."""
    import os

    from google import genai
    from google.genai import types

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None

    model_id = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
    client = genai.Client(api_key=api_key)

    # Load cutouts from DB
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()

    contents = []
    item_count = 0
    for item in outfit["items"]:
        item_id = item.get("item_id")
        if not item_id:
            continue
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT display_image_data, name, category FROM product_library WHERE id = %s",
                (item_id,),
            )
            row = cur.fetchone()
        if not row or not row.get("display_image_data"):
            continue

        item_count += 1
        cat = (row["category"] or "item").upper()
        name = (row["name"] or "item")[:50]
        contents.append(f"IMAGE {item_count} — {cat} ({name}):")
        contents.append(
            types.Part.from_bytes(
                data=bytes(row["display_image_data"]),
                mime_type="image/png",
            )
        )

    if item_count < 2:
        logger.warning(f"  {label}: only {item_count} cutouts, skipping flatlay")
        return None

    prompt = (
        f"You are given {item_count} individual clothing item cutouts. Compose them into "
        "a single outfit flat-lay photo like a Depop listing or outfit-of-the-day "
        "post. Rules:\n"
        "- Arrange as if someone casually but intentionally placed them on a clean surface\n"
        "- Natural overlap between pieces — not a grid, not perfectly aligned\n"
        "- Each item at a slight natural angle\n"
        "- Clean, bright, white background\n"
        "- Preserve each garment EXACTLY as shown — same color, fabric, pattern\n"
        "- Do NOT generate extra items or duplicates\n"
        "- Make it look effortless and curated, like a fashion blogger's photo"
    )
    contents.append(prompt)

    try:
        response = await client.aio.models.generate_content(
            model=model_id,
            contents=contents,
            config=types.GenerateContentConfig(
                response_modalities=["TEXT", "IMAGE"],
                temperature=0.2,
            ),
        )

        if not response.candidates:
            return None
        for candidate in response.candidates:
            content = getattr(candidate, "content", None)
            if not content or not content.parts:
                continue
            for part in content.parts:
                inline = getattr(part, "inline_data", None)
                if inline and inline.data:
                    data = inline.data
                    if isinstance(data, str):
                        import base64

                        data = base64.b64decode(data)
                    out_path = _project_root / f"persona_{label}.png"
                    out_path.write_bytes(data)
                    logger.info(f"  -> {out_path.name} ({len(data):,} bytes)")
                    return out_path
    except Exception as e:
        logger.warning(f"  Gemini failed for {label}: {type(e).__name__}: {e}")
    return None


def cleanup():
    """Clean up test-generated inspo data. Does NOT delete product_library
    items — those are shared catalog data that should persist."""
    from utils.config import DATABASE_CONFIG

    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM inspo_item_taps WHERE tapped_at > NOW() - INTERVAL '30 minutes'")
        cur.execute("DELETE FROM inspo_outfit_swipes WHERE swiped_at > NOW() - INTERVAL '30 minutes'")
        cur.execute("DELETE FROM inspo_outfits WHERE created_at > NOW() - INTERVAL '30 minutes'")
        conn.commit()
        logger.info("cleaned up test inspo data (product_library preserved)")
    finally:
        conn.close()


async def main():
    logger.info("=" * 60)
    logger.info("PERSONA OUTFIT DIVERSITY EXPERIMENT")
    logger.info("Shared catalog, 3 personas, 3 outfits each, Gemini Depop flat-lays")
    logger.info("=" * 60)

    # Phase 1: Seed shared catalog
    logger.info("\n--- SEEDING SHARED CATALOG ---")
    count = await seed_catalog()
    if count < 6:
        logger.error(f"Only {count} items seeded — need at least 6 for meaningful test")
        cleanup()
        return

    # Phase 2: Generate outfits per persona
    all_outfits: list[tuple[dict, list[dict]]] = []
    for persona in PERSONAS:
        outfits = await generate_persona_outfits(persona)
        all_outfits.append((persona, outfits))

    # Phase 3: Render Gemini flat-lays
    logger.info("\n--- RENDERING GEMINI FLAT-LAYS ---")
    produced = []
    for persona, outfits in all_outfits:
        for i, outfit in enumerate(outfits):
            label = f"{persona['name']}_{i + 1}"
            path = await render_flatlay(outfit, label)
            if path:
                produced.append((persona["label"], i + 1, path))

    # Summary
    logger.info("\n" + "=" * 60)
    logger.info(f"RESULTS: {len(produced)} flat-lays produced")
    for persona_label, idx, path in produced:
        logger.info(f"  {persona_label} outfit {idx}: {path.name}")
    logger.info("=" * 60)
    logger.info("Compare outputs — do different personas get different outfits?")
    logger.info("Look for: different items selected, different aesthetics, different vibes")

    cleanup()


if __name__ == "__main__":
    asyncio.run(main())
