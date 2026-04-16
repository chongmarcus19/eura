"""
Mart → product_library caching pipeline.

Flow:
    User query arrives
    → mart.search_service returns live SerpAPI results (fast path, unchanged)
    → Results returned to user immediately
    → Async fire-and-forget: cache_mart_results(products, db, category_hint)
      ├── dedup by affiliate_url (== product_url from Mart)
      ├── for NEW products: download image, embed via FashionCLIP, INSERT
      ├── for SEEN products: bump last_seen_at + times_shown
      └── products with blank/invalid image_url are skipped

Over time product_library fills with real-world search results. The
candidate assembly service (services/outfit_candidates/) can then search
the library via pgvector instead of hitting SerpAPI for every request,
amortizing cost.

Staleness: products not surfaced in 60+ days should probably be refreshed
or deactivated — see a future scheduled job (not in this PR).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import httpx

# Add backend to path for standalone import
backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.product_library.products import (
    add_product,
    bump_last_seen,
    find_product_by_affiliate_url,
)
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

# Don't download huge images — product thumbnails are typically <200KB.
MAX_IMAGE_BYTES = 2_000_000
IMAGE_DOWNLOAD_TIMEOUT = 10.0

# Products without valid images can't be embedded, so we skip them.
# A product_library row without embeddings is mostly useless for downstream
# semantic search, so it's better to not cache than to cache incomplete data.


async def _download_image(url: str) -> bytes | None:
    """Fetch product image as bytes. Returns None on failure."""
    if not url:
        return None
    try:
        async with httpx.AsyncClient(timeout=IMAGE_DOWNLOAD_TIMEOUT, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            if len(resp.content) > MAX_IMAGE_BYTES:
                logger.warning(f"image too large ({len(resp.content)} bytes): {url[:80]}")
                return None
            return resp.content
    except Exception as e:
        logger.warning(f"image download failed ({type(e).__name__}): {url[:80]}")
        return None


async def embed_product_image(image_url: str) -> list[float] | None:
    """
    Download a product image and return its FashionCLIP embedding as a list.
    FashionCLIP model is loaded lazily on first call (singleton in fashion_clip).
    Returns None on any failure (download, decode, embed).
    """
    img_bytes = await _download_image(image_url)
    if img_bytes is None:
        return None

    # FashionCLIP is sync CPU-bound — run in executor so we don't block event loop.
    def _embed():
        from services.computer_vision.fashion_clip import generate_image_embedding

        arr = generate_image_embedding(img_bytes)
        return arr.tolist()

    try:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _embed)
    except Exception as e:
        logger.warning(f"embedding failed ({type(e).__name__}): {image_url[:80]}")
        return None


def _mart_to_product_fields(
    mart_result: dict,
    category_hint: str | None,
    image_embedding: list[float] | None,
) -> dict:
    """Map a Mart search result dict → product_library insert fields."""
    # Parse price string like "$99.99" or "$1,299" — keep it permissive, strip to float.
    price = None
    price_str = (mart_result.get("price") or "").replace("$", "").replace(",", "").strip()
    try:
        price = float(price_str) if price_str else None
    except ValueError:
        price = None

    return {
        "name": mart_result.get("title", "")[:255] or "Untitled",
        "brand": mart_result.get("brand"),
        "category": category_hint or "unknown",
        "color": None,
        "price": price,
        "currency": mart_result.get("currency", "USD"),
        "image_url": mart_result.get("image_url", ""),
        "affiliate_url": mart_result.get("product_url", ""),
        "merchant": mart_result.get("source"),
        "image_embedding": image_embedding,
        "tags": ["mart_cached"],
        "source_type": "mart_cached",
        "active": True,
    }


async def _tag_product(image_url: str, title: str) -> dict:
    """Thin wrapper so callers can read the tagger result before commit."""
    from services.product_library.tagger import tag_product_image

    return await tag_product_image(image_url, title=title)


def _persist_attributes(db: ClosetDatabase, product_id: str, attrs: dict) -> None:
    import psycopg2.extras

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE product_library SET attributes = %s WHERE id = %s",
            (psycopg2.extras.Json(attrs), product_id),
        )


async def _polish_and_update(db: ClosetDatabase, product_id: str, image_url: str, category: str | None = None) -> bool:
    """
    Download product image, extract garment, UPDATE display_image_data.

    Dual-mode:
      1. Try FASHN first — human-parser-based extraction that returns
         JUST the garment from on-model shots (no person, no background).
         Best for Mart product photos where a model is wearing the item.
      2. Fall back to rembg if FASHN returns None (flat-lay, hanger,
         studio-on-white shots where there's no body to parse). rembg
         removes background but keeps hands/model if present.

    Net effect: on-model shots get clean garment-only cutouts (FASHN),
    everything else gets background-removed cutouts (rembg). Both are
    transparent PNGs stored in display_image_data.
    """
    import asyncio

    img_bytes = await _download_image(image_url)
    if img_bytes is None:
        return False

    loop = asyncio.get_event_loop()

    from services.product_library.polish import polish_image_bytes, polish_image_bytes_fashn

    polished = await loop.run_in_executor(None, polish_image_bytes_fashn, img_bytes, category)
    if polished is not None:
        logger.debug(f"FASHN polish succeeded for {product_id[:8]} ({category})")
    else:
        polished = await loop.run_in_executor(None, polish_image_bytes, img_bytes, category)

    if polished is None:
        return False

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE product_library SET display_image_data = %s WHERE id = %s",
            (polished, product_id),
        )
    return True


async def cache_mart_results(
    mart_results: list[dict],
    db: ClosetDatabase,
    category_hint: str | None = None,
    embed: bool = True,
    tag: bool = True,
    polish: bool = True,
) -> dict:
    """
    Cache a batch of Mart search results into product_library.

    Fire-and-forget friendly: wrap in asyncio.create_task() from callers
    so the user-facing path doesn't block on embedding/tagging/polishing.

    Args:
        mart_results: list of product dicts from mart.search_service
        db: ClosetDatabase instance
        category_hint: best-guess category ("top", "pants", "shoes") from
                       the gap_mapper that generated the query. Stored on
                       the product row for filtering.
        embed: if False, skip FashionCLIP embedding (test / seed flows).
        tag: if False, skip Gemini Vision attribute tagging (test / cost-control).
        polish: if False, skip rembg background removal (test / cost-control).

    Returns: {"inserted", "bumped", "skipped", "failed", "tagged", "polished",
              "rejected_multi"}.
    rejected_multi counts products dropped because the tagger flagged the
    photo as containing multiple garments / a collection / a lifestyle scene.
    Those photos render badly in inspo collages.
    """
    inserted = 0
    bumped = 0
    skipped = 0
    failed = 0
    tagged = 0
    polished = 0
    rejected_multi = 0

    for result in mart_results:
        affiliate_url = result.get("product_url", "").strip()
        image_url = result.get("image_url", "").strip()

        if not affiliate_url or not image_url:
            skipped += 1
            continue

        try:
            # Dedup: have we seen this exact URL before?
            existing = find_product_by_affiliate_url(db, affiliate_url)
            if existing:
                bump_last_seen(db, existing["id"])
                bumped += 1
                continue

            # Tag FIRST so we can reject multi-garment / collection photos
            # before paying the embed + insert + polish cost. Stack-of-jeans
            # and collection-grid photos render terribly in inspo collages
            # (they look like product catalog screenshots, not styled outfits).
            attrs: dict = {}
            if tag:
                attrs = await _tag_product(image_url, result.get("title", ""))
                if attrs.get("single_garment") is False:
                    rejected_multi += 1
                    logger.info(
                        f"rejected multi-garment photo: {result.get('title', '')[:60]}"
                    )
                    continue

            # New product — embed + insert
            image_embedding = None
            if embed:
                image_embedding = await embed_product_image(image_url)
                if image_embedding is None:
                    # Couldn't embed — skip rather than cache without the semantic handle
                    skipped += 1
                    continue

            fields = _mart_to_product_fields(result, category_hint, image_embedding)
            result_dict = add_product(db, fields)
            if not result_dict.get("success"):
                failed += 1
                logger.warning(f"add_product rejected mart result: {result_dict.get('error')}")
                continue
            inserted += 1
            new_pid = result_dict["product_id"]

            # Persist the attributes we already have from the pre-check.
            if attrs:
                _persist_attributes(db, new_pid, attrs)
                tagged += 1

            # Best-effort background removal via rembg. Failure just means the
            # collage renderer falls back to the original (with-bg) image URL
            # for this product — still functional, just less polished.
            if polish:
                ok = await _polish_and_update(db, new_pid, image_url, category=category_hint)
                if ok:
                    polished += 1

        except Exception as e:
            failed += 1
            logger.error(
                f"cache_mart_results: unexpected error on {affiliate_url[:60]}: {e}",
                exc_info=True,
            )

    logger.info(
        f"mart cache: inserted={inserted} bumped={bumped} skipped={skipped} "
        f"failed={failed} tagged={tagged} polished={polished} "
        f"rejected_multi={rejected_multi}"
    )
    return {
        "inserted": inserted,
        "bumped": bumped,
        "skipped": skipped,
        "failed": failed,
        "tagged": tagged,
        "polished": polished,
        "rejected_multi": rejected_multi,
    }
