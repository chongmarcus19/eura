"""
Inspo API — generates styled outfit collages for the inspo feed, records
user feedback (swipes + item taps) for future scoring + commerce attribution.

Generation uses the same scoring/anchor/complementary logic as create_outfit
(methods/generation/) but with orchestration tailored to inspo needs:
batch generation, style rotation, source-agnostic pool. See
methods/generation/inspo.py for the orchestration.

Routes:
  POST   /inspo/generate                        — generate N new inspo outfits
  GET    /inspo/feed                            — list user's inspo outfits (newest first)
  POST   /inspo/outfits/{outfit_id}/swipe       — record aesthetic swipe
  POST   /inspo/outfits/{outfit_id}/items/{item_id}/tap  — record commerce tap
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from api.auth import get_current_user, rate_limiter
from methods.generation.inspo import (
    _load_swipe_feedback,
    create_inspo_outfits,
    product_to_generation_item,
)
from services.outfit_candidates import discover_candidates
from services.outfit_candidates.collage_render import render_inspo_collage, render_inspo_flatlay
from services.product_library.inspo import (
    create_inspo_outfit,
    get_user_inspo_outfits,
    record_item_tap,
    record_outfit_swipe,
)
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inspo", tags=["Inspo"])
db = ClosetDatabase()


# ---------------------------------------------------------------------------
# POST /inspo/generate
# ---------------------------------------------------------------------------


class InspoGenerateRequest(BaseModel):
    count: int = Field(default=5, ge=1, le=20, description="Number of outfits to generate")
    occasion: str | None = Field(default=None, description="Occasion hint (casual, work, date, ...)")
    category: str | None = Field(
        default=None,
        description="Optional category to anchor on ('top', 'dress', etc.)",
    )
    aesthetic_overrides: list[str] | None = Field(
        default=None,
        description=(
            "Override aesthetics for this generation (e.g., from onboarding payload "
            "before style_dna sync completes). If None, reads from user_style_dna."
        ),
    )

    model_config = ConfigDict(populate_by_name=True)


@router.post("/generate")
async def generate_inspo_outfits(
    request: InspoGenerateRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Assemble candidate items + run the stub selector + persist each outfit.
    Returns the generated outfits with their new inspo_outfit IDs.

    No collage rendering yet — frontend renders items individually for MVP.
    """
    user_id = current_user["user_id"]

    # Rate limit: 10 generations per minute per user
    is_limited, _, _ = rate_limiter.is_rate_limited(f"inspo_gen:{user_id}", limit=10, window_seconds=60)
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many inspo generations",
        )

    try:
        # 1. Discover candidates from product_library by structured filter on
        #    user's stated style preferences (aesthetic, colors, formality).
        #    Pool size scales with outfit count — give the generator headroom.
        candidates = discover_candidates(
            db,
            user_id=user_id,
            category=request.category,
            aesthetic_overrides=request.aesthetic_overrides,
            limit=max(20, request.count * 8),
        )

        if not candidates:
            return {
                "success": True,
                "data": {"outfits": [], "message": "No candidates available yet."},
            }

        # 2. Read user's aesthetics from style_dna for personalized rotation.
        #    Also load recent swipe feedback to nudge scoring.
        user_aesthetics: list[str] = []
        try:
            dna = db.get_user_style_preferences(user_id)
            if dna:
                sp = dna.get("style_preferences") or {}
                picks = sp.get("preferred_vibes") or sp.get("aesthetic_references") or sp.get("aesthetics") or []
                if isinstance(picks, list):
                    user_aesthetics = [str(a).lower().strip() for a in picks if a][:5]
        except Exception:
            pass

        swipe_feedback = None
        try:
            swipe_feedback = _load_swipe_feedback(db, user_id)
        except Exception:
            pass

        # 3. Convert to generation item shape and run styled generation.
        #    Personalized rotation + swipe feedback applied to scoring.
        pool = [product_to_generation_item(c) for c in candidates]
        outfit_drafts = create_inspo_outfits(
            pool,
            count=request.count,
            occasion=request.occasion,
            user_aesthetics=user_aesthetics or request.aesthetic_overrides,
            swipe_feedback=swipe_feedback,
        )

        if not outfit_drafts:
            return {
                "success": True,
                "data": {
                    "outfits": [],
                    "message": "Candidates available but not enough variety to build outfits.",
                },
            }

        # 3. Persist each outfit, return with IDs
        persisted = []
        for draft in outfit_drafts:
            items_for_db = [
                {
                    "id": item["item_id"],
                    "source": item.get("source", "product_library"),
                    "category": item.get("category"),
                    "shoppable": item.get("shoppable", False),
                }
                for item in draft["items"]
            ]
            result = create_inspo_outfit(
                db,
                user_id=user_id,
                items=items_for_db,
                generation_context={
                    "occasion": request.occasion,
                    "category": request.category,
                    "source_mix": draft["source_mix"],
                    "selector": "inspo_v1",
                    "score": draft["score"],
                    "anchor_id": draft.get("anchor_id"),
                },
            )
            if not result.get("success"):
                logger.warning(f"[INSPO:{user_id[:8]}] create_inspo_outfit failed: {result}")
                continue

            persisted.append(
                {
                    "outfit_id": result["outfit_id"],
                    "items": draft["items"],
                    "score": draft["score"],
                    "source_mix": draft["source_mix"],
                    "collage_url": None,
                }
            )

        logger.info(f"[INSPO:{user_id[:8]}] generated {len(persisted)} outfits from {len(candidates)} candidates")
        return {"success": True, "data": {"outfits": persisted}}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[INSPO:{user_id[:8]}] generate error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Inspo generation failed",
        ) from e


# ---------------------------------------------------------------------------
# GET /inspo/feed
# ---------------------------------------------------------------------------


@router.get("/feed")
async def get_inspo_feed(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
):
    """Return the user's inspo outfits, newest first."""
    user_id = current_user["user_id"]
    try:
        outfits = get_user_inspo_outfits(db, user_id=user_id, limit=limit)
        # Strip internal DB cols the client doesn't need
        cleaned = [
            {
                "outfit_id": str(o["id"]),
                "items": o["items"],
                "collage_url": o.get("collage_url"),
                "generation_context": o.get("generation_context") or {},
                "created_at": o["created_at"].isoformat() if o.get("created_at") else None,
            }
            for o in outfits
        ]
        return {"success": True, "data": {"outfits": cleaned}}
    except Exception as e:
        logger.error(f"[INSPO:{user_id[:8]}] feed error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load inspo feed",
        ) from e


# ---------------------------------------------------------------------------
# POST /inspo/outfits/{outfit_id}/swipe
# ---------------------------------------------------------------------------


class SwipeRequest(BaseModel):
    direction: str = Field(..., description="'like' or 'dislike'")

    model_config = ConfigDict(populate_by_name=True)


@router.post("/outfits/{outfit_id}/swipe")
async def swipe_outfit(
    outfit_id: str,
    request: SwipeRequest,
    current_user: dict = Depends(get_current_user),
):
    """Record an outfit-level aesthetic swipe (like/dislike)."""
    user_id = current_user["user_id"]
    result = record_outfit_swipe(db, user_id=user_id, outfit_id=outfit_id, direction=request.direction)
    if "error" in result:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result["error"])
    return {"success": True, "data": {"swipe_id": result["swipe_id"]}}


# ---------------------------------------------------------------------------
# POST /inspo/outfits/{outfit_id}/items/{item_id}/tap
# ---------------------------------------------------------------------------


class TapRequest(BaseModel):
    source: str = Field(..., description="'closet' | 'product_library' | 'mart'")
    affiliate_url: str | None = Field(default=None)
    source_context: str | None = Field(
        default="inspo",
        description="UX surface ('inspo', 'mart_search', 'complete_look', 'celebrity_style')",
    )

    model_config = ConfigDict(populate_by_name=True)


@router.post("/outfits/{outfit_id}/items/{item_id}/tap")
async def tap_item(
    outfit_id: str,
    item_id: str,
    request: TapRequest,
    current_user: dict = Depends(get_current_user),
):
    """Record an item-level commerce tap."""
    user_id = current_user["user_id"]
    result = record_item_tap(
        db,
        user_id=user_id,
        outfit_id=outfit_id,
        item_id=item_id,
        source=request.source,
        affiliate_url=request.affiliate_url,
        source_context=request.source_context,
    )
    if "error" in result:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result["error"])
    return {"success": True, "data": {"tap_id": result["tap_id"]}}


# ---------------------------------------------------------------------------
# GET /inspo/outfits/{outfit_id}/collage — render a PNG for the outfit
# ---------------------------------------------------------------------------


def _hash_outfit_items(items: list[dict]) -> str:
    """
    Stable hash of the outfit's item IDs for cache invalidation.
    Sorted so order doesn't affect the hash — the same items in a different
    order should produce the same collage.
    """
    import hashlib

    ids = sorted(str(it.get("id") or it.get("item_id") or "") for it in items)
    return hashlib.md5("|".join(ids).encode()).hexdigest()


@router.get("/outfits/{outfit_id}/collage")
async def get_outfit_collage(
    outfit_id: str,
    force_refresh: bool = Query(default=False, description="Bypass cache, re-render"),
    current_user: dict = Depends(get_current_user),
):
    """
    Render and return a flat-lay collage PNG for an inspo outfit.

    Caches results — first render hits Gemini ($0.01, 5s), subsequent views
    return cached bytes. Cache invalidates automatically if the outfit's
    items list changes (detected via MD5 hash). Pass ?force_refresh=true
    to skip cache and re-render.
    """
    user_id = current_user["user_id"]

    # Load the outfit + any cached collage
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT items, user_id, cached_collage_data, collage_items_hash
            FROM inspo_outfits WHERE id = %s
            """,
            (outfit_id,),
        )
        row = cursor.fetchone()

    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outfit not found")
    if str(row["user_id"]) != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your outfit")

    items = row["items"] or []
    if not items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Outfit has no items to render",
        )

    # Cache check — serve cached bytes if items haven't changed
    current_hash = _hash_outfit_items(items)
    if (
        not force_refresh
        and row.get("cached_collage_data") is not None
        and row.get("collage_items_hash") == current_hash
    ):
        logger.info(f"[INSPO:{user_id[:8]}] collage cache HIT for outfit {outfit_id[:8]}")
        return Response(content=bytes(row["cached_collage_data"]), media_type="image/png")

    # Cache miss — render and store
    try:
        renderer_used = "gemini"
        png_bytes = await render_inspo_flatlay(items, db)
        if png_bytes is None:
            logger.info(f"[INSPO:{user_id[:8]}] Gemini flatlay failed, falling back to Python renderer")
            png_bytes = await render_inspo_collage(items, db)
            renderer_used = "python"
    except Exception as e:
        logger.error(f"[INSPO:{user_id[:8]}] collage render failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Collage rendering failed",
        ) from e

    if png_bytes is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No item images could be resolved for collage",
        )

    # Store in cache — best effort, don't fail the request if DB write fails
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE inspo_outfits
                SET cached_collage_data = %s,
                    cached_collage_renderer = %s,
                    cached_collage_generated_at = NOW(),
                    collage_items_hash = %s
                WHERE id = %s
                """,
                (png_bytes, renderer_used, current_hash, outfit_id),
            )
        logger.info(
            f"[INSPO:{user_id[:8]}] cached collage for outfit {outfit_id[:8]} "
            f"({renderer_used}, {len(png_bytes)} bytes)"
        )
    except Exception as e:
        logger.warning(f"[INSPO:{user_id[:8]}] failed to cache collage: {e}")

    return Response(content=png_bytes, media_type="image/png")
