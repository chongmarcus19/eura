"""
Mira Mart routes — shopping feed for wardrobe gaps.

Provides a two-mode product feed (starter / gap) using SerpAPI for
product search and the existing closet analysis + integration scoring
services for personalized recommendations.
"""

import asyncio
import hashlib
import logging
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests as http_requests
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from api.auth import get_current_user
from api.models import UserModel
from methods.generation import USE_STYLING_PROFILE

# Bound as a MODULE (not `from … import build_mart_for_user`) so the name resolves at call
# time — keeps the factory patchable in tests and avoids a stale binding.
from services.mart import mart_factory
from services.mart.app_feed import build_app_feed_response
from services.mart.gap_mapper import gap_to_hypothetical, get_starter_essentials, map_gap_to_query
from services.mart.search_service import SearchService
from services.storage.closet_db import ClosetDatabase
from services.styling_profile import load_styling_profile
from utils.cache import LRUCacheTTL

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mart", tags=["Mart"])

# Initialize services
db = ClosetDatabase()
search = SearchService()

MODE_THRESHOLD = 20
GAPS_PER_PAGE = 8
MAX_PAGE = 4  # Cap at 4 pages — SerpAPI quality degrades after offset ~10-15

# Image proxy cache directory
IMAGE_CACHE_DIR = Path(__file__).parent.parent.parent / "data" / "mart_image_cache"
IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
IMAGE_CACHE_TTL = 7 * 24 * 3600  # 7 days

# Gap cache — avoids re-running expensive LLM-based gap analysis on every page
gap_cache = LRUCacheTTL(max_items=200, ttl_seconds=3600)


# ---------------------------------------------------------------------------
# Internal helpers — call existing service classes directly
# ---------------------------------------------------------------------------


def _get_closet_count(user_id: str) -> int:
    return db.count_active_items(user_id)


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


def _get_gap_report(user_id: str, style_dna, user_preferences) -> dict[str, Any]:
    from methods.closet_analysis import ClosetGapAnalyzer

    analyzer = ClosetGapAnalyzer()
    return analyzer.analyze_closet_gaps(
        user_id=user_id,
        db=db,
        style_dna=style_dna,
        user_preferences=user_preferences,
    )


def _get_enriched_gaps(user_id: str, style_dna, user_preferences, user_profile) -> dict[str, Any]:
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


def _get_enriched_gaps_cached(user_id: str, style_dna, user_preferences, user_profile) -> dict[str, Any]:
    """Return enriched gaps from cache if available, otherwise compute and cache.

    Cache key includes the closet version so adding/removing items auto-invalidates.
    """
    from utils.cache import get_closet_version

    closet_ver = get_closet_version(user_id)
    cache_key = f"mart_gaps:{user_id}:v{closet_ver}"
    cached = gap_cache.get(cache_key)
    if cached is not None:
        logger.info(f"[Mart] Gap cache hit for user={user_id[:8]} closet_v={closet_ver}")
        return cached
    result = _get_enriched_gaps(user_id, style_dna, user_preferences, user_profile)
    # Re-check version — if closet changed during computation, don't cache stale result
    post_ver = get_closet_version(user_id)
    if post_ver == closet_ver:
        gap_cache.set(cache_key, result)
    else:
        logger.info(
            f"[Mart] Closet version changed during gap analysis ({closet_ver} → {post_ver}), skipping cache store"
        )
    return result


def _score_integration(hypothetical: dict, user_id: str, user_profile) -> dict[str, Any]:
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


def _search_products(
    query: str, max_results: int = 3, start: int = 0, brands: list[str] = None
) -> list[dict[str, Any]]:
    """Wrap search with error handling — never let SerpAPI crash the feed."""
    try:
        return search.search_products(query=query, brands=brands, max_results=max_results, start=start)
    except Exception as e:
        logger.warning(f"[Mart] SerpAPI search failed for '{query}': {e}")
        return []


def build_starter_feed(
    user_id: str,
    style_dna,
    user_preferences,
    max_per_essential: int = 3,
    page: int = 1,
    favorite_brands: list[str] = None,
) -> dict[str, Any]:
    gap_report = _get_gap_report(user_id, style_dna, user_preferences)
    next_purchases = gap_report.get("nextPurchases", [])
    gender = gap_report.get("stats", {}).get("gender", "male")

    essentials = get_starter_essentials(next_purchases, gender=gender)

    # Pagination: alternate between product pages
    serp_offset = ((page - 1) % 2) * max_per_essential
    essential_offset = ((page - 1) // 2) * GAPS_PER_PAGE
    page_essentials = essentials[essential_offset : essential_offset + GAPS_PER_PAGE]

    has_more = page < MAX_PAGE and (essential_offset + GAPS_PER_PAGE < len(essentials) or (page % 2) == 1)

    items: list[dict[str, Any]] = []

    # Parallelize SerpAPI calls
    search_results: dict[int, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {
            pool.submit(_search_products, essential["query"], max_per_essential, serp_offset, favorite_brands): idx
            for idx, essential in enumerate(page_essentials)
        }
        for future in as_completed(futures):
            idx = futures[future]
            search_results[idx] = future.result()

    fav_lower = {b.lower() for b in (favorite_brands or [])}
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
            product["is_favorite_brand"] = (product.get("brand") or "").lower() in fav_lower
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
    favorite_brands: list[str] = None,
) -> dict[str, Any]:
    enriched = _get_enriched_gaps_cached(user_id, style_dna, user_preferences, user_profile)
    gaps = enriched.get("gaps", [])

    # Pagination: page 1 = gaps 0-7 offset 0, page 2 = gaps 0-7 offset 3,
    # page 3 = gaps 8-15 offset 0, page 4 = gaps 8-15 offset 3
    gap_offset = ((page - 1) // 2) * GAPS_PER_PAGE
    serp_offset = ((page - 1) % 2) * max_per_gap
    active_gaps = gaps[gap_offset : gap_offset + GAPS_PER_PAGE]

    has_more = page < MAX_PAGE and (gap_offset + GAPS_PER_PAGE < len(gaps) or (page % 2) == 1)

    items: list[dict[str, Any]] = []

    # Parallelize SerpAPI calls — all queries fire concurrently
    gap_queries = [(gap, map_gap_to_query(gap)) for gap in active_gaps]
    search_results: dict[int, list[dict]] = {}

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(_search_products, query, max_per_gap, serp_offset, favorite_brands): idx
            for idx, (gap, query) in enumerate(gap_queries)
        }
        for future in as_completed(futures):
            idx = futures[future]
            search_results[idx] = future.result()

    # Parallelize integration scoring across gaps
    fav_lower = {b.lower() for b in (favorite_brands or [])}

    # Fire all integration scoring calls concurrently
    score_results: dict[int, dict] = {}
    gaps_needing_scores = [
        (idx, gap) for idx, (gap, query) in enumerate(gap_queries) if search_results.get(idx) and score_top_n > 0
    ]
    if gaps_needing_scores:
        with ThreadPoolExecutor(max_workers=8) as pool:
            score_futures = {
                pool.submit(_score_integration, gap_to_hypothetical(gap), user_id, user_profile): idx
                for idx, gap in gaps_needing_scores
            }
            for future in as_completed(score_futures):
                idx = score_futures[future]
                try:
                    score_results[idx] = future.result()
                except Exception as e:
                    gap_type = gap_queries[idx][0].get("type", "unknown")
                    logger.warning(f"[Mart] Integration scoring failed for gap {gap_type}: {e}")

    # Annotate products with gap metadata + integration scores
    for idx, (gap, query) in enumerate(gap_queries):
        products = search_results.get(idx, [])
        gap_score_result = score_results.get(idx)

        for i, product in enumerate(products):
            product["gap_id"] = gap.get("type", "unknown")
            product["gap_title"] = gap.get("description", "")[:60]
            product["gap_category"] = gap.get("category", "")
            product["gap_severity"] = gap.get("severity", "medium")
            product["outfit_unlock_count"] = gap.get("outfitUnlockCount", 0)
            product["mode"] = "gap"
            product["is_favorite_brand"] = (product.get("brand") or "").lower() in fav_lower

            if i < score_top_n and gap_score_result is not None:
                product["integration_score"] = gap_score_result.get("integrationScore")
                product["viable_outfits"] = gap_score_result.get("viableOutfitCount")
                product["verdict"] = gap_score_result.get("verdict")
                product["best_pairings"] = gap_score_result.get("viableOutfits", [])[:3]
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


# In-flight first builds, keyed by user_id. A drop build takes ~50s (need-gen LLM + a
# concurrent SerpAPI sweep + judge), so it runs OFF the request path (below). This guard makes
# a build idempotent per user: repeated opens / double-taps while one is running do NOT kick
# off a second build (which would double the SerpAPI+LLM spend and race the mart_state write).
# In-memory + single-process, exactly like the auth rate limiter — Railway runs one worker. A
# restart mid-build just means the next open starts a fresh one (the drop is only persisted on
# success), so the guard failing open is safe.
_BUILDS_IN_FLIGHT: dict[str, asyncio.Task] = {}


def _favorite_brand_names(user_id: str) -> list[str]:
    """The user's favorite brands — a soft lean on the next drop + the is_favorite_brand badge.
    Never let a favorites read break the feed."""
    try:
        return db.get_favorite_brand_names(user_id) or []
    except Exception as e:  # noqa: BLE001 — favorites are decoration, not a dependency
        logger.warning(f"[Mart] favorite brands read failed for user={user_id[:8]}: {e}")
        return []


async def _build_drop_in_background(user_id: str, state: dict[str, Any] | None) -> None:
    """Build the user's first drop and persist it. Never raises into the event loop."""
    try:
        favs = await asyncio.to_thread(_favorite_brand_names, user_id)
        mart = await asyncio.to_thread(
            mart_factory.build_mart_for_user, user_id, db=db, state=state, favorite_brands=favs
        )
        await mart.ensure_feed()
        await asyncio.to_thread(db.save_mart_state, user_id, mart.snapshot()["ledger"])
        logger.info(f"[Mart] Drop built + persisted for user={user_id[:8]}")
    except Exception as e:
        # Leave mart_state untouched so the next open retries cleanly.
        logger.error(f"[Mart] Background drop build failed for user={user_id[:8]}: {e}", exc_info=True)
    finally:
        _BUILDS_IN_FLIGHT.pop(user_id, None)


@router.get("/feed")
async def get_feed(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """The Mart feed — the harness engine's proactive drop for the real user (Slice 1a).

    This is now ONE window into the shared engine (services/mart/harness/) via the shared Mart
    factory — the same engine the mart_mcp tools drive — replacing the retired inline
    gap/starter search builders. Taste-first: works with ZERO closet signal (closet is optional
    enrichment, never a gate).

    Cadence = a STABLE DROP (CD #207 P0-B): build ONCE, persist it in users.mart_state, and
    serve the stored drop instantly on every open after. It never rebuilds per open (CD #294:
    that burns cost and advances the no-repeat window before the user acts).

    The first build runs in the BACKGROUND (plan §4.1a): it measures ~50s — well past the iOS
    client's 60s timeout budget — so blocking the open on it would fail every new user's first
    visit. Instead the first open returns immediately with `building: true` and an empty drop;
    the client shows a loading state and re-fetches until the drop lands. Explicit regen /
    feedback = Slice 2. Query params are ignored (pagination retired — one drop, no pages).
    """
    user_id = current_user["user_id"]
    try:
        # Load the persisted drop (Option A, users.mart_state). Absent/feedless -> needs a build.
        state = await asyncio.to_thread(db.get_mart_state, user_id)
        has_drop = isinstance(state, dict) and bool(state.get("feed"))
        closet_size = await asyncio.to_thread(db.count_active_items, user_id)

        if has_drop:
            # Serve the STORED drop. Hydrating + ensure_feed() returns it as-is (no rebuild),
            # and we deliberately do not re-persist (no redundant write, window doesn't advance).
            # Favorites badge the CURRENT drop live; they only re-shape the NEXT one.
            favs = await asyncio.to_thread(_favorite_brand_names, user_id)
            mart = await asyncio.to_thread(
                mart_factory.build_mart_for_user, user_id, db=db, state=state, favorite_brands=favs
            )
            await mart.ensure_feed()
            logger.info(f"[Mart] Feed request - user={user_id[:8]}, stored_drop=True")
            return {
                "success": True,
                "data": build_app_feed_response(mart.feed, closet_size=closet_size, favorite_brands=set(favs)),
            }

        # No drop yet: kick off ONE background build and tell the client we're building.
        if user_id not in _BUILDS_IN_FLIGHT:
            task = asyncio.create_task(_build_drop_in_background(user_id, state))
            _BUILDS_IN_FLIGHT[user_id] = task  # hold a ref so the task isn't GC'd mid-flight
        building = True
        logger.info(f"[Mart] Feed request - user={user_id[:8]}, stored_drop=False, building=True")
        return {
            "success": True,
            "data": build_app_feed_response(None, closet_size=closet_size, building=building),
        }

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
) -> dict[str, Any]:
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
    product_data: dict[str, Any]


@router.post("/bookmarks")
async def add_bookmark(
    body: BookmarkRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Save a product to bookmarks. Capped at 200 per user."""
    user_id = current_user["user_id"]
    ok = db.add_mart_bookmark(user_id, body.product_id, body.product_data)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Bookmark limit reached (200)",
            headers={"X-Error-Code": "BOOKMARK_LIMIT"},
        )
    return {"success": True, "data": None, "error": None}


@router.delete("/bookmarks/{product_id}")
async def remove_bookmark(
    product_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Remove a bookmark."""
    user_id = current_user["user_id"]
    db.remove_mart_bookmark(user_id, product_id)
    return {"success": True, "data": None, "error": None}


@router.get("/bookmarks")
async def get_bookmarks(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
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
) -> dict[str, Any]:
    """Get just the bookmarked product IDs (lightweight, for UI state)."""
    user_id = current_user["user_id"]
    ids = db.get_mart_bookmark_ids(user_id)
    return {"success": True, "data": ids}


# ---------------------------------------------------------------------------
# Favorite brands
# ---------------------------------------------------------------------------


def _validate_uuid(value: str) -> str:
    """Validate a string is a valid UUID, raise 400 if not."""
    try:
        uuid.UUID(value)
        return value
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid brand_id format",
        )


class FavoriteBrandRequest(BaseModel):
    brand_id: str


@router.get("/brands")
async def search_brands(
    q: str = Query("", min_length=0, max_length=100),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Search the shared brand catalog. Returns brands with is_favorite flag."""
    user_id = current_user["user_id"]
    if not q.strip():
        # No query — return all brands (capped at 50)
        brands = db.search_brands("", user_id=user_id, limit=50)
    else:
        brands = db.search_brands(q.strip(), user_id=user_id, limit=20)
    return {"success": True, "data": brands}


@router.get("/brands/favorites")
async def get_favorite_brands(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Get user's favorite brands."""
    user_id = current_user["user_id"]
    brands = db.get_favorite_brands(user_id)
    return {"success": True, "data": brands}


@router.post("/brands/favorites")
async def add_favorite_brand(
    body: FavoriteBrandRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Add a brand to user's favorites. Max 20."""
    user_id = current_user["user_id"]
    _validate_uuid(body.brand_id)
    try:
        added = db.add_favorite_brand(user_id, body.brand_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Brand not found",
        )
    if not added:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Favorite brands limit reached (max 20)",
            headers={"X-Error-Code": "BRAND_LIMIT_REACHED"},
        )
    return {"success": True, "data": None}


@router.delete("/brands/favorites/{brand_id}")
async def remove_favorite_brand(
    brand_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Remove a brand from user's favorites."""
    user_id = current_user["user_id"]
    _validate_uuid(brand_id)
    db.remove_favorite_brand(user_id, brand_id)
    return {"success": True, "data": None}


# ---------------------------------------------------------------------------
# Analytics events
# ---------------------------------------------------------------------------

VALID_EVENT_TYPES = {
    "impression",
    "card_click",
    "modal_close",
    "like",
    "unlike",
    "buy_click",
}
MAX_BATCH_SIZE = 50


class MartEvent(BaseModel):
    event_type: str
    product_id: str
    gap_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: str | None = None


class MartEventsRequest(BaseModel):
    events: list[MartEvent]


@router.post("/events")
async def log_mart_events(
    body: MartEventsRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Batch-log analytics events. Always returns 200 — analytics must never break the client."""
    user_id = current_user["user_id"]

    valid_events = [
        e.dict() for e in body.events[:MAX_BATCH_SIZE] if e.event_type in VALID_EVENT_TYPES and e.product_id
    ]

    if not valid_events:
        return {"success": True, "data": {"inserted": 0}}

    try:
        count = db.insert_mart_events(user_id, valid_events)
        return {"success": True, "data": {"inserted": count}}
    except Exception as e:
        logger.error(f"[Mart] Analytics insert failed for user={user_id[:8]}: {e}")
        return {"success": True, "data": {"inserted": 0}}


# ---------------------------------------------------------------------------
# Image proxy — cache SerpAPI thumbnails to guarantee availability
# ---------------------------------------------------------------------------

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_CACHE_FILES = 5000
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def _url_to_cache_key(url: str) -> str:
    """Deterministic filename from URL."""
    return hashlib.sha256(url.encode()).hexdigest()


def _is_safe_url(url: str) -> bool:
    """Block SSRF: reject private IPs, cloud metadata, and non-HTTP schemes."""
    import ipaddress
    import socket
    from urllib.parse import urlparse

    try:
        parsed = urlparse(url)
    except Exception:
        return False

    if parsed.scheme not in ("http", "https"):
        return False

    hostname = parsed.hostname
    if not hostname:
        return False

    if hostname in {"169.254.169.254", "metadata.google.internal", "100.100.100.200"}:
        return False

    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_UNSPEC):
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except (socket.gaierror, ValueError):
        return False

    return True


def _evict_stale_cache() -> None:
    """Remove expired cache files and enforce max file count."""
    try:
        now = time.time()
        for f in IMAGE_CACHE_DIR.iterdir():
            if f.name.endswith(".meta"):
                continue
            if now - f.stat().st_mtime > IMAGE_CACHE_TTL:
                f.unlink(missing_ok=True)
                (IMAGE_CACHE_DIR / f"{f.name}.meta").unlink(missing_ok=True)

        data_files = sorted(
            [f for f in IMAGE_CACHE_DIR.iterdir() if not f.name.endswith(".meta")],
            key=lambda f: f.stat().st_mtime,
        )
        while len(data_files) > MAX_CACHE_FILES:
            oldest = data_files.pop(0)
            oldest.unlink(missing_ok=True)
            (IMAGE_CACHE_DIR / f"{oldest.name}.meta").unlink(missing_ok=True)
    except Exception as e:
        logger.warning(f"[Mart] Cache eviction error: {e}")


@router.get("/image-proxy")
async def image_proxy(
    url: str = Query(..., description="Original image URL to proxy"),
    current_user: dict = Depends(get_current_user),
):
    """
    Proxy and cache external product images (SerpAPI thumbnails).
    Downloads once, serves from disk cache for 7 days.
    Returns the image bytes with correct content type.
    """
    if not url:
        raise HTTPException(status_code=400, detail="Missing url parameter")

    if not _is_safe_url(url):
        raise HTTPException(status_code=400, detail="URL not allowed")

    cache_key = _url_to_cache_key(url)
    cache_path = IMAGE_CACHE_DIR / cache_key
    meta_path = IMAGE_CACHE_DIR / f"{cache_key}.meta"

    # Serve from cache if fresh (file IO off event loop)
    def _read_cache():
        if cache_path.exists() and meta_path.exists():
            age = time.time() - cache_path.stat().st_mtime
            if age < IMAGE_CACHE_TTL:
                ct = meta_path.read_text().strip() or "image/jpeg"
                return cache_path.read_bytes(), ct
        return None, None

    cached_bytes, cached_ct = await asyncio.to_thread(_read_cache)
    if cached_bytes is not None:
        return Response(
            content=cached_bytes,
            media_type=cached_ct,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # Download with streaming size limit (already off event loop)
    try:

        def _download():
            with http_requests.get(
                url,
                timeout=8,
                stream=True,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; MiraBot/1.0)",
                },
            ) as resp:
                if resp.status_code != 200:
                    return None, None, "upstream_error"

                ct = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
                if ct not in ALLOWED_CONTENT_TYPES:
                    return None, None, "bad_type"

                chunks = []
                total = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    total += len(chunk)
                    if total > MAX_IMAGE_BYTES:
                        return None, None, "too_large"
                    chunks.append(chunk)
                return b"".join(chunks), ct, "ok"

        image_bytes, content_type, dl_status = await asyncio.to_thread(_download)

        if dl_status == "bad_type":
            raise HTTPException(status_code=400, detail="Not an image")
        if dl_status == "too_large":
            raise HTTPException(status_code=413, detail="Image too large")
        if image_bytes is None:
            raise HTTPException(status_code=502, detail="Upstream image unavailable")

        # Atomic cache write off event loop (tmp → rename to avoid partial reads)
        def _write_cache():
            tmp = cache_path.with_suffix(".tmp")
            tmp.write_bytes(image_bytes)
            tmp.rename(cache_path)
            meta_path.write_text(content_type)

        await asyncio.to_thread(_write_cache)

        # Periodic cache eviction (~1% of requests, non-blocking)
        import random

        if random.random() < 0.01:
            asyncio.get_event_loop().run_in_executor(None, _evict_stale_cache)

        return Response(
            content=image_bytes,
            media_type=content_type,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"[Mart] Image proxy failed for {url[:80]}: {e}")
        raise HTTPException(status_code=502, detail="Failed to fetch image")
