"""
Mira Mart routes — the shopping surface.

The live feed (GET /mart/feed) runs entirely through the shared harness engine via
the Mart factory (services/mart/mart_factory + app_feed). This module also hosts
bookmarks, favorite brands, analytics events, and the image proxy. The retired inline
starter/gap search builders have been removed.
"""

import asyncio
import hashlib
import logging
import sys
import time
import uuid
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

# Bound as a MODULE (not `from … import build_mart_for_user`) so the name resolves at call
# time — keeps the factory patchable in tests and avoids a stale binding.
from services.mart import mart_factory
from services.mart.app_feed import build_app_feed_response
from services.mart.search_service import SearchService
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mart", tags=["Mart"])

# Initialize services
db = ClosetDatabase()
search = SearchService()

# Image proxy cache directory
IMAGE_CACHE_DIR = Path(__file__).parent.parent.parent / "data" / "mart_image_cache"
IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
IMAGE_CACHE_TTL = 7 * 24 * 3600  # 7 days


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


async def _build_drop_in_background(user_id: str, state: dict[str, Any] | None) -> None:
    """Build the user's first drop and persist it. Never raises into the event loop."""
    try:
        mart = await asyncio.to_thread(mart_factory.build_mart_for_user, user_id, db=db, state=state)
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
            mart = await asyncio.to_thread(mart_factory.build_mart_for_user, user_id, db=db, state=state)
            await mart.ensure_feed()
            logger.info(f"[Mart] Feed request - user={user_id[:8]}, stored_drop=True")
            return {"success": True, "data": build_app_feed_response(mart.feed, closet_size=closet_size)}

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
