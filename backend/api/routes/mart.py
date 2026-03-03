"""
Mira Mart routes — shopping feed for wardrobe gaps.

Provides a two-mode product feed (starter / gap) using SerpAPI for
product search and the existing closet analysis + integration scoring
services for personalized recommendations.
"""

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, List

from fastapi import APIRouter, HTTPException, status, Depends, Query, Body
from pydantic import BaseModel
from pathlib import Path
import sys

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from api.auth import get_current_user
from api.models import UserModel
from services.storage.closet_db import ClosetDatabase
from services.mart.search_service import SearchService
from services.mart.gap_mapper import map_gap_to_query, gap_to_hypothetical, get_starter_essentials
from services.styling_profile import load_styling_profile
from methods.generation import USE_STYLING_PROFILE
from utils.cache import LRUCacheTTL

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mart", tags=["Mart"])

# Initialize services
db = ClosetDatabase()
search = SearchService()

MODE_THRESHOLD = 20
GAPS_PER_PAGE = 8
MAX_PAGE = 4  # Cap at 4 pages — SerpAPI quality degrades after offset ~10-15

# Gap cache — avoids re-running expensive LLM-based gap analysis on every page
gap_cache = LRUCacheTTL(max_items=200, ttl_seconds=3600)


# ---------------------------------------------------------------------------
# Internal helpers — call existing service classes directly
# ---------------------------------------------------------------------------

def _get_closet_count(user_id: str) -> int:
    items = db.get_user_items(user_id)
    return len(items)


def _load_user_context(user_id: str):
    """Load style DNA, user prefs, and optional styling profile."""
    from api.models import StyleDNAModel
    style_dna_model = StyleDNAModel(db=db)
    style_dna = style_dna_model.get_style_dna(user_id)

    user_model = UserModel(db=db)
    user = user_model.get_user_by_id(user_id)
    user_preferences = user.get("preferences", {}) if user else {}

    user_profile = None
    if USE_STYLING_PROFILE:
        styling_data = load_styling_profile(user_id, db=db, user_model=user_model)
        if styling_data.get("has_profile"):
            user_profile = {
                "style_dials": styling_data.get("style_dials"),
                "color_palette": styling_data.get("color_palette"),
                "fit_preferences": styling_data.get("fit_preferences"),
            }

    return style_dna, user_preferences, user_profile


def _get_gap_report(user_id: str, style_dna, user_preferences) -> Dict[str, Any]:
    from methods.closet_analysis import ClosetGapAnalyzer
    analyzer = ClosetGapAnalyzer()
    return analyzer.analyze_closet_gaps(
        user_id=user_id,
        db=db,
        style_dna=style_dna,
        user_preferences=user_preferences,
    )


def _get_enriched_gaps(user_id: str, style_dna, user_preferences, user_profile) -> Dict[str, Any]:
    from methods.closet_analysis import ClosetGapAnalyzer
    from methods.wardrobe_integration import StrategicGapRecommender

    analyzer = ClosetGapAnalyzer()
    gap_report = analyzer.analyze_closet_gaps(
        user_id=user_id,
        db=db,
        style_dna=style_dna,
        user_preferences=user_preferences,
    )

    recommender = StrategicGapRecommender()
    return recommender.enrich_gaps_with_outfit_projections(
        gap_report=gap_report,
        user_id=user_id,
        db=db,
        user_profile=user_profile,
    )


def _get_enriched_gaps_cached(user_id: str, style_dna, user_preferences, user_profile) -> Dict[str, Any]:
    """Return enriched gaps from cache if available, otherwise compute and cache."""
    cache_key = f"mart_gaps:{user_id}"
    cached = gap_cache.get(cache_key)
    if cached is not None:
        logger.info(f"[Mart] Gap cache hit for user={user_id[:8]}")
        return cached
    result = _get_enriched_gaps(user_id, style_dna, user_preferences, user_profile)
    gap_cache.set(cache_key, result)
    return result


def _score_integration(hypothetical: Dict, user_id: str, user_profile) -> Dict[str, Any]:
    from methods.wardrobe_integration import IntegrationScorer

    candidate_item = {
        "item_id": "HYPOTHETICAL",
        "category": hypothetical.get("category", "top"),
        "color": hypothetical.get("color", "neutral"),
        "semantic_data": {
            "formality": hypothetical.get("formality", 5),
            "vibes": hypothetical.get("vibes", []),
            "tone": hypothetical.get("tone", "neutral"),
            "pattern": hypothetical.get("pattern", "solid"),
            "material": hypothetical.get("material", "cotton"),
            "base_type": hypothetical.get("baseType", hypothetical.get("category", "top")),
        },
    }

    scorer = IntegrationScorer()
    return scorer.score_item_integration(
        candidate_item=candidate_item,
        user_id=user_id,
        db=db,
        user_profile=user_profile,
        target_outfit_count=5,
    )


# ---------------------------------------------------------------------------
# Feed builders
# ---------------------------------------------------------------------------

def _search_products(query: str, max_results: int = 3, start: int = 0) -> List[Dict[str, Any]]:
    """Wrap search with error handling — never let SerpAPI crash the feed."""
    try:
        return search.search_products(query=query, max_results=max_results, start=start)
    except Exception as e:
        logger.warning(f"[Mart] SerpAPI search failed for '{query}': {e}")
        return []


def build_starter_feed(
    user_id: str,
    style_dna,
    user_preferences,
    max_per_essential: int = 3,
    page: int = 1,
) -> Dict[str, Any]:
    gap_report = _get_gap_report(user_id, style_dna, user_preferences)
    next_purchases = gap_report.get("nextPurchases", [])
    gender = gap_report.get("stats", {}).get("gender", "male")

    essentials = get_starter_essentials(next_purchases, gender=gender)

    # Pagination: alternate between product pages
    serp_offset = ((page - 1) % 2) * max_per_essential
    essential_offset = ((page - 1) // 2) * GAPS_PER_PAGE
    page_essentials = essentials[essential_offset:essential_offset + GAPS_PER_PAGE]

    has_more = (
        page < MAX_PAGE
        and (essential_offset + GAPS_PER_PAGE < len(essentials) or (page % 2) == 1)
    )

    items: List[Dict[str, Any]] = []

    # Parallelize SerpAPI calls
    search_results: Dict[int, List[Dict]] = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {
            pool.submit(_search_products, essential["query"], max_per_essential, serp_offset): idx
            for idx, essential in enumerate(page_essentials)
        }
        for future in as_completed(futures):
            idx = futures[future]
            search_results[idx] = future.result()

    for idx, essential in enumerate(page_essentials):
        products = search_results.get(idx, [])
        for product in products:
            product["gap_id"] = essential["label"].lower().replace(" ", "-")
            product["gap_title"] = essential["label"]
            product["gap_category"] = essential.get("hypothetical", {}).get("category", "")
            product["mode"] = "starter"
            product["integration_score"] = None
            product["outfit_unlock_count"] = None
            product["best_pairings"] = []
        items.extend(products)

    return {
        "mode": "starter",
        "item_count": len(items),
        "closet_size": gap_report.get("stats", {}).get("totalItems", 0),
        "items": items,
        "page": page,
        "has_more": has_more,
        "message": "Build your foundation — these essentials go with everything",
    }


def build_gap_feed(
    user_id: str,
    style_dna,
    user_preferences,
    user_profile,
    max_per_gap: int = 3,
    score_top_n: int = 2,
    page: int = 1,
) -> Dict[str, Any]:
    enriched = _get_enriched_gaps_cached(user_id, style_dna, user_preferences, user_profile)
    gaps = enriched.get("gaps", [])

    # Pagination: page 1 = gaps 0-7 offset 0, page 2 = gaps 0-7 offset 3,
    # page 3 = gaps 8-15 offset 0, page 4 = gaps 8-15 offset 3
    gap_offset = ((page - 1) // 2) * GAPS_PER_PAGE
    serp_offset = ((page - 1) % 2) * max_per_gap
    active_gaps = gaps[gap_offset:gap_offset + GAPS_PER_PAGE]

    has_more = (
        page < MAX_PAGE
        and (gap_offset + GAPS_PER_PAGE < len(gaps) or (page % 2) == 1)
    )

    items: List[Dict[str, Any]] = []

    # Parallelize SerpAPI calls — all queries fire concurrently
    gap_queries = [(gap, map_gap_to_query(gap)) for gap in active_gaps]
    search_results: Dict[int, List[Dict]] = {}

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(_search_products, query, max_per_gap, serp_offset): idx
            for idx, (gap, query) in enumerate(gap_queries)
        }
        for future in as_completed(futures):
            idx = futures[future]
            search_results[idx] = future.result()

    # Annotate products with gap metadata + integration scores
    for idx, (gap, query) in enumerate(gap_queries):
        products = search_results.get(idx, [])
        hypothetical = gap_to_hypothetical(gap)

        for i, product in enumerate(products):
            product["gap_id"] = gap.get("type", "unknown")
            product["gap_title"] = gap.get("description", "")[:60]
            product["gap_category"] = gap.get("category", "")
            product["gap_severity"] = gap.get("severity", "medium")
            product["outfit_unlock_count"] = gap.get("outfitUnlockCount", 0)
            product["mode"] = "gap"

            if i < score_top_n:
                try:
                    score_result = _score_integration(hypothetical, user_id, user_profile)
                    product["integration_score"] = score_result.get("integrationScore")
                    product["viable_outfits"] = score_result.get("viableOutfitCount")
                    product["verdict"] = score_result.get("verdict")
                    product["best_pairings"] = score_result.get("viableOutfits", [])[:3]
                except Exception as e:
                    logger.warning(f"[Mart] Integration scoring failed for gap {gap.get('type')}: {e}")
                    product["integration_score"] = None
                    product["best_pairings"] = []
            else:
                product["integration_score"] = None
                product["best_pairings"] = []

        items.extend(products)

    return {
        "mode": "gap",
        "item_count": len(items),
        "closet_size": enriched.get("stats", {}).get("totalItems", 0),
        "gap_count": len(gaps),
        "overall_score": enriched.get("overallScore", 0),
        "items": items,
        "page": page,
        "has_more": has_more,
        "message": f"Found {len(gaps)} gaps to strengthen your wardrobe",
    }


# ---------------------------------------------------------------------------
# Route handlers
# ---------------------------------------------------------------------------

@router.get("/feed")
async def get_feed(
    max_per_gap: int = Query(3, ge=1, le=10),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Main shopping feed. Auto-detects starter vs gap mode based on closet size.
    Starter mode (< 20 items): essential wardrobe foundations.
    Gap mode (>= 20 items): products to fill identified wardrobe gaps.

    Pagination: page 1-2 = first gap set with different products,
    page 3-4 = next gap set. Capped at page 4.
    """
    try:
        user_id = current_user["user_id"]
        count = _get_closet_count(user_id)
        mode = "gap" if count >= MODE_THRESHOLD else "starter"

        logger.info(f"[Mart] Feed request - user={user_id[:8]}, mode={mode}, closet={count}, page={page}")

        style_dna, user_preferences, user_profile = _load_user_context(user_id)

        if mode == "starter":
            result = await asyncio.to_thread(
                build_starter_feed, user_id, style_dna, user_preferences,
                max_per_essential=max_per_gap, page=page
            )
        else:
            result = await asyncio.to_thread(
                build_gap_feed, user_id, style_dna, user_preferences, user_profile,
                max_per_gap=max_per_gap, page=page
            )

        return {"success": True, "data": result}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Mart] Feed failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load mart feed",
            headers={"X-Error-Code": "MART_FEED_FAILED"},
        )


@router.get("/feed/item/{product_id}")
async def get_feed_item(
    product_id: str,
    gap_type: str = Query("", description="Gap type from feed item"),
    gap_category: str = Query("", description="Gap category from feed item"),
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get full integration scoring for a feed item.
    The frontend already has all product data from the feed — this endpoint
    only computes the detailed scoring based on the gap info.
    """
    try:
        user_id = current_user["user_id"]

        style_dna, user_preferences, user_profile = _load_user_context(user_id)

        # Build a minimal gap dict from the query params for hypothetical generation
        gap = {"type": gap_type, "category": gap_category, "recommendations": []}

        # If we have gap_type/category, try to find the real gap for richer data
        if gap_type or gap_category:
            try:
                enriched = _get_enriched_gaps_cached(user_id, style_dna, user_preferences, user_profile)
                for g in enriched.get("gaps", []):
                    if g.get("type") == gap_type or g.get("category") == gap_category:
                        gap = g
                        break
            except Exception as e:
                logger.warning(f"[Mart] Could not load enriched gaps for detail: {e}")

        hypothetical = gap_to_hypothetical(gap)
        score_result = _score_integration(hypothetical, user_id, user_profile)

        return {
            "success": True,
            "data": {
                "product_id": product_id,
                "integration_score": score_result.get("integrationScore"),
                "viable_outfits": score_result.get("viableOutfitCount"),
                "verdict": score_result.get("verdict"),
                "best_pairings": score_result.get("viableOutfits", []),
                "confidence": score_result.get("confidence", "medium"),
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Mart] Item detail failed for {product_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load item details",
            headers={"X-Error-Code": "MART_ITEM_DETAIL_FAILED"},
        )


# ---------------------------------------------------------------------------
# Bookmark endpoints
# ---------------------------------------------------------------------------

class BookmarkRequest(BaseModel):
    product_id: str
    product_data: Dict[str, Any]


@router.post("/bookmarks")
async def add_bookmark(
    body: BookmarkRequest,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Save a product to bookmarks. Capped at 200 per user."""
    user_id = current_user["user_id"]
    ok = db.add_mart_bookmark(user_id, body.product_id, body.product_data)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Bookmark limit reached (200)",
            headers={"X-Error-Code": "BOOKMARK_LIMIT"},
        )
    return {"success": True}


@router.delete("/bookmarks/{product_id}")
async def remove_bookmark(
    product_id: str,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Remove a bookmark."""
    user_id = current_user["user_id"]
    db.remove_mart_bookmark(user_id, product_id)
    return {"success": True}


@router.get("/bookmarks")
async def get_bookmarks(
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get user's bookmarked products."""
    user_id = current_user["user_id"]
    bookmarks = db.get_mart_bookmarks(user_id)
    return {
        "success": True,
        "data": {
            "bookmarks": [
                {**b["product_data"], "bookmarked_at": b["created_at"].isoformat() if b.get("created_at") else None}
                for b in bookmarks
            ],
            "count": len(bookmarks),
        },
    }


@router.get("/bookmarks/ids")
async def get_bookmark_ids(
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get just the bookmarked product IDs (lightweight, for UI state)."""
    user_id = current_user["user_id"]
    ids = db.get_mart_bookmark_ids(user_id)
    return {"success": True, "data": ids}


# ---------------------------------------------------------------------------
# Analytics events
# ---------------------------------------------------------------------------

VALID_EVENT_TYPES = {
    'impression', 'card_click', 'modal_close',
    'like', 'unlike', 'buy_click',
}
MAX_BATCH_SIZE = 50


class MartEvent(BaseModel):
    event_type: str
    product_id: str
    gap_id: str | None = None
    metadata: Dict[str, Any] = {}
    timestamp: str | None = None


class MartEventsRequest(BaseModel):
    events: List[MartEvent]


@router.post("/events")
async def log_mart_events(
    body: MartEventsRequest,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Batch-log analytics events. Always returns 200 — analytics must never break the client."""
    user_id = current_user["user_id"]

    valid_events = [
        e.dict() for e in body.events[:MAX_BATCH_SIZE]
        if e.event_type in VALID_EVENT_TYPES and e.product_id
    ]

    if not valid_events:
        return {"success": True, "data": {"inserted": 0}}

    try:
        count = db.insert_mart_events(user_id, valid_events)
        return {"success": True, "data": {"inserted": count}}
    except Exception as e:
        logger.error(f"[Mart] Analytics insert failed for user={user_id[:8]}: {e}")
        return {"success": True, "data": {"inserted": 0}}
