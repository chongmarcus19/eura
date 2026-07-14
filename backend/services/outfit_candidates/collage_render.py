"""
Polymorphic collage renderer for inspo outfits.

Two rendering paths:
  1. render_inspo_collage — deterministic Python renderer (fast, free, fallback)
  2. render_inspo_flatlay — Gemini-composed Pinterest/Depop-style flat-lay
     (sends individual cutouts as labeled images, Gemini arranges them)

render_inspo_flatlay is the primary path for user-facing inspo collages.
render_inspo_collage is the fallback if Gemini fails or for non-user-facing
contexts (tests, thumbnails, debug).

Both paths share the same image collection logic (_collect_item_bytes) which
fetches from closet (DB BYTEA), product_library (display_image_data or URL),
or mart (URL).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import httpx

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

# Per-image download cap. Keeps slow sites from blocking the whole render.
IMAGE_DOWNLOAD_TIMEOUT = 8.0
MAX_IMAGE_BYTES = 5_000_000


async def _download_url(url: str) -> bytes | None:
    """Fetch remote image as bytes. Returns None on failure."""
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


def _fetch_library_image_and_meta(db: ClosetDatabase, item_id: str) -> dict | None:
    """
    Get product_library image + metadata. Prefers display_image_data
    (background-removed by rembg at cache time) over the original image_url.
    Falls back to downloading image_url if display_image_data is absent
    (older products cached before polish pipeline was added, or products
    where rembg failed).
    """
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT image_url, display_image_data, category, subcategory
            FROM product_library
            WHERE id = %s
            """,
            (item_id,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


async def _collect_item_bytes(item: dict, db: ClosetDatabase) -> dict | None:
    """
    Fetch image bytes + metadata for a single outfit item and return the
    dict shape that generate_collage expects. Returns None if the item
    image can't be fetched — caller filters.

    Closet items reuse the existing utils/image_utils helper (handles both
    the S3 image_url path — transparent PNGs, best for flat-lay — and the
    DB BYTEA fallback). Product library / Mart items are downloaded via
    httpx since they're external URLs not stored in closet_items' schema.
    """
    source = item.get("source")
    item_id = item.get("id") or ""

    if source == "closet":
        # Reuse the production bridge path. `prefer_original=True` gets the
        # transparent (background-removed) PNG, which composites best on
        # the flat-lay canvas — falling back to display_image_data (JPG
        # with background) or the raw image_data BYTEA only if S3 URLs
        # are absent.
        closet_item = db.get_item(item_id, include_image=True)
        if not closet_item:
            return None
        from utils.image_utils import get_image_bytes_from_item

        img = get_image_bytes_from_item(closet_item, prefer_original=True)
        if not img:
            return None
        return {
            "image_data": bytes(img),
            "category": closet_item.get("category") or item.get("category", "top"),
            "subcategory": closet_item.get("subcategory"),
            "layer_position": closet_item.get("layer_position"),
        }

    if source == "product_library":
        meta = _fetch_library_image_and_meta(db, item_id) or {}
        # Prefer the rembg-polished version stored at cache time.
        # Falls back to downloading the original image_url (possibly
        # background-heavy) if the polished version is absent.
        polished = meta.get("display_image_data")
        if polished:
            img = bytes(polished)
        else:
            url = meta.get("image_url")
            img = await _download_url(url) if url else None
        if not img:
            return None
        return {
            "image_data": img,
            "category": meta.get("category") or item.get("category", "top"),
            "subcategory": meta.get("subcategory"),
            "layer_position": None,
        }

    if source == "mart":
        # Live Mart items carry the URL on the item dict itself (not in a
        # table, since Mart items aren't always cached yet).
        url = item.get("image_url")
        img = await _download_url(url) if url else None
        if not img:
            return None
        return {
            "image_data": img,
            "category": item.get("category") or "top",
            "subcategory": item.get("subcategory"),
            "layer_position": None,
        }

    logger.warning(f"unknown item source: {source}")
    return None


async def render_inspo_collage(
    outfit_items: list[dict],
    db: ClosetDatabase,
    canvas_size: tuple[int, int] = (900, 1200),
) -> bytes | None:
    """
    Render a flat-lay collage for an inspo outfit with mixed sources.

    Args:
        outfit_items: items from inspo_outfits.items — each dict has
            `id`, `source`, optional `category`, optional `image_url`
            (for mart items).
        db: ClosetDatabase instance
        canvas_size: output size (w, h) in pixels

    Returns:
        PNG bytes of the rendered collage, or None if no items could be
        resolved to images.
    """
    # Download + DB-fetch images in parallel. Keep a sensible cap on concurrency
    # so we don't hammer CDNs if an outfit has many shoppable items.
    sem = asyncio.Semaphore(4)

    async def _collect(item):
        async with sem:
            return await _collect_item_bytes(item, db)

    results = await asyncio.gather(*(_collect(it) for it in outfit_items))
    collage_items = [r for r in results if r is not None]

    if not collage_items:
        logger.warning("no items resolved to images — collage skipped")
        return None

    # generate_collage is sync + CPU/PIL work — run in executor
    from services.visualization.collage import generate_collage

    loop = asyncio.get_event_loop()
    png_bytes = await loop.run_in_executor(
        None,
        lambda: generate_collage(collage_items, canvas_size=canvas_size),
    )
    return png_bytes


# ---------------------------------------------------------------------------
# Gemini flat-lay composition (primary path for user-facing inspo)
# ---------------------------------------------------------------------------

# Locked-in prompt — Depop style, chosen by both cofounders after A/B test.
# Tightened for fidelity: stronger preservation language, no redrawing.
_FLATLAY_PROMPT = (
    "You are given {n} individual clothing item cutouts. Compose them into "
    "a single outfit flat-lay photo like a Depop listing or outfit-of-the-day "
    "post.\n\n"
    "ABSOLUTE RULES (must follow):\n"
    "- PRESERVE each garment's exact photographic detail — same colors, fabric "
    "weave, prints, graphics, stitching, and texture. Do NOT redraw, smooth, "
    "re-render, or stylize any item. Copy the pixels as shown.\n"
    "- Do NOT generate extra items or duplicates. The output must contain "
    "exactly {n} garments — no more, no less.\n"
    "- Do NOT add tags, labels, text, or watermarks.\n\n"
    "LAYOUT RULES:\n"
    "- Arrange as if someone casually but intentionally placed them on a clean surface\n"
    "- Natural overlap between pieces — not a grid, not perfectly aligned\n"
    "- Each item at a slight natural angle (5-15 degrees max)\n"
    "- Overlap should not hide more than 25% of any item — each piece must remain clearly identifiable\n"
    "- Clean, bright, neutral background (white, cream, or light beige surface)\n"
    "- Soft natural shadow under each item for depth\n\n"
    "Make it look effortless and curated, like a stylist's Instagram flat-lay."
)

# Lower temperature = more deterministic output. We want the model to paste
# cutouts, not creatively reinterpret them. 0.0 is too rigid (no composition
# variation); 0.1 keeps the model honest while allowing layout variety.
_FLATLAY_TEMPERATURE = 0.1

# Google's guidance: more input images → more hallucination risk. Cap at 5
# so Gemini doesn't try to invent a 6th item or merge two into one.
_FLATLAY_MAX_ITEMS = 5


async def render_inspo_flatlay(
    outfit_items: list[dict],
    db: ClosetDatabase,
) -> bytes | None:
    """
    Compose a Pinterest/Depop-style flat-lay by sending individual item
    cutouts to Gemini as separate labeled images.

    This is the primary rendering path for user-facing inspo collages.
    Falls back to None on any Gemini failure — caller should try
    render_inspo_collage as fallback.

    Args:
        outfit_items: items from inspo_outfits.items — each dict has
            `id`, `source`, optional `category`.
        db: ClosetDatabase instance

    Returns:
        PNG bytes of the Gemini-composed flat-lay, or None on failure.
    """
    import os

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        logger.warning("GEMINI_API_KEY not set — flatlay rendering disabled")
        return None

    # Collect individual item cutouts
    sem = asyncio.Semaphore(4)

    async def _collect(item):
        async with sem:
            return await _collect_item_bytes(item, db)

    results = await asyncio.gather(*(_collect(it) for it in outfit_items))
    collected = [(outfit_items[i], r) for i, r in enumerate(results) if r is not None]

    if len(collected) < 2:
        logger.warning(f"only {len(collected)} items resolved — need at least 2 for flatlay")
        return None

    # Cap input items — Gemini hallucinates more with 6+ images. Prioritize
    # core layers (top, bottom, shoes) and outerwear; drop optional accents.
    if len(collected) > _FLATLAY_MAX_ITEMS:
        _LAYER_PRIORITY = {"base": 0, "bottom": 1, "feet": 2, "full": 0, "outer": 3, "mid": 4, "accent": 5}
        collected.sort(key=lambda c: _LAYER_PRIORITY.get((c[0].get("layer_position") or "accent").lower(), 9))
        dropped = len(collected) - _FLATLAY_MAX_ITEMS
        collected = collected[:_FLATLAY_MAX_ITEMS]
        logger.info(f"flatlay: capped to {_FLATLAY_MAX_ITEMS} items (dropped {dropped} accent/secondary layers)")

    # Build Gemini content: labeled images + prompt
    try:
        from google import genai
        from google.genai import types

        contents = []
        for i, (orig_item, item_data) in enumerate(collected):
            cat = (item_data.get("category") or "item").upper()
            name = orig_item.get("name") or orig_item.get("category") or "item"
            contents.append(f"IMAGE {i + 1} — {cat} ({name[:50]}):")
            contents.append(
                types.Part.from_bytes(
                    data=item_data["image_data"],
                    mime_type="image/png",
                )
            )

        contents.append(_FLATLAY_PROMPT.format(n=len(collected)))

        model_id = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
        client = genai.Client(api_key=api_key)

        response = await client.aio.models.generate_content(
            model=model_id,
            contents=contents,
            config=types.GenerateContentConfig(
                response_modalities=["TEXT", "IMAGE"],
                temperature=_FLATLAY_TEMPERATURE,
            ),
        )

        if not response.candidates:
            logger.warning("Gemini flatlay returned no candidates")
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
                    logger.info(f"Gemini flatlay composed {len(collected)} items ({len(data):,} bytes)")
                    return data

        logger.warning("Gemini flatlay returned no image in response")
        return None

    except Exception as e:
        logger.warning(f"Gemini flatlay failed ({type(e).__name__}): {e}")
        return None
