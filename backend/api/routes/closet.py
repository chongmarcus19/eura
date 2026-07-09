"""
Closet management routes for Mira API.
Handles CRUD operations for clothing items and image analysis.
"""

import asyncio
import base64
import io
import logging
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel

_TAG_PATTERN = re.compile(r"^[a-z0-9 \-]{1,32}$")

# Magic byte prefixes for image format validation (Content-Type is client-spoofable)
_IMAGE_MAGIC = (
    b"\xff\xd8\xff",  # JPEG
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"GIF87a",  # GIF87a
    b"GIF89a",  # GIF89a
)

# HEIC/HEIF ftyp subtypes (must appear at offset 8 after 'ftyp' box at offset 4)
_HEIF_FTYPES = {b"heic", b"heix", b"hevc", b"hevx", b"mif1"}


MAX_IMAGE_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MIN_IMAGE_DIMENSION = 100  # px
MAX_IMAGE_DIMENSION = 8000  # px


def _validate_image_bytes(data: bytes) -> bool:
    """Validate image data by checking magic bytes, not just Content-Type."""
    for sig in _IMAGE_MAGIC:
        if data[: len(sig)] == sig:
            return True
    # WebP: must be RIFF....WEBP (not just any RIFF container)
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    # HEIC/HEIF: ftyp box at offset 4, subtype at offset 8
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in _HEIF_FTYPES:
        return True
    return False


def _validate_image_size_and_dimensions(data: bytes) -> None:
    """Validate file size (<=10 MB) and pixel dimensions (100-8000px).

    Raises HTTPException 413 for oversized files, 422 for bad dimensions.
    """
    if len(data) > MAX_IMAGE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Image exceeds maximum size of {MAX_IMAGE_UPLOAD_BYTES // (1024 * 1024)} MB",
            headers={"X-Error-Code": "IMAGE_TOO_LARGE"},
        )

    try:
        import io

        from PIL import Image as PILImage

        img = PILImage.open(io.BytesIO(data))
        w, h = img.size
    except Exception:
        # If PIL cannot open it, let downstream processing handle the error
        return

    if w < MIN_IMAGE_DIMENSION or h < MIN_IMAGE_DIMENSION:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Image too small ({w}x{h}). Minimum dimensions are {MIN_IMAGE_DIMENSION}x{MIN_IMAGE_DIMENSION} pixels.",
            headers={"X-Error-Code": "IMAGE_TOO_SMALL"},
        )
    if w > MAX_IMAGE_DIMENSION or h > MAX_IMAGE_DIMENSION:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Image too large ({w}x{h}). Maximum dimensions are {MAX_IMAGE_DIMENSION}x{MAX_IMAGE_DIMENSION} pixels.",
            headers={"X-Error-Code": "IMAGE_DIMENSIONS_TOO_LARGE"},
        )


# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from api.auth import get_current_user
from api.schemas import (
    ApiResponse,
    CreateClothingItemRequest,
    UpdateClothingItemRequest,
    UpdateLifecycleStateRequest,
    WearItemRequest,
)
from services.clothing_taxonomy import classify_clothing_item, derive_layer_position
from services.computer_vision import generate_image_embedding, generate_text_embedding
from services.llm import OpenAIClient
from services.storage.closet_db import ClosetDatabase
from utils.cache import bump_closet_version

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/closet", tags=["Closet Management"])

# Initialize services
db = ClosetDatabase()

# Public base URL for image URLs (avoids http:// behind TLS-terminating proxies)
_PUBLIC_BASE_URL = os.getenv("PUBLIC_API_URL", "").rstrip("/")


def get_available_transitions(current_state: str) -> list[dict]:
    """Get valid transitions from current lifecycle state."""
    transitions = {
        "ACTIVE": [
            {"state": "ARCHIVED", "label": "Archive", "description": "Move out of rotation"},
            {"state": "OFFBOARDING", "label": "Get rid of", "description": "Mark for removal"},
        ],
        "ARCHIVED": [
            {"state": "ACTIVE", "label": "Unarchive", "description": "Put back in rotation"},
            {"state": "OFFBOARDING", "label": "Get rid of", "description": "Mark for removal"},
        ],
        "OFFBOARDING": [
            {"state": "ARCHIVED", "label": "Keep it", "description": "Move to archive instead"},
            {"state": "REMOVED", "label": "Confirm removal", "description": "Remove from closet"},
        ],
        "REMOVED": [],  # No transitions available from REMOVED state
    }
    return transitions.get(current_state, [])


def item_to_response(item: dict, base_url: str = "") -> dict:
    """Convert database item to API response format."""
    semantic_data = item.get("semantic_data", {}) or {}

    # Map lifecycle state to user-friendly labels
    lifecycle_labels = {
        "ACTIVE": "In rotation",
        "ARCHIVED": "Out of rotation",
        "OFFBOARDING": "Getting rid of",
        "REMOVED": "No longer owned",
    }

    # Map internal category to frontend category
    category_mapping = {
        "top": "Tops",
        "pants": "Bottoms",
        "dress": "Dresses",
        "outerwear": "Outerwear",
        "shoes": "Shoes",
        "accessories": "Accessories",
        "skirt": "Bottoms",
        "shorts": "Bottoms",
    }

    category = item.get("category", "Unknown")
    mapped_category = category_mapping.get(category.lower(), category)

    return {
        "id": str(item["item_id"]),
        "userId": str(item["user_id"]),
        "name": item.get("name")
        or semantic_data.get("display_name")
        or semantic_data.get("description", f"{item.get('color', '')} {category}".strip()),
        "category": mapped_category,
        "subcategory": item.get("subcategory") or semantic_data.get("type", ""),
        "color": item.get("color") or semantic_data.get("primary_color", ""),
        "secondaryColor": semantic_data.get("secondary_color"),
        "pattern": semantic_data.get("pattern"),
        "brand": item.get("brand") or semantic_data.get("brand"),
        "size": item.get("size"),
        "material": item.get("material") or semantic_data.get("material"),
        "occasions": semantic_data.get("occasions", [])
        if isinstance(semantic_data.get("occasions"), list)
        else [semantic_data.get("occasion", "")]
        if semantic_data.get("occasion")
        else [],
        "seasons": [item.get("season")] if item.get("season") else semantic_data.get("seasons", []),
        "imageUrl": item.get("display_image_url")
        or f"{base_url}/closet/items/{item['item_id']}/image?v={int(item['updated_at'].timestamp()) if item.get('updated_at') else 0}",
        "thumbnailUrl": item.get("display_image_url") or f"{base_url}/closet/items/{item['item_id']}/thumbnail",
        "purchaseDate": str(item["purchase_date"]) if item.get("purchase_date") else None,
        "purchasePrice": float(item["purchase_price"]) if item.get("purchase_price") else None,
        "notes": item.get("notes"),
        "wearCount": item.get("wear_count", 0) or 0,
        "lastWornDate": str(item["last_worn_date"]) if item.get("last_worn_date") else None,
        "isFavorite": item.get("is_favorite", False) or False,
        "tags": item.get("tags") or semantic_data.get("tags", []) or [],
        "createdAt": item["created_at"].isoformat()
        if item.get("created_at")
        else datetime.now(timezone.utc).isoformat(),
        "updatedAt": item["updated_at"].isoformat()
        if item.get("updated_at")
        else datetime.now(timezone.utc).isoformat(),
        # Lifecycle fields
        "lifecycleState": lifecycle_labels.get(item.get("lifecycle_state"), "In rotation"),
        "stateUpdatedAt": item["state_updated_at"].isoformat() if item.get("state_updated_at") else None,
        "removedAt": item["removed_at"].isoformat() if item.get("removed_at") else None,
        "availableTransitions": get_available_transitions(item.get("lifecycle_state", "ACTIVE")),
    }


@router.get("/items", response_model=ApiResponse)
async def get_items(
    request: Request,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    category: str | None = None,
    subcategory: str | None = None,
    color: str | None = None,
    brand: str | None = None,
    occasion: str | None = None,
    season: str | None = None,
    is_favorite: bool | None = Query(None, alias="isFavorite"),
    search: str | None = None,
    tags: str | None = Query(None, description="Comma-separated tags to filter by"),
    sort_by: str = Query("createdAt", alias="sortBy"),
    sort_order: str = Query("desc", alias="sortOrder"),
    include_all_states: bool = Query(False, alias="includeAllStates"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get paginated list of closet items with optional filtering.

    Supports filtering by category, color, brand, occasion, season,
    tags, and favorites. Text search available across name, brand, and notes.

    By default, excludes REMOVED items. Use includeAllStates=true to see all lifecycle states.
    """
    # Map frontend category to internal category
    category_mapping = {
        "Tops": "top",
        "Bottoms": "pants",
        "Dresses": "dress",
        "Outerwear": "outerwear",
        "Shoes": "shoes",
        "Accessories": "accessories",
    }

    internal_category = category_mapping.get(category) if category else None

    # Determine lifecycle states to include
    lifecycle_states = None  # Default: ACTIVE, ARCHIVED, OFFBOARDING (excludes REMOVED)
    if include_all_states:
        lifecycle_states = ["ACTIVE", "ARCHIVED", "OFFBOARDING", "REMOVED"]

    # Get items from database
    items = db.get_user_items(
        user_id=current_user["user_id"],
        lifecycle_states=lifecycle_states,
        category=internal_category,
        color=color,
        season=season,
    )

    # Apply additional filters not supported by DB query
    if is_favorite is not None:
        items = [i for i in items if i.get("is_favorite", False) == is_favorite]

    if brand:
        items = [i for i in items if brand.lower() in (i.get("brand") or "").lower()]

    if search:
        search_lower = search.lower()
        items = [
            i
            for i in items
            if search_lower in (i.get("name") or "").lower()
            or search_lower in (i.get("brand") or "").lower()
            or search_lower in (i.get("notes") or "").lower()
            or search_lower in (i.get("semantic_data", {}).get("description") or "").lower()
        ]

    if tags:
        tag_set = {t.strip().lower() for t in tags.split(",") if t.strip()}
        if tag_set:
            items = [i for i in items if tag_set.issubset({t.lower() for t in (i.get("tags") or [])})]

    # Sort items
    sort_key_mapping = {
        "createdAt": "created_at",
        "updatedAt": "updated_at",
        "name": "name",
        "wearCount": "wear_count",
        "lastWornDate": "last_worn_date",
    }
    sort_key = sort_key_mapping.get(sort_by, "created_at")
    reverse = sort_order.lower() == "desc"

    items.sort(key=lambda x: x.get(sort_key) or datetime.min, reverse=reverse)

    # Pagination
    total = len(items)
    total_pages = (total + limit - 1) // limit
    offset = (page - 1) * limit
    paginated_items = items[offset : offset + limit]

    # Get base URL from request
    base_url = _PUBLIC_BASE_URL or f"{request.url.scheme}://{request.url.netloc}"

    # Convert to response format
    response_items = [item_to_response(item, base_url) for item in paginated_items]

    return {
        "success": True,
        "data": response_items,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": total_pages,
            "hasMore": page < total_pages,
        },
    }


@router.get("/items/{item_id}", response_model=ApiResponse)
async def get_item(item_id: str, request: Request, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get a single closet item by ID.
    """
    item = db.get_item(item_id)

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"}
        )

    # Verify ownership
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Get base URL from request
    base_url = _PUBLIC_BASE_URL or f"{request.url.scheme}://{request.url.netloc}"

    return {"success": True, "data": item_to_response(item, base_url)}


@router.get("/items/{item_id}/image")
async def get_item_image(item_id: str, token: str | None = Query(None), request: Request = None):
    """
    Get the display image for a closet item.
    Supports both Authorization header and ?token= query parameter for React Native Image compatibility.
    """
    from fastapi.responses import Response

    from api.auth import decode_token

    # Try to get user from query param token first, then from header
    current_user = None
    if token:
        try:
            payload = decode_token(token)
            current_user = {"user_id": payload.get("sub"), "email": payload.get("email")}
        except Exception:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    else:
        # Try to get from Authorization header
        auth_header = request.headers.get("Authorization") if request else None
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.replace("Bearer ", "")
            try:
                payload = decode_token(token)
                current_user = {"user_id": payload.get("sub"), "email": payload.get("email")}
            except Exception:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    if not current_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    item = db.get_item(item_id)

    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")

    # Verify ownership — prevent IDOR
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Redirect to S3 if URL available, otherwise serve from DB
    s3_url = item.get("display_image_url") or item.get("image_url")
    if s3_url:
        from fastapi.responses import RedirectResponse

        return RedirectResponse(url=s3_url, status_code=302)

    image_data = db.get_item_display_image(item_id) or db.get_item_image(item_id)

    if not image_data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")

    updated_at = item.get("updated_at")
    etag = f'"{item_id}-{int(updated_at.timestamp()) if updated_at else 0}"'

    return Response(
        content=bytes(image_data),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "ETag": etag,
        },
    )


@router.get("/items/{item_id}/thumbnail")
async def get_item_thumbnail(item_id: str, current_user: dict = Depends(get_current_user)):
    """
    Get thumbnail image for a closet item.
    """
    from fastapi.responses import Response

    item = db.get_item(item_id)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    s3_url = item.get("display_image_url") or item.get("image_url")
    if s3_url:
        from fastapi.responses import RedirectResponse

        return RedirectResponse(url=s3_url, status_code=302)

    image_data = db.get_item_display_image(item_id) or db.get_item_image(item_id)
    if not image_data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")

    return Response(content=bytes(image_data), media_type="image/jpeg")


@router.post("/items", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def create_item(
    req: Request, request: CreateClothingItemRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Create a new closet item.

    Accepts item metadata and an optional base64-encoded image.
    Automatically generates embeddings for the item.
    """
    # Map frontend category to internal category
    category_mapping = {
        "Tops": "top",
        "Bottoms": "pants",
        "Dresses": "dress",
        "Outerwear": "outerwear",
        "Shoes": "shoes",
        "Accessories": "accessories",
    }

    internal_category = category_mapping.get(request.category, request.category.lower())

    # Process image if provided
    image_data = None
    image_embedding = None
    text_embedding = None

    if request.image:
        try:
            # Decode base64 image
            image_data = base64.b64decode(request.image)

            # Generate embeddings
            try:
                image_embedding = generate_image_embedding(image_data)
                if image_embedding is not None:
                    image_embedding = image_embedding.tolist()
            except Exception as e:
                logger.warning(f"Failed to generate image embedding: {e}")

            # Generate text embedding from description
            description = f"{request.color or ''} {request.pattern or ''} {request.material or ''} {request.subcategory or ''}".strip()
            try:
                text_embedding = generate_text_embedding(description)
                if text_embedding is not None:
                    text_embedding = text_embedding.tolist()
            except Exception as e:
                logger.warning(f"Failed to generate text embedding: {e}")
        except Exception as e:
            logger.error(f"Failed to process image: {e}")

    # Prepare semantic data
    semantic_data = {
        "type": request.subcategory or "",
        "primary_color": request.color or "",
        "secondary_color": request.secondary_color,
        "pattern": request.pattern,
        "material": request.material,
        "occasions": request.occasions,
        "seasons": request.seasons,
        "tags": request.tags,
        "description": request.name or "",
    }

    # Determine season
    season = request.seasons[0] if request.seasons else None

    # Generate display thumbnail from raw photo
    from utils.image_utils import create_display_image_from_photo

    display_image_data = create_display_image_from_photo(image_data) if image_data else None

    # Derive layer position from category + subcategory
    layer_position = derive_layer_position(internal_category, request.subcategory or "")

    # Add to database
    item_id = db.add_item(
        user_id=current_user["user_id"],
        category=internal_category,
        color=request.color,
        style=request.pattern,
        season=season,
        material=request.material,
        image_data=image_data,
        display_image_data=display_image_data,
        image_embedding=image_embedding,
        text_embedding=text_embedding,
        semantic_data=semantic_data,
        layer_position=layer_position,
    )

    # Update additional fields including formality
    with db.get_connection() as conn:
        cursor = conn.cursor()

        # Extract formality if available in semantic_data
        formality = semantic_data.get("formality", 5) if semantic_data else 5

        cursor.execute(
            """
            UPDATE closet_items 
            SET name = %s, subcategory = %s, brand = %s, size = %s,
                purchase_date = %s, purchase_price = %s, notes = %s, formality = %s
            WHERE item_id = %s
        """,
            (
                request.name,
                request.subcategory,
                request.brand,
                request.size,
                request.purchase_date,
                request.purchase_price,
                request.notes,
                formality,
                item_id,
            ),
        )

    # Invalidate caches BEFORE subsequent reads can see the new data,
    # so stale cache hits are impossible (worst case: an extra cache miss).
    bump_closet_version(current_user["user_id"])

    # Auto-populate tags from semantic_data (Issue #25)
    if semantic_data:
        db.populate_tags_from_semantic_data(item_id, semantic_data, user_id=current_user["user_id"])

    # Get created item (with embeddings for edge computation)
    item = db.get_item(item_id, include_embedding=True)

    # Get base URL from request
    base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

    logger.info(f"Item created: {item_id} for user {current_user['email']}")

    # Compute compatibility edges with existing closet items (non-blocking).
    # Mirrors upload_item — items created via this path must also enter the graph
    # immediately so generation can use them without waiting for a manual backfill.
    try:
        from services.compatibility import compute_edges_for_item, store_edges

        existing_items = db.get_user_items(
            user_id=current_user["user_id"],
            lifecycle_states=["ACTIVE"],
            include_embeddings=True,
        )
        existing_items = [i for i in existing_items if str(i["item_id"]) != str(item_id)]
        if existing_items and item:
            edges = compute_edges_for_item(item, existing_items)
            store_edges(edges, db)
            logger.info(f"Computed {len(edges)} compatibility edges for item {item_id[:8]}")
    except Exception as e:
        logger.warning(f"Edge computation failed (non-blocking): {e}")

    # Background enrichment — GPT-4V semantic analysis (fire-and-forget).
    # Fills gaps in user-provided semantic_data (vibes, formality, fit, warmth, etc.)
    # without overwriting fields the user explicitly supplied.
    if image_data:
        asyncio.create_task(_enrich_item_metadata(item_id, image_data, internal_category))

    return {"success": True, "data": item_to_response(item, base_url), "message": "Item added to closet"}


@router.post("/items/upload", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def upload_item(
    req: Request,
    file: UploadFile = File(...),
    name: str = Form(None),
    category: str = Form(None),
    subcategory: str = Form(None),
    color: str = Form(None),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Upload a clothing item image.

    Accepts multipart form data with an image file.
    Optionally analyzes the image to auto-detect attributes.
    """
    # Validate file type
    if not (file.content_type and file.content_type.startswith("image/")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must be an image",
            headers={"X-Error-Code": "UNSUPPORTED_FILE_TYPE"},
        )

    # Check file size (10MB limit)
    contents = await file.read()
    if len(contents) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File too large (max 10MB)",
            headers={"X-Error-Code": "FILE_TOO_LARGE"},
        )

    # Validate actual image bytes (Content-Type is client-spoofable)
    if not _validate_image_bytes(contents):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File does not appear to be a valid image",
            headers={"X-Error-Code": "INVALID_IMAGE_DATA"},
        )

    # Validate file size and pixel dimensions
    _validate_image_size_and_dimensions(contents)

    # Map category if provided
    category_mapping = {
        "Tops": "top",
        "Bottoms": "pants",
        "Dresses": "dress",
        "Outerwear": "outerwear",
        "Shoes": "shoes",
        "Accessories": "accessories",
    }

    internal_category = category_mapping.get(category, "unknown") if category else "unknown"

    # Generate embeddings
    image_embedding = None
    text_embedding = None

    try:
        image_embedding = generate_image_embedding(contents)
        if image_embedding is not None:
            image_embedding = image_embedding.tolist()
    except Exception as e:
        logger.warning(f"Failed to generate image embedding: {e}")

    # Prepare semantic data
    semantic_data = {"primary_color": color, "type": subcategory}

    # Generate display thumbnail from raw photo
    from utils.image_utils import create_display_image_from_photo

    display_image_data = create_display_image_from_photo(contents) if contents else None

    # Derive layer position from category + subcategory
    layer_position = derive_layer_position(internal_category, subcategory or "")

    # Add to database
    item_id = db.add_item(
        user_id=current_user["user_id"],
        category=internal_category,
        color=color,
        image_data=contents,
        display_image_data=display_image_data,
        image_embedding=image_embedding,
        semantic_data=semantic_data,
        layer_position=layer_position,
    )

    # Update name and subcategory if provided
    if name or subcategory:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            if name and subcategory:
                cursor.execute(
                    "UPDATE closet_items SET name = %s, subcategory = %s WHERE item_id = %s",
                    (name, subcategory, item_id),
                )
            elif name:
                cursor.execute("UPDATE closet_items SET name = %s WHERE item_id = %s", (name, item_id))
            elif subcategory:
                cursor.execute("UPDATE closet_items SET subcategory = %s WHERE item_id = %s", (subcategory, item_id))

    # Auto-populate tags from semantic_data (Issue #25)
    if semantic_data:
        db.populate_tags_from_semantic_data(item_id, semantic_data, user_id=current_user["user_id"])

    # Get created item (with embeddings for edge computation)
    item = db.get_item(item_id, include_embedding=True)

    # Get base URL from request
    base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

    logger.info(f"Item uploaded: {item_id} for user {current_user['email']}")

    # Compute compatibility edges with existing closet items (non-blocking)
    try:
        from services.compatibility import compute_edges_for_item, store_edges

        existing_items = db.get_user_items(
            user_id=current_user["user_id"],
            lifecycle_states=["ACTIVE"],
            include_embeddings=True,
        )
        existing_items = [i for i in existing_items if str(i["item_id"]) != str(item_id)]
        if existing_items and item:
            edges = compute_edges_for_item(item, existing_items)
            store_edges(edges, db)
            logger.info(f"Computed {len(edges)} compatibility edges for item {item_id[:8]}")
    except Exception as e:
        logger.warning(f"Edge computation failed (non-blocking): {e}")

    # Background enrichment — GPT-4V semantic analysis (fire-and-forget).
    # Upload path has minimal semantic_data (color + type only); enrichment fills
    # vibes, formality, fit, warmth, material, etc.
    if contents:
        asyncio.create_task(_enrich_item_metadata(item_id, contents, internal_category))

    return {"success": True, "data": item_to_response(item, base_url), "message": "Item added to closet"}


@router.put("/items/{item_id}", response_model=ApiResponse)
async def update_item(
    item_id: str, req: Request, request: UpdateClothingItemRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Update an existing closet item.

    Only provided fields are updated.
    """
    item = db.get_item(item_id)

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"}
        )

    # Verify ownership
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Map frontend category to internal category (handle both lowercase and capitalized)
    category_mapping = {
        "Tops": "top",
        "tops": "top",
        "Bottoms": "pants",
        "bottoms": "pants",
        "Dresses": "dress",
        "dress": "dress",
        "Outerwear": "outerwear",
        "outerwear": "outerwear",
        "Shoes": "shoes",
        "shoes": "shoes",
        "Accessories": "accessories",
        "accessories": "accessories",
    }

    # Build update query
    updates = []
    params = []

    if request.name is not None:
        updates.append("name = %s")
        params.append(request.name)

    if request.category is not None:
        internal_category = category_mapping.get(request.category, request.category.lower())
        updates.append("category = %s")
        params.append(internal_category)

    if request.subcategory is not None:
        updates.append("subcategory = %s")
        params.append(request.subcategory)

    if request.color is not None:
        updates.append("color = %s")
        params.append(request.color)

    if request.brand is not None:
        updates.append("brand = %s")
        params.append(request.brand)

    if request.size is not None:
        updates.append("size = %s")
        params.append(request.size)

    if request.material is not None:
        updates.append("material = %s")
        params.append(request.material)

    if request.notes is not None:
        updates.append("notes = %s")
        params.append(request.notes)

    if request.purchase_date is not None:
        updates.append("purchase_date = %s")
        params.append(request.purchase_date)

    if request.purchase_price is not None:
        updates.append("purchase_price = %s")
        params.append(request.purchase_price)

    # Update semantic data
    semantic_data = item.get("semantic_data", {}) or {}

    if request.secondary_color is not None:
        semantic_data["secondary_color"] = request.secondary_color
    if request.pattern is not None:
        semantic_data["pattern"] = request.pattern
    if request.occasions is not None:
        semantic_data["occasions"] = request.occasions
    if request.seasons is not None:
        semantic_data["seasons"] = request.seasons
    if request.tags is not None:
        semantic_data["tags"] = request.tags

    # Always update semantic_data and updated_at
    updates.append("semantic_data = %s")
    updates.append("updated_at = %s")

    from psycopg2.extras import Json

    # Add parameters in correct order
    params.append(Json(semantic_data))  # For semantic_data
    params.append(datetime.now(timezone.utc))  # For updated_at
    params.append(item_id)  # For WHERE clause

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE closet_items SET {', '.join(updates)} WHERE item_id = %s AND user_id = %s",
            params + [current_user["user_id"]],
        )

    # Get updated item
    updated_item = db.get_item(item_id)

    # Get base URL from request
    base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

    logger.info(f"Item updated: {item_id}")

    return {"success": True, "data": item_to_response(updated_item, base_url), "message": "Item updated successfully"}


@router.delete("/items/{item_id}", response_model=ApiResponse)
async def delete_item(item_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Delete a closet item.
    """
    item = db.get_item(item_id)

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"}
        )

    # Verify ownership
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Single transaction: check affected outfits, delete item (CASCADE), prune empty outfits
    affected_outfits = []
    empty_count = 0
    with db.get_connection() as conn:
        cursor = conn.cursor()

        # 1. Check which outfits reference this item
        cursor.execute(
            "SELECT o.outfit_id, o.name FROM outfit_items oi "
            "JOIN outfits o ON o.outfit_id = oi.outfit_id "
            "WHERE oi.item_id = %s AND o.user_id = %s",
            (item_id, current_user["user_id"]),
        )
        affected_outfits = cursor.fetchall()

        if affected_outfits:
            logger.info(
                f"Item {item_id[:8]} referenced by {len(affected_outfits)} outfit(s) — "
                f"CASCADE will remove references: {[str(o['outfit_id'])[:8] for o in affected_outfits]}"
            )

        # 2. Delete the item (CASCADE removes outfit_items references)
        cursor.execute(
            "DELETE FROM closet_items WHERE item_id = %s AND user_id = %s", (item_id, current_user["user_id"])
        )
        deleted = cursor.rowcount > 0

        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item not found or already deleted",
                headers={"X-Error-Code": "ITEM_NOT_FOUND"},
            )

        # 3. Re-render collage and prune empty outfits
        if affected_outfits:
            affected_ids = [str(o["outfit_id"]) for o in affected_outfits]

            # Prune outfits that are now empty (0 items remaining)
            cursor.execute(
                "DELETE FROM outfits WHERE user_id = %s "
                "AND outfit_id NOT IN (SELECT DISTINCT outfit_id FROM outfit_items) "
                "AND outfit_id = ANY(%s::uuid[])",
                (current_user["user_id"], affected_ids),
            )
            empty_count = cursor.rowcount
            if empty_count > 0:
                logger.info(f"Pruned {empty_count} empty outfit(s) after item deletion")

            # Re-render collage for surviving outfits with remaining items
            surviving_ids = (
                [
                    oid
                    for oid in affected_ids
                    if oid not in {str(o["outfit_id"]) for o in affected_outfits[:empty_count]}
                ]
                if empty_count < len(affected_ids)
                else affected_ids
            )
            for outfit_id_str in surviving_ids:
                try:
                    # Fetch remaining items with images (include S3 URL columns for fallback)
                    cursor.execute(
                        "SELECT ci.item_id, ci.category, ci.subcategory, ci.layer_position, "
                        "ci.display_image_data, ci.image_url, ci.display_image_url, ci.color "
                        "FROM outfit_items oi "
                        "JOIN closet_items ci ON ci.item_id = oi.item_id "
                        "WHERE oi.outfit_id = %s",
                        (outfit_id_str,),
                    )
                    remaining_items = cursor.fetchall()
                    if remaining_items:
                        from methods.outfit_preview import generate_outfit_previews
                        from utils.image_utils import get_image_bytes_from_item

                        items_data = []
                        for r in remaining_items:
                            row_dict = dict(r)
                            # Prefer S3 URL, fall back to DB blob
                            img = get_image_bytes_from_item(row_dict) or (
                                bytes(r["display_image_data"]) if r.get("display_image_data") else None
                            )
                            items_data.append(
                                {
                                    "item_id": str(r["item_id"]),
                                    "category": r["category"],
                                    "subcategory": r.get("subcategory"),
                                    "layer_position": r.get("layer_position"),
                                    "image_data": img,
                                    "color": r.get("color"),
                                }
                            )
                        previews = generate_outfit_previews(items_data)
                        cursor.execute(
                            "UPDATE outfits SET preview_image = %s, detail_image = %s WHERE outfit_id = %s",
                            (previews.get("thumbnail"), previews.get("detail"), outfit_id_str),
                        )
                        logger.info(
                            f"Re-rendered collage for outfit {outfit_id_str[:8]} with {len(remaining_items)} remaining items"
                        )
                    else:
                        # No items left but wasn't pruned (shouldn't happen)
                        cursor.execute(
                            "UPDATE outfits SET detail_image = NULL, preview_image = NULL WHERE outfit_id = %s",
                            (outfit_id_str,),
                        )
                except Exception as e:
                    # Non-fatal: clear the stale image as fallback
                    logger.warning(f"Could not re-render collage for outfit {outfit_id_str[:8]}: {e}")
                    cursor.execute(
                        "UPDATE outfits SET detail_image = NULL, preview_image = NULL WHERE outfit_id = %s",
                        (outfit_id_str,),
                    )

    # Invalidate caches immediately after mutation commits
    bump_closet_version(current_user["user_id"])

    logger.info(f"Item deleted: {item_id}")

    return {
        "success": True,
        "data": {"affected_outfits": len(affected_outfits)} if affected_outfits else None,
        "message": "Item deleted successfully",
    }


@router.patch("/items/{item_id}/lifecycle", response_model=ApiResponse)
async def update_item_lifecycle(
    item_id: str, request: UpdateLifecycleStateRequest, req: Request, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Update item lifecycle state.

    Validates state transitions:
    - ACTIVE ↔ ARCHIVED
    - ACTIVE/ARCHIVED → OFFBOARDING → REMOVED
    - OFFBOARDING → ARCHIVED (changed mind)
    """
    item = db.get_item(item_id)

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"}
        )

    # Verify ownership
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    try:
        updated_item = db.update_lifecycle_state(item_id, request.state)
    except ValueError as e:
        logger.error(f"Invalid lifecycle transition for item {item_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid lifecycle state transition",
            headers={"X-Error-Code": "INVALID_LIFECYCLE_TRANSITION"},
        )

    # Invalidate caches immediately after mutation commits
    bump_closet_version(current_user["user_id"])

    base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

    # User-friendly message
    messages = {
        "ACTIVE": "Item returned to rotation",
        "ARCHIVED": "Item moved out of rotation",
        "OFFBOARDING": "Item marked for removal",
        "REMOVED": "Item removed from closet",
    }

    return {
        "success": True,
        "data": item_to_response(updated_item, base_url),
        "message": messages.get(request.state, "Lifecycle state updated"),
    }


@router.post("/items/{item_id}/favorite", response_model=ApiResponse)
async def toggle_favorite(item_id: str, req: Request, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Toggle favorite status for an item.
    """
    item = db.get_item(item_id)

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"}
        )

    # Verify ownership
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Toggle favorite
    new_favorite = not (item.get("is_favorite", False) or False)

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE closet_items SET is_favorite = %s, updated_at = %s WHERE item_id = %s",
            (new_favorite, datetime.now(timezone.utc), item_id),
        )

    # Get updated item
    updated_item = db.get_item(item_id)

    # Get base URL from request
    base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

    message = "Item favorited" if new_favorite else "Item unfavorited"

    return {"success": True, "data": item_to_response(updated_item, base_url), "message": message}


@router.post("/items/{item_id}/wear", response_model=ApiResponse)
async def record_wear(
    item_id: str, req: Request, request: WearItemRequest = None, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Record that an item was worn (increment wear count).
    """
    item = db.get_item(item_id)

    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"}
        )

    # Verify ownership
    if str(item["user_id"]) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Get wear date
    wear_date = date.today()
    if request and request.date:
        try:
            wear_date = date.fromisoformat(request.date)
        except ValueError:
            pass

    # Update wear count and last worn date
    new_wear_count = (item.get("wear_count", 0) or 0) + 1

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE closet_items 
            SET wear_count = %s, last_worn_date = %s, updated_at = %s 
            WHERE item_id = %s
        """,
            (new_wear_count, wear_date, datetime.now(timezone.utc), item_id),
        )

    # Get updated item
    updated_item = db.get_item(item_id)

    # Get base URL from request
    base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

    return {"success": True, "data": item_to_response(updated_item, base_url)}


@router.get("/categories", response_model=ApiResponse)
async def get_categories(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get category summary with counts.
    """
    items = db.get_user_items(user_id=current_user["user_id"])

    # Count by category
    category_counts = {}
    category_subcategories = {}

    category_mapping = {
        "top": "Tops",
        "pants": "Bottoms",
        "dress": "Dresses",
        "outerwear": "Outerwear",
        "shoes": "Shoes",
        "accessories": "Accessories",
        "skirt": "Bottoms",
        "shorts": "Bottoms",
    }

    for item in items:
        internal_category = item.get("category", "Unknown")
        category = category_mapping.get(internal_category.lower(), internal_category)

        if category not in category_counts:
            category_counts[category] = 0
            category_subcategories[category] = set()

        category_counts[category] += 1

        subcategory = item.get("subcategory") or item.get("semantic_data", {}).get("type", "")
        if subcategory:
            category_subcategories[category].add(subcategory)

    # Build response
    categories = [
        {"category": cat, "count": count, "subcategories": list(category_subcategories.get(cat, []))}
        for cat, count in category_counts.items()
    ]

    return {"success": True, "data": categories}


@router.post("/analyze-image", response_model=ApiResponse)
async def analyze_image(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    AI-powered image analysis to auto-detect item attributes.
    """
    # Validate file type
    if not (file.content_type and file.content_type.startswith("image/")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must be an image",
            headers={"X-Error-Code": "UNSUPPORTED_FILE_TYPE"},
        )

    contents = await file.read()

    # Check file size
    if len(contents) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File too large (max 10MB)",
            headers={"X-Error-Code": "FILE_TOO_LARGE"},
        )

    # Validate actual image bytes
    if not _validate_image_bytes(contents):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File does not appear to be a valid image",
            headers={"X-Error-Code": "INVALID_IMAGE_DATA"},
        )

    # Validate file size and pixel dimensions
    _validate_image_size_and_dimensions(contents)

    try:
        # Use OpenAI Vision with taxonomy-constrained prompt
        llm_client = OpenAIClient()

        # Load standardized prompt with taxonomy
        from pathlib import Path

        prompt_path = Path(__file__).parent.parent.parent / "services/llm/prompts/analyze_clothing_with_taxonomy.txt"
        with open(prompt_path) as f:
            prompt = f.read().strip()

        # Analyze with vision
        result = await llm_client.analyze_with_vision_async(
            prompt=prompt,
            images=[contents],
            response_format={"type": "json_object"},
        )

        if not result.get("success"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to analyze image",
                headers={"X-Error-Code": "AI_SERVICE_ERROR"},
            )

        semantics = result.get("data", {})

        # Extract item type and formality for classification
        from services.clothing_taxonomy import validate_base_type

        base_type = semantics.get("base_type", "")
        formality = semantics.get("formality", 5)

        # Validate and normalize base_type
        is_valid, normalized_type = validate_base_type(base_type)
        if is_valid:
            base_type = normalized_type

        # Use hierarchical classification system
        category, subcategory = classify_clothing_item(base_type, formality)

        # Map internal category to frontend display format
        category_display_mapping = {
            "top": "Tops",
            "pants": "Bottoms",
            "dress": "Dresses",
            "skirt": "Skirts",
            "shoes": "Shoes",
            "accessories": "Accessories",
            "bag": "Bags",
        }

        suggested_category = category_display_mapping.get(category, "Tops")

        # Determine occasions
        style = semantics.get("style", "").lower()
        occasion = semantics.get("occasion", "").lower()
        occasions = []

        if "casual" in style or "casual" in occasion:
            occasions.append("Casual")
        if "formal" in style or "office" in occasion or "work" in occasion:
            occasions.append("Work")
        if "elegant" in style or "evening" in occasion:
            occasions.append("Formal")
        if "sporty" in style or "athletic" in style:
            occasions.append("Athletic")

        if not occasions:
            occasions = ["Casual"]

        # Determine seasons
        material = semantics.get("material", "").lower()
        seasons = []

        if "wool" in material or "fleece" in material:
            seasons = ["Fall", "Winter"]
        elif "linen" in material or "light" in material:
            seasons = ["Spring", "Summer"]
        else:
            seasons = ["Spring", "Summer", "Fall", "Winter"]

        return {
            "success": True,
            "data": {
                "suggestedCategory": suggested_category,
                "suggestedSubcategory": subcategory,
                "suggestedType": item_type,  # Keep the specific type
                "suggestedColor": semantics.get("primary_color", ""),
                "suggestedSecondaryColor": semantics.get("secondary_color"),
                "suggestedPattern": semantics.get("pattern", "Solid"),
                "suggestedBrand": None,
                "suggestedMaterial": semantics.get("material"),
                "suggestedOccasions": occasions,
                "suggestedSeasons": seasons,
                "suggestedFormality": formality,
                "confidence": 0.85,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Image analysis failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Image analysis failed",
            headers={"X-Error-Code": "AI_SERVICE_ERROR"},
        )


@router.post("/items/analyze", response_model=ApiResponse)
async def analyze_and_add_items(req: Request, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Analyze image using AI segmentation pipeline and add detected items to closet.

    This endpoint runs the full Mira pipeline:
    1. Person detection and segmentation
    2. Clothing item segmentation
    3. AI analysis of each item (GPT-4V)
    4. Auto-add to closet with generated metadata

    Accepts either:
      - JSON body: { "image": "base64_string" }
      - Multipart form-data: image_file field
    Returns: List of added items with AI-generated metadata
    """
    import cv2
    import numpy as np

    from controller.mira_controller import MiraController

    try:
        # Accept image from multipart upload or JSON base64
        image_data: bytes | None = None
        content_type = req.headers.get("content-type", "")

        if "multipart/form-data" in content_type:
            form = await req.form()
            upload = form.get("image_file")
            if upload is not None and hasattr(upload, "read"):
                image_data = await upload.read()
                if not image_data:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Uploaded file is empty",
                        headers={"X-Error-Code": "MISSING_IMAGE"},
                    )
                if not _validate_image_bytes(image_data):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Uploaded file is not a valid image",
                        headers={"X-Error-Code": "INVALID_IMAGE_DATA"},
                    )
                _validate_image_size_and_dimensions(image_data)
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Missing 'image_file' in multipart upload",
                    headers={"X-Error-Code": "MISSING_IMAGE"},
                )
        else:
            # JSON body path (legacy base64)
            try:
                body = await req.json()
            except Exception:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid JSON body",
                    headers={"X-Error-Code": "INVALID_REQUEST_BODY"},
                )
            if not isinstance(body, dict):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Request body must be a JSON object",
                    headers={"X-Error-Code": "INVALID_REQUEST_BODY"},
                )
            if not body.get("image"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Image data required",
                    headers={"X-Error-Code": "MISSING_IMAGE"},
                )
            try:
                image_data = base64.b64decode(body["image"])
            except Exception:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid base64 image data",
                    headers={"X-Error-Code": "INVALID_IMAGE_DATA"},
                )
            if not _validate_image_bytes(image_data):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Uploaded file is not a valid image",
                    headers={"X-Error-Code": "INVALID_IMAGE_DATA"},
                )
            _validate_image_size_and_dimensions(image_data)

        logger.info(f"Starting AI analysis for user {current_user['email']}")

        # Convert to numpy array (RGB)
        nparr = np.frombuffer(image_data, np.uint8)
        frame_bgr = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if frame_bgr is None:
            # cv2 can't decode this format — try PIL (handles HEIC, WebP, etc.)
            try:
                from PIL import Image as PILImage

                pil_img = PILImage.open(io.BytesIO(image_data)).convert("RGB")
                frame_bgr = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
            except Exception:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Could not decode image",
                    headers={"X-Error-Code": "IMAGE_DECODE_ERROR"},
                )

        # Convert BGR to RGB for processing
        frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)

        logger.info(f"Image decoded: {frame_rgb.shape}")

        # Initialize MiraController
        controller = MiraController(user_id=current_user["user_id"])

        # Process frame through pipeline
        await controller.process_frame(frame_rgb)
        logger.info("Frame processed and stored in session")

        # Count items before
        items_before = len(db.get_user_items(current_user["user_id"]))

        # Request to add to closet
        response_text = await controller.process_user_request("Add this to my closet")
        logger.info(f"Controller response: {response_text}")

        # Handle duplicate confirmation
        if "looks like" in response_text.lower() and (
            "add it anyway" in response_text.lower() or "should i add" in response_text.lower()
        ):
            logger.info("Duplicate detected, confirming to add anyway...")
            response_text = await controller.process_user_request("yes, add it anyway")

        # Get items after
        items_after = db.get_user_items(current_user["user_id"])
        items_added = items_after[: len(items_after) - items_before]  # Get newly added items

        # Get base URL
        base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

        # Convert to response format
        added_items_response = [item_to_response(item, base_url) for item in items_added]

        logger.info(f"✅ Successfully added {len(added_items_response)} items")

        return {
            "success": True,
            "data": {"items": added_items_response, "count": len(added_items_response), "message": response_text},
            "message": f"Added {len(added_items_response)} item(s) to closet",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to analyze and add items: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Analysis failed. Please try again.",
            headers={"X-Error-Code": "ANALYSIS_FAILED"},
        )


# =============================================================================
# AUTO-MODE DIRECT INGEST (skip segmentation for pre-processed items)
# =============================================================================


async def _enrich_item_metadata(item_id: str, image_data: bytes, category: str):
    """Background task: run GPT-4V semantic analysis and merge into existing metadata.

    Merge strategy: enriched fields fill gaps but never overwrite user-provided
    values (occasions, seasons, tags, description, etc.).  This lets the
    structured-form path (POST /closet/items) benefit from vision enrichment
    without losing data the user explicitly supplied.
    """
    try:
        from services.computer_vision.fashion_clip import generate_text_embedding
        from services.llm.openai_client import OpenAIClient

        client = OpenAIClient()
        result = await client.analyze_clothing_semantics_async(image_data)

        if not result.get("success"):
            logger.warning(f"Enrichment failed for {item_id[:8]}: {result.get('error')}")
            return

        semantics = result.get("semantics", {})
        description = result.get("description", "")

        # Generate text embedding from enriched description
        text_embedding = None
        if description:
            text_embedding = generate_text_embedding(description)

        # ── Merge: preserve user-provided semantic_data, fill gaps only ──
        from utils.semantic_utils import merge_semantic_data

        # Narrow read: only fetch semantic_data, tags, user_id — skip image blobs
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT user_id, semantic_data, tags, color, material, formality, subcategory "
                "FROM closet_items WHERE item_id = %s",
                (item_id,),
            )
            existing_item = cursor.fetchone() or {}
        existing_sd = existing_item.get("semantic_data") or {}

        merged = merge_semantic_data(semantics, existing_sd)

        update_fields = {"semantic_data": merged}
        if text_embedding is not None:
            update_fields["text_embedding"] = (
                text_embedding.tolist() if hasattr(text_embedding, "tolist") else text_embedding
            )

        db.update_item(item_id, **update_fields)

        # Fix #1: Only update top-level columns when existing value is null/empty.
        # Prevents enrichment from overwriting user-provided formality/color/material.
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE closet_items
                SET color = CASE WHEN color IS NULL OR color = '' THEN %s ELSE color END,
                    style = CASE WHEN style IS NULL OR style = '' THEN %s ELSE style END,
                    material = CASE WHEN material IS NULL OR material = '' THEN %s ELSE material END,
                    formality = CASE WHEN formality IS NULL OR formality = 5 THEN %s ELSE formality END,
                    subcategory = CASE WHEN subcategory IS NULL OR subcategory = '' THEN %s ELSE subcategory END
                WHERE item_id = %s
            """,
                (
                    semantics.get("primary_color"),
                    semantics.get("pattern"),
                    semantics.get("material"),
                    semantics.get("formality", 5),
                    semantics.get("type"),
                    item_id,
                ),
            )

        # Fix #2: Union semantic-derived tags with existing tags (don't replace)
        existing_tags = set(existing_item.get("tags") or [])
        from utils.semantic_utils import tags_from_semantic_data

        enriched_tags = tags_from_semantic_data(merged)
        combined_tags = sorted(existing_tags | enriched_tags)
        if combined_tags:
            db.update_item_tags(item_id, combined_tags, user_id=existing_item.get("user_id"))

        logger.info(
            f"Enriched item {item_id[:8]} with GPT-4V metadata (color={semantics.get('primary_color')}, formality={semantics.get('formality')})"
        )

    except Exception as e:
        logger.warning(f"Background enrichment failed for {item_id[:8]}: {e}")


@router.post("/items/direct-add", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def direct_add_item(
    req: Request, request: dict[str, Any], current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Add a pre-processed item directly to the closet without re-segmentation.

    Used by auto-mode: the LiveKit agent already segmented the item, computed
    the FashionCLIP embedding, and produced a clean bbox crop. This endpoint
    stores the crop as-is, skipping the full CV pipeline.

    Accepts: { "image": "base64_jpeg", "category": "top|pants|...", "embedding": [512 floats] }
    Returns: The created closet item
    """
    from utils.image_utils import create_display_image_from_photo

    try:
        image_b64 = request.get("image")
        category = request.get("category")
        embedding = request.get("embedding")

        if not image_b64 or not category or not embedding:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="image, category, and embedding are required",
                headers={"X-Error-Code": "MISSING_FIELDS"},
            )

        if len(embedding) != 512:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Embedding must be 512-dim, got {len(embedding)}",
                headers={"X-Error-Code": "INVALID_EMBEDDING"},
            )

        # Decode image
        try:
            image_data = base64.b64decode(image_b64)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid base64 image data",
                headers={"X-Error-Code": "INVALID_IMAGE_DATA"},
            )

        # Validate embedding matches image (catch embedding/image mismatch bugs)
        try:
            from PIL import Image as PILImage

            from services.computer_vision.fashion_clip import generate_image_embedding

            pil_img = PILImage.open(io.BytesIO(image_data)).convert("RGB")
            server_embedding = generate_image_embedding(pil_img)
            if server_embedding is not None:
                import numpy as _np

                cos_sim = float(
                    _np.dot(_np.array(embedding, dtype=_np.float32), _np.array(server_embedding, dtype=_np.float32))
                )
                if cos_sim < 0.85:
                    logger.warning(f"⚠️ Embedding mismatch (cosine={cos_sim:.3f}), using server-computed embedding")
                    embedding = server_embedding.tolist()
        except Exception as e:
            logger.warning(f"Embedding validation skipped: {e}")

        # Generate display thumbnail
        display_image_data = create_display_image_from_photo(image_data) if image_data else None

        # Derive layer position
        layer_position = derive_layer_position(category, "")

        # Save to database
        item_id = db.add_item(
            user_id=current_user["user_id"],
            category=category,
            image_data=image_data,
            display_image_data=display_image_data,
            image_embedding=embedding,
            layer_position=layer_position,
            compress=True,
            compression_quality=85,
        )

        # Invalidate caches
        bump_closet_version(current_user["user_id"])

        # Get created item
        item = db.get_item(item_id, include_embedding=True)

        base_url = _PUBLIC_BASE_URL or f"{req.url.scheme}://{req.url.netloc}"

        logger.info(f"✅ Direct-add item {item_id[:8]} ({category}) for user {current_user['email']}")

        # Compute compatibility edges (non-blocking)
        try:
            from services.compatibility import compute_edges_for_item, store_edges

            existing_items = db.get_user_items(
                user_id=current_user["user_id"],
                lifecycle_states=["ACTIVE"],
                include_embeddings=True,
            )
            existing_items = [i for i in existing_items if str(i["item_id"]) != str(item_id)]
            if existing_items and item:
                edges = compute_edges_for_item(item, existing_items)
                store_edges(edges, db)
                logger.info(f"Computed {len(edges)} compatibility edges for item {item_id[:8]}")
        except Exception as e:
            logger.warning(f"Edge computation failed (non-blocking): {e}")

        # Background enrichment — GPT-4V semantic analysis (fire-and-forget)
        import asyncio

        asyncio.create_task(_enrich_item_metadata(item_id, image_data, category))

        return {
            "success": True,
            "data": {"items": [item_to_response(item, base_url)], "count": 1, "message": f"Added {category} to closet"},
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Direct-add failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to add item. Please try again.",
            headers={"X-Error-Code": "DIRECT_ADD_FAILED"},
        )


# ---------------------------------------------------------------------------
# Tag endpoints (Issue #25)
# ---------------------------------------------------------------------------


class TagsRequest(BaseModel):
    tags: list[str]


@router.post("/items/{item_id}/tags", response_model=ApiResponse)
async def add_item_tags(
    item_id: str,
    body: TagsRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Add custom tags to a closet item."""
    user_id = current_user["user_id"]
    item = db.get_item(item_id, user_id=user_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"})

    for tag in body.tags:
        cleaned = tag.strip().lower()
        if not cleaned or not _TAG_PATTERN.match(cleaned):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid tag: must be 1-32 alphanumeric/space/hyphen characters",
                headers={"X-Error-Code": "INVALID_TAG"},
            )
        db.add_item_tag(item_id, cleaned, user_id=user_id)

    updated = db.get_item(item_id, user_id=user_id)
    if not updated:
        raise HTTPException(
            status_code=500,
            detail="Failed to read back item after tag update",
            headers={"X-Error-Code": "TAG_UPDATE_FAILED"},
        )
    return {"success": True, "data": {"tags": updated.get("tags") or []}}


@router.delete("/items/{item_id}/tags/{tag}", response_model=ApiResponse)
async def remove_item_tag(
    item_id: str,
    tag: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Remove a single tag from a closet item."""
    user_id = current_user["user_id"]
    item = db.get_item(item_id, user_id=user_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found", headers={"X-Error-Code": "ITEM_NOT_FOUND"})

    cleaned_tag = tag.strip().lower()
    if not cleaned_tag or not _TAG_PATTERN.match(cleaned_tag):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid tag format",
            headers={"X-Error-Code": "INVALID_TAG"},
        )
    db.remove_item_tag(item_id, cleaned_tag, user_id=user_id)

    updated = db.get_item(item_id, user_id=user_id)
    if not updated:
        raise HTTPException(
            status_code=500,
            detail="Failed to read back item after tag removal",
            headers={"X-Error-Code": "TAG_UPDATE_FAILED"},
        )
    return {"success": True, "data": {"tags": updated.get("tags") or []}}
