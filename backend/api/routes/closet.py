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
