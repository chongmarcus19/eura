"""
Outfit management routes for Mira API.
Handles outfit CRUD operations, AI-powered generation, and scheduling.
"""

from fastapi import APIRouter, HTTPException, status, Depends, Query
from fastapi.responses import Response
from typing import Dict, Any, Optional, List
from datetime import datetime, date, timedelta, timezone
import logging
import uuid
import os
from pathlib import Path
import sys

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from api.schemas import (
    ApiResponse, CreateOutfitRequest, UpdateOutfitRequest, OutfitResponse,
    RateOutfitRequest, GenerateOutfitRequest, RandomizeOutfitRequest,
    ScheduleOutfitRequest, VisualizeOutfitRequest, VisualizeOutfitResponse,
    VisualizeOutfitByItemsRequest, OutcomeRequest
)
from api.auth import get_current_user, rate_limiter
from api.models import ScheduledOutfitModel, UserModel
from services.storage.closet_db import ClosetDatabase
from methods.generation import create_outfit, suggest_complementary_items, USE_STYLING_PROFILE
from services.styling_profile import load_styling_profile
from methods.rating import score_outfit_from_items
from methods.visualization import visualize_outfit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/outfits", tags=["Outfit Management"])

# Initialize services
db = ClosetDatabase()
scheduled_model = ScheduledOutfitModel()
user_model = UserModel(db=db)

# Get API base URL for generating full image URLs
def get_base_url() -> str:
    """Get the public API base URL for generating full image URLs."""
    return os.getenv('PUBLIC_API_URL', 'https://api.eura.style')


def _parse_item_ids(item_ids_raw) -> List[str]:
    """Parse item IDs from various PostgreSQL return formats into a clean list of strings."""
    if not item_ids_raw:
        return []
    if isinstance(item_ids_raw, list):
        return [str(iid) for iid in item_ids_raw if iid is not None]
    if isinstance(item_ids_raw, str):
        # PostgreSQL array string like "{uuid1,uuid2,uuid3}"
        cleaned = item_ids_raw.strip('{}')
        return [iid.strip() for iid in cleaned.split(',') if iid.strip()] if cleaned else []
    return []


def item_to_response(item: Dict, base_url: str = "") -> Dict:
    """Convert database item to API response format."""
    semantic_data = item.get('semantic_data', {}) or {}
    
    category_mapping = {
        'top': 'Tops',
        'pants': 'Bottoms',
        'dress': 'Dresses',
        'outerwear': 'Outerwear',
        'shoes': 'Shoes',
        'accessories': 'Accessories'
    }
    
    category = item.get('category', 'Unknown')
    mapped_category = category_mapping.get(category.lower(), category)
    
    return {
        "id": str(item['item_id']),
        "userId": str(item['user_id']),
        "name": item.get('name') or semantic_data.get('description', f"{item.get('color', '')} {category}".strip()),
        "category": mapped_category,
        "subcategory": item.get('subcategory') or semantic_data.get('type', ''),
        "color": item.get('color') or semantic_data.get('primary_color', ''),
        "secondaryColor": semantic_data.get('secondary_color'),
        "pattern": semantic_data.get('pattern'),
        "brand": item.get('brand'),
        "size": item.get('size'),
        "material": item.get('material') or semantic_data.get('material'),
        "occasions": semantic_data.get('occasions', []),
        "seasons": [item.get('season')] if item.get('season') else [],
        "imageUrl": f"{base_url}/closet/items/{item['item_id']}/image",
        "thumbnailUrl": f"{base_url}/closet/items/{item['item_id']}/thumbnail",
        "purchaseDate": str(item['purchase_date']) if item.get('purchase_date') else None,
        "purchasePrice": float(item['purchase_price']) if item.get('purchase_price') else None,
        "notes": item.get('notes'),
        "wearCount": item.get('wear_count', 0) or 0,
        "lastWornDate": str(item['last_worn_date']) if item.get('last_worn_date') else None,
        "isFavorite": item.get('is_favorite', False) or False,
        "tags": semantic_data.get('tags', []) or [],
        "layerPosition": item.get('layer_position'),
        "createdAt": item['created_at'].isoformat() if item.get('created_at') else datetime.now(timezone.utc).isoformat(),
        "updatedAt": item['updated_at'].isoformat() if item.get('updated_at') else datetime.now(timezone.utc).isoformat()
    }


def outfit_to_response(outfit: Dict, items: List[Dict], base_url: str = "") -> Dict:
    """Convert database outfit to API response format."""
    context = outfit.get('context', {}) or {}
    
    # Generate preview image URL if preview exists
    preview_url = None
    detail_url = None
    if outfit.get('preview_image'):
        outfit_id = str(outfit['outfit_id'])
        preview_url = f"{base_url}/outfits/{outfit_id}/preview-image"
    if outfit.get('detail_image'):
        outfit_id = str(outfit['outfit_id'])
        detail_url = f"{base_url}/outfits/{outfit_id}/detail-image"
    
    return {
        "id": str(outfit['outfit_id']),
        "userId": str(outfit['user_id']),
        "name": outfit.get('name') or f"Outfit {str(outfit['outfit_id'])[:8]}",
        "items": [item_to_response(item, base_url) for item in items],
        "itemIds": [str(item['item_id']) for item in items],
        "occasion": outfit.get('event'),
        "season": outfit.get('season'),
        "weather": outfit.get('weather'),
        "notes": outfit.get('notes'),
        "rating": outfit.get('rating'),
        "wearCount": outfit.get('wear_count', 0) or 0,
        "lastWornDate": str(outfit['last_worn_date']) if outfit.get('last_worn_date') else None,
        "isFavorite": outfit.get('is_favorite', False) or False,
        "isGenerated": outfit.get('is_generated', False) or False,
        "tags": outfit.get('tags', []) or [],
        "previewImageUrl": preview_url,
        "detailImageUrl": detail_url,
        "createdAt": outfit['created_at'].isoformat() if outfit.get('created_at') else datetime.now(timezone.utc).isoformat(),
        "updatedAt": outfit['updated_at'].isoformat() if outfit.get('updated_at') else datetime.now(timezone.utc).isoformat()
    }


@router.get("", response_model=ApiResponse)
async def get_outfits(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    occasion: Optional[str] = None,
    season: Optional[str] = None,
    is_favorite: Optional[bool] = Query(None, alias="isFavorite"),
    tags: Optional[str] = None,
    sort_by: str = Query("createdAt", alias="sortBy"),
    sort_order: str = Query("desc", alias="sortOrder"),
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get paginated list of user's outfits.
    """
    # Build SQL-level filters
    filters = {}
    if occasion:
        filters['event'] = occasion
    if season:
        filters['season'] = season
    if is_favorite is not None:
        filters['is_favorite'] = is_favorite

    # Sort mapping
    sort_key_mapping = {
        'createdAt': 'created_at',
        'updatedAt': 'updated_at',
        'name': 'name',
        'rating': 'rating'
    }
    sql_sort_key = sort_key_mapping.get(sort_by, 'created_at')
    sql_sort_order = 'DESC' if sort_order.lower() == 'desc' else 'ASC'

    # When tags are provided we must filter in Python (JSONB array),
    # so fetch all SQL-filtered outfits first, then paginate after tag filtering.
    if tags:
        all_outfits = db.get_user_outfits(
            user_id=current_user["user_id"],
            limit=10000,
            offset=0,
            filters=filters,
            sort_by=sql_sort_key,
            sort_order=sql_sort_order,
        )
        tag_list = [t.strip() for t in tags.split(',')]
        all_outfits = [
            o for o in all_outfits
            if any(t in (o.get('tags') or []) for t in tag_list)
        ]
        total = len(all_outfits)
        total_pages = (total + limit - 1) // limit if total > 0 else 1
        offset = (page - 1) * limit
        outfits = all_outfits[offset:offset + limit]
    else:
        total = db.count_user_outfits(user_id=current_user["user_id"], filters=filters)
        total_pages = (total + limit - 1) // limit if total > 0 else 1
        offset = (page - 1) * limit
        outfits = db.get_user_outfits(
            user_id=current_user["user_id"],
            limit=limit,
            offset=offset,
            filters=filters,
            sort_by=sql_sort_key,
            sort_order=sql_sort_order,
        )

    # Collect all item IDs across outfits, then batch-fetch
    all_item_ids = []
    outfit_item_map = []  # list of (outfit, [item_id_str, ...])
    for outfit in outfits:
        item_ids = _parse_item_ids(outfit.get('item_ids'))
        outfit_item_map.append((outfit, item_ids))
        all_item_ids.extend(item_ids)

    # Single batch query instead of N+1
    items_by_id = db.get_items_batch(all_item_ids) if all_item_ids else {}

    response_outfits = []
    base_url = get_base_url()
    for outfit, item_ids in outfit_item_map:
        items = [items_by_id[iid] for iid in item_ids if iid in items_by_id]
        response_outfits.append(outfit_to_response(outfit, items, base_url))

    return {
        "success": True,
        "data": response_outfits,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": total_pages,
            "hasMore": page < total_pages
        }
    }


@router.get("/{outfit_id}/preview-image")
async def get_outfit_preview_image(
    outfit_id: str,
    current_user: dict = Depends(get_current_user)
) -> Response:
    """
    Get outfit preview image.
    """
    outfit = db.get_outfit(outfit_id)

    if not outfit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outfit not found"
        )

    # Verify ownership
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    preview_image = db.get_outfit_preview_image(outfit_id)
    
    if not preview_image:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Preview image not found"
        )
    
    return Response(
        content=preview_image,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"}
    )


@router.get("/{outfit_id}/detail-image")
async def get_outfit_detail_image(
    outfit_id: str,
    current_user: dict = Depends(get_current_user)
) -> Response:
    """Get outfit high-res detail image (900x1200)."""
    outfit = db.get_outfit(outfit_id)

    if not outfit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outfit not found")
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    detail_image = db.get_outfit_detail_image(outfit_id)

    if not detail_image:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Detail image not found")

    return Response(
        content=detail_image,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"}
    )


@router.get("/scheduled", response_model=ApiResponse)
async def get_scheduled_outfits(
    start_date: str = Query(..., alias="startDate"),
    end_date: str = Query(..., alias="endDate"),
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get outfits scheduled for a date range.
    """
    scheduled = scheduled_model.get_scheduled_outfits(
        user_id=current_user["user_id"],
        start_date=start_date,
        end_date=end_date
    )

    # Get full outfit details for each scheduled item
    result = []
    for sch in scheduled:
        outfit = db.get_outfit(sch['outfitId'])
        if outfit:
            item_ids = db.get_outfit_items(sch['outfitId'])
            items = [item for id in item_ids if (item := db.get_item(str(id))) is not None]

            result.append({
                "id": sch['id'],
                "outfitId": sch['outfitId'],
                "date": sch['date'],
                "outfit": outfit_to_response(outfit, items, get_base_url()),
                "occasion": sch.get('occasion'),
                "notes": sch.get('notes')
            })

    return {
        "success": True,
        "data": result
    }


@router.get("/{outfit_id}", response_model=ApiResponse)
async def get_outfit(
    outfit_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get a single outfit by ID.
    """
    outfit = db.get_outfit(outfit_id)
    
    if not outfit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outfit not found",
            headers={"X-Error-Code": "OUTFIT_NOT_FOUND"}
        )
    
    # Verify ownership
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # Get items
    item_ids = db.get_outfit_items(outfit_id)
    items = []
    for item_id in item_ids:
        item = db.get_item(str(item_id))
        if item:
            items.append(item)
    
    return {
        "success": True,
        "data": outfit_to_response(outfit, items, get_base_url())
    }


@router.post("", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def create_outfit_endpoint(
    request: CreateOutfitRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Create a new outfit manually.
    """
    # Verify all items belong to user and collect for preview generation
    items = []
    for item_id in request.item_ids:
        item = db.get_item(item_id, include_image=True)
        if not item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Item {item_id} not found",
                headers={"X-Error-Code": "ITEM_NOT_FOUND"}
            )
        if str(item['user_id']) != current_user["user_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied to one or more items"
            )
        items.append(item)
    
    # Generate preview images (thumbnail + detail)
    from methods.outfit_preview import generate_outfit_previews
    preview_image = None
    detail_image = None
    try:
        previews = generate_outfit_previews(items)
        preview_image = previews.get('thumbnail')
        detail_image = previews.get('detail')
        if preview_image:
            logger.info(f"Generated preview images: thumb={len(preview_image)}B, detail={len(detail_image) if detail_image else 0}B")
    except Exception as e:
        logger.error(f"Failed to generate preview images: {e}")
    
    # Derive layer_roles from each item's stored layer_position
    # (item_id → layer_position; fall back to category-based mapping)
    from services.clothing_taxonomy import derive_layer_position
    _cat_to_slot = {
        'outerwear': 'outer', 'top': 'base', 'pants': 'bottom',
        'skirt': 'bottom', 'shorts': 'bottom', 'dress': 'full',
        'shoes': 'feet', 'accessories': 'accent', 'bag': 'accent',
    }
    layer_roles = {
        str(item['item_id']): (
            item.get('layer_position')
            or derive_layer_position(
                item.get('category', 'top'),
                (item.get('semantic_data') or {}).get('type') or item.get('subcategory') or ''
            )
        )
        for item in items
    }
    
    # Create outfit with preview
    outfit_id = db.create_outfit(
        user_id=current_user["user_id"],
        item_ids=request.item_ids,
        event=request.occasion,
        context={
            "season": request.season,
            "weather": request.weather,
            "notes": request.notes,
            "tags": request.tags
        },
        preview_image=preview_image,
        detail_image=detail_image,
        layer_roles=layer_roles,
    )
    
    # Update additional fields
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE outfits 
            SET name = %s, season = %s, weather = %s, notes = %s, tags = %s,
                is_generated = %s, updated_at = %s
            WHERE outfit_id = %s
        """, (
            request.name, request.season, request.weather, request.notes,
            request.tags, False, datetime.now(timezone.utc), outfit_id
        ))
    
    # Get created outfit (items already fetched above)
    outfit = db.get_outfit(outfit_id)
    
    # Track feedback (outfit saved)
    try:
        context = request.occasion or None
        user_model.track_outfit_feedback(
            user_id=current_user["user_id"],
            outfit_id=outfit_id,
            action='save',
            context=context
        )
        logger.info(f"Tracked 'save' feedback for outfit {outfit_id}")
    except Exception as e:
        logger.error(f"Failed to track outfit feedback: {e}")

    # Update compatibility co-occurrence for all item pairs in this outfit
    try:
        from services.compatibility import update_co_occurrence
        edges_updated = update_co_occurrence(outfit_id, action='save', db=db, user_id=current_user["user_id"])
        logger.info(f"Updated {edges_updated} compatibility edges for outfit {outfit_id[:8]}")
    except Exception as e:
        logger.warning(f"Co-occurrence update failed (non-blocking): {e}")

    logger.info(f"Outfit created: {outfit_id} for user {current_user['email']}")
    
    return {
        "success": True,
        "data": outfit_to_response(outfit, items, get_base_url()),
        "message": "Outfit created successfully"
    }


@router.put("/{outfit_id}", response_model=ApiResponse)
async def update_outfit_endpoint(
    outfit_id: str,
    request: UpdateOutfitRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update an existing outfit.
    """
    outfit = db.get_outfit(outfit_id)
    
    if not outfit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outfit not found",
            headers={"X-Error-Code": "OUTFIT_NOT_FOUND"}
        )
    
    # Verify ownership
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # If updating items, verify ownership and collect items for layer derivation
    if request.item_ids:
        items_for_update = []
        for item_id in request.item_ids:
            item = db.get_item(item_id)
            if not item:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Item {item_id} not found"
                )
            if str(item['user_id']) != current_user["user_id"]:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to one or more items"
                )
            items_for_update.append(item)

        # Derive layer_roles from each item's stored layer_position
        from services.clothing_taxonomy import derive_layer_position
        layer_roles = {
            str(item['item_id']): (
                item.get('layer_position')
                or derive_layer_position(
                    item.get('category', 'top'),
                    (item.get('semantic_data') or {}).get('type') or item.get('subcategory') or ''
                )
            )
            for item in items_for_update
        }

        # Update outfit items (delete existing, add new with layer_roles)
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM outfit_items WHERE outfit_id = %s", (outfit_id,))
            for position, item_id in enumerate(request.item_ids, start=1):
                role = layer_roles.get(str(item_id))
                cursor.execute(
                    "INSERT INTO outfit_items (outfit_id, item_id, position, layer_role) VALUES (%s, %s, %s, %s)",
                    (outfit_id, item_id, position, role)
                )
    
    # Update outfit fields
    updates = []
    params = []
    
    if request.name is not None:
        updates.append("name = %s")
        params.append(request.name)
    
    if request.occasion is not None:
        updates.append("event = %s")
        params.append(request.occasion)
    
    if request.season is not None:
        updates.append("season = %s")
        params.append(request.season)
    
    if request.weather is not None:
        updates.append("weather = %s")
        params.append(request.weather)
    
    if request.notes is not None:
        updates.append("notes = %s")
        params.append(request.notes)
    
    if request.tags is not None:
        updates.append("tags = %s")
        params.append(request.tags)
    
    updates.append("updated_at = %s")
    params.append(datetime.now(timezone.utc))
    params.append(outfit_id)
    
    if updates:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE outfits SET {', '.join(updates)} WHERE outfit_id = %s",
                params
            )
    
    # Get updated outfit
    updated_outfit = db.get_outfit(outfit_id)
    item_ids = db.get_outfit_items(outfit_id)
    items_map = db.get_items_batch([str(id) for id in item_ids]) if item_ids else {}
    items = [items_map[str(id)] for id in item_ids if str(id) in items_map]
    
    logger.info(f"Outfit updated: {outfit_id}")
    
    return {
        "success": True,
        "data": outfit_to_response(updated_outfit, items, get_base_url()),
        "message": "Outfit updated successfully"
    }


@router.delete("/{outfit_id}", response_model=ApiResponse)
async def delete_outfit(
    outfit_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Delete an outfit.
    """
    outfit = db.get_outfit(outfit_id)
    
    if not outfit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outfit not found",
            headers={"X-Error-Code": "OUTFIT_NOT_FOUND"}
        )
    
    # Verify ownership
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # Track feedback before deletion
    try:
        context = outfit.get('event') or None
        user_model.track_outfit_feedback(
            user_id=current_user["user_id"],
            outfit_id=outfit_id,
            action='reject',
            context=context
        )
        logger.info(f"Tracked 'reject' feedback for outfit {outfit_id}")
    except Exception as e:
        logger.error(f"Failed to track outfit feedback: {e}")

    # Update compatibility co-occurrence before deletion.
    # Only apply a reject penalty when the outfit was explicitly rated low (1-2★).
    # Plain deletion is often housekeeping (accidentally saved, donated items, etc.)
    # and injecting -0.03 noise for every delete would contaminate co-occurrence signal.
    try:
        from services.compatibility import update_co_occurrence
        outfit_rating = outfit.get('rating')
        if outfit_rating is not None and outfit_rating <= 2:
            edges_updated = update_co_occurrence(outfit_id, action='reject', db=db, user_id=current_user["user_id"])
            logger.info(f"Rating {outfit_rating}★ delete → reject co-occurrence, updated {edges_updated} edges for outfit {outfit_id[:8]}")
        else:
            logger.debug(f"Delete without low rating (rating={outfit_rating}) — skipping co-occurrence reject penalty")
    except Exception as e:
        logger.warning(f"Co-occurrence update failed (non-blocking): {e}")

    db.delete_outfit(outfit_id, user_id=current_user["user_id"])

    logger.info(f"Outfit deleted: {outfit_id}")
    
    return {
        "success": True,
        "message": "Outfit deleted successfully"
    }


@router.post("/{outfit_id}/favorite", response_model=ApiResponse)
async def toggle_outfit_favorite(
    outfit_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Toggle favorite status for an outfit.
    """
    outfit = db.get_outfit(outfit_id)
    
    if not outfit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outfit not found",
            headers={"X-Error-Code": "OUTFIT_NOT_FOUND"}
        )
    
    # Verify ownership
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # Toggle favorite
    new_favorite = not (outfit.get('is_favorite', False) or False)
    
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE outfits SET is_favorite = %s, updated_at = %s WHERE outfit_id = %s",
            (new_favorite, datetime.now(timezone.utc), outfit_id)
        )
    
    # Track feedback if favorited (not unfavorited)
    if new_favorite:
        try:
            context = outfit.get('event') or None
            user_model.track_outfit_feedback(
                user_id=current_user["user_id"],
                outfit_id=outfit_id,
                action='like',
                context=context
            )
            logger.info(f"Tracked 'like' feedback for outfit {outfit_id}")
        except Exception as e:
            logger.error(f"Failed to track outfit feedback: {e}")

        # Update compatibility co-occurrence for liked outfit
        try:
            from services.compatibility import update_co_occurrence
            edges_updated = update_co_occurrence(outfit_id, action='like', db=db, user_id=current_user["user_id"])
            logger.info(f"Updated {edges_updated} compatibility edges for outfit {outfit_id[:8]}")
        except Exception as e:
            logger.warning(f"Co-occurrence update failed (non-blocking): {e}")

    # Get updated outfit
    updated_outfit = db.get_outfit(outfit_id)
    item_ids = db.get_outfit_items(outfit_id)
    items_map = db.get_items_batch([str(id) for id in item_ids]) if item_ids else {}
    items = [items_map[str(id)] for id in item_ids if str(id) in items_map]
    
    return {
        "success": True,
        "data": outfit_to_response(updated_outfit, items, get_base_url())
    }


@router.post("/{outfit_id}/rate", response_model=ApiResponse)
async def rate_outfit(
    outfit_id: str,
    request: RateOutfitRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Rate an outfit.
    """
    outfit = db.get_outfit(outfit_id)
    
    if not outfit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outfit not found",
            headers={"X-Error-Code": "OUTFIT_NOT_FOUND"}
        )
    
    # Verify ownership
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # Update rating
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE outfits SET rating = %s, updated_at = %s WHERE outfit_id = %s",
            (request.rating, datetime.now(timezone.utc), outfit_id)
        )

    # Map star rating to co-occurrence signal: 4-5★ = like, 1-2★ = reject
    try:
        from services.compatibility import update_co_occurrence
        co_action = 'like' if request.rating >= 4 else ('reject' if request.rating <= 2 else None)
        if co_action:
            edges_updated = update_co_occurrence(outfit_id, action=co_action, db=db, user_id=current_user["user_id"])
            logger.info(f"Rating {request.rating}★ → co_action={co_action}, updated {edges_updated} edges for outfit {outfit_id[:8]}")
    except Exception as e:
        logger.warning(f"Co-occurrence update from rating failed (non-blocking): {e}")

    # Get updated outfit
    updated_outfit = db.get_outfit(outfit_id)
    item_ids = db.get_outfit_items(outfit_id)
    items_map = db.get_items_batch([str(id) for id in item_ids]) if item_ids else {}
    items = [items_map[str(id)] for id in item_ids if str(id) in items_map]
    
    return {
        "success": True,
        "data": outfit_to_response(updated_outfit, items, get_base_url())
    }


@router.post("/{outfit_id}/outcome", response_model=ApiResponse)
async def record_outfit_outcome(
    outfit_id: str,
    request: OutcomeRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Record outfit outcome (wore/saved/rejected/tweaked).
    Feeds into Taste Ledger for personalization.
    Idempotent: one outcome per outfit per day (DB constraint).
    """
    try:
        uuid.UUID(outfit_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid outfit_id format")

    user_id = current_user["user_id"]

    outfit = db.get_outfit(outfit_id)
    if not outfit:
        raise HTTPException(status_code=404, detail="Outfit not found")
    if str(outfit['user_id']) != user_id:
        raise HTTPException(status_code=403, detail="Not authorized to access this outfit")

    # 1. Insert into outfit_outcomes table (idempotent via daily unique constraint)
    inserted = db.insert_outcome(user_id, outfit_id, request.outcome, request.notes)
    if not inserted:
        # Duplicate for today — treat as idempotent success
        logger.info(f"Duplicate outcome for outfit {outfit_id[:8]} today — idempotent skip")
        return {
            "success": True,
            "data": {"outfit_id": outfit_id, "outcome": request.outcome, "duplicate": True}
        }

    # 2. Update outfit record (wear_count, last_worn_date) for 'wore'
    if request.outcome == "wore":
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE outfits
                SET wear_count = COALESCE(wear_count, 0) + 1,
                    last_worn_date = CURRENT_DATE,
                    updated_at = CURRENT_TIMESTAMP
                WHERE outfit_id = %s AND user_id = %s
            """, (outfit_id, user_id))

    # 3. Record in outfit_feedback table (reuse existing infrastructure)
    try:
        feedback_type_map = {
            "wore": "like", "saved": "save",
            "rejected": "reject", "tweaked": "dislike"
        }
        user_model.track_outfit_feedback(
            user_id=user_id,
            outfit_id=outfit_id,
            action=feedback_type_map[request.outcome],
            context=request.notes
        )
    except Exception as e:
        logger.warning(f"Outfit feedback tracking failed (non-blocking): {e}")

    # 4. Rebuild denormalized outcomes summary in user_style_dna
    try:
        db.rebuild_outcomes_summary(user_id)
    except Exception as e:
        logger.warning(f"Outcomes summary rebuild failed (non-blocking): {e}")

    # 5. Update co-occurrence graph
    try:
        from services.compatibility import update_co_occurrence
        co_action = 'like' if request.outcome in ('wore', 'saved') else 'reject'
        update_co_occurrence(outfit_id, action=co_action, db=db, user_id=user_id)
    except Exception as e:
        logger.warning(f"Co-occurrence update from outcome failed (non-blocking): {e}")

    # 6. Extract rejection reasons for taste ledger (rejections with notes only)
    # Skip bare rejections that carry no extractable signal
    if (request.outcome == 'rejected' and request.notes):
        from methods.rejection_extractor import (
            extract_rejection_reason, CONFIDENCE_TASTE_WRITE_THRESHOLD,
            CONFIDENCE_AUDIT_ONLY_FLOOR, BARE_REJECTIONS, get_extraction_client,
        )
        if request.notes.lower().strip() not in BARE_REJECTIONS:
            try:
                llm_client = get_extraction_client()

                # Fetch full item details (name, category, color) for LLM context —
                # get_outfit_items returns only IDs, which produce garbage prompts.
                outfit_with_items = db.get_outfit_with_items(outfit_id)
                if outfit_with_items and outfit_with_items.get("items"):
                    outfit_items = outfit_with_items["items"]
                else:
                    outfit_items = db.get_outfit_items(outfit_id) or []

                taste_str = db.get_taste_context(user_id)
                rejection_data = await extract_rejection_reason(
                    llm_client, request.notes,
                    outfit_context={
                        "outfit_items": outfit_items,
                        "occasion": outfit.get("occasion", "") if outfit else "",
                    },
                    existing_taste=taste_str,
                )
                confidence = rejection_data.get("confidence", 0) if rejection_data else 0
                if confidence >= CONFIDENCE_AUDIT_ONLY_FLOOR:
                    db.update_outcome_rejection_reason(user_id, outfit_id, rejection_data)
                    if (confidence >= CONFIDENCE_TASTE_WRITE_THRESHOLD
                            and rejection_data.get("taste_signals")):
                        db.upsert_taste_extraction(user_id, rejection_data["taste_signals"])
            except Exception as e:
                logger.warning(f"Rejection extraction failed (non-blocking): {e}")

    return {
        "success": True,
        "data": {"outfit_id": outfit_id, "outcome": request.outcome}
    }


@router.post("/generate", response_model=ApiResponse)
async def generate_outfit(
    request: GenerateOutfitRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    AI-Powered Outfit Generation - Core feature for Mira AI.
    
    Generates outfit suggestions based on occasion, weather, and preferences.
    """
    # Rate limiting: 20 requests per minute
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"generate:{current_user['user_id']}", limit=20, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many generation requests",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time),
                "X-Error-Code": "RATE_LIMITED"
            }
        )
    
    try:
        suggestions = []
        
        # Get user's active closet items (excludes archived/offboarding/removed)
        user_items = db.get_active_items(user_id=current_user["user_id"])
        
        if not user_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No items in closet to generate outfits from"
            )
        
        # Prepare preferences
        style = None
        color_prefs = None
        exclude_ids = None
        include_ids = None
        
        if request.preferences:
            style = request.preferences.style
            color_prefs = request.preferences.color_palette
            exclude_ids = request.preferences.exclude_item_ids
            include_ids = request.preferences.include_item_ids
        
        # Determine season from weather/temperature
        season = None
        if request.weather:
            weather_to_season = {
                'sunny': 'summer',
                'hot': 'summer',
                'cold': 'winter',
                'rainy': 'fall'
            }
            season = weather_to_season.get(request.weather.lower())
        
        # Phase 2: Load styling profile once before loop (not per-outfit)
        # Reuse existing DB instances to avoid redundant connections
        base_profile = {
            "style_preferences": {"style": style} if style else {},
            "color_preferences": {"palette": color_prefs} if color_prefs else {}
        }
        
        if USE_STYLING_PROFILE:
            styling_data = load_styling_profile(
                current_user["user_id"],
                db=closet_db,
                user_model=user_model
            )
            if styling_data.get("has_profile"):
                base_profile["style_dials"] = styling_data.get("style_dials")
                base_profile["color_palette"] = styling_data.get("color_palette")
                base_profile["fit_preferences"] = styling_data.get("fit_preferences")
                base_profile["taste_profile"] = styling_data.get("taste_profile")
        
        # Generate multiple outfit suggestions
        for i in range(min(request.count, 5)):
            try:
                # Build a natural language prompt from the request parameters
                prompt_parts = []
                if request.occasion:
                    prompt_parts.append(f"outfit for {request.occasion}")
                if style:
                    prompt_parts.append(f"in {style} style")
                if season:
                    prompt_parts.append(f"for {season}")
                if request.weather:
                    prompt_parts.append(f"in {request.weather} weather")
                
                user_prompt = " ".join(prompt_parts) if prompt_parts else "casual outfit"
                
                # Use existing generation method (synchronous, run in thread pool)
                import asyncio
                loop = asyncio.get_event_loop()
                result = await loop.run_in_executor(
                    None,
                    lambda: create_outfit(
                        user_id=current_user["user_id"],
                        user_prompt=user_prompt,
                        seed_items=include_ids or [],
                        top_n_candidates=3,
                        user_profile=base_profile
                    )
                )
                
                if result and not result.get('error') and result.get('items'):
                    # result['items'] is a list of full item dicts (see generation.py Step 6.5)
                    outfit_items = result['items']
                    item_ids = [str(item.get('item_id')) for item in outfit_items]
                    
                    # Get full item details from database
                    # Merge layer_roles back so layer_position is always present
                    _layer_roles = result.get('layer_roles', {})
                    items = []
                    for item_id in item_ids:
                        item = db.get_item(item_id)
                        if item:
                            if not item.get('layer_position') and item_id in _layer_roles:
                                item = dict(item)
                                item['layer_position'] = _layer_roles[item_id]
                            items.append(item)
                    
                    if items:
                        # Create temporary outfit response
                        suggestion = {
                            "outfit": {
                                "id": str(uuid.uuid4()),
                                "userId": current_user["user_id"],
                                "name": f"{request.occasion} Outfit {i+1}",
                                "items": [item_to_response(item) for item in items],
                                "itemIds": item_ids,
                                "occasion": request.occasion,
                                "season": season,
                                "weather": request.weather,
                                "isGenerated": True,
                                "isFavorite": False,
                                "wearCount": 0,
                                "tags": [],
                                "createdAt": datetime.now(timezone.utc).isoformat(),
                                "updatedAt": datetime.now(timezone.utc).isoformat()
                            },
                            "matchScore": result.get('score', 0.8) * 100,
                            "reasoning": result.get('reasoning', 'AI-generated outfit based on your preferences'),
                            "styleNotes": ', '.join(result.get('strengths', [])) if result.get('strengths') else f'Great choice for {request.occasion}!',
                            "alternatives": {},
                            "gapsDetected": result.get('gaps_detected', []),
                            "gapMessage": (
                                result['gaps_detected'][0]['message']
                                if result.get('gaps_detected') else None
                            ),
                        }
                        suggestions.append(suggestion)
                        
            except Exception as e:
                logger.warning(f"Failed to generate outfit {i+1}: {e}")
                continue
        
        # If no suggestions generated, create a basic one from available items
        if not suggestions:
            # Simple fallback: pick random items
            import random
            tops = [i for i in user_items if i.get('category', '').lower() in ['top', 'top', 'shirt']]
            bottoms = [i for i in user_items if i.get('category', '').lower() in ['pants', 'bottoms', 'jeans', 'skirt']]
            
            if tops and bottoms:
                top = random.choice(tops)
                bottom = random.choice(bottoms)
                
                suggestion = {
                    "outfit": {
                        "id": str(uuid.uuid4()),
                        "userId": current_user["user_id"],
                        "name": f"{request.occasion} Outfit",
                        "items": [item_to_response(top), item_to_response(bottom)],
                        "itemIds": [str(top['item_id']), str(bottom['item_id'])],
                        "occasion": request.occasion,
                        "isGenerated": True,
                        "isFavorite": False,
                        "wearCount": 0,
                        "tags": [],
                        "createdAt": datetime.now(timezone.utc).isoformat(),
                        "updatedAt": datetime.now(timezone.utc).isoformat()
                    },
                    "matchScore": 70,
                    "reasoning": "Basic outfit suggestion from your closet",
                    "styleNotes": f"A simple combination for {request.occasion}",
                    "alternatives": {}
                }
                suggestions.append(suggestion)
        
        return {
            "success": True,
            "data": {
                "suggestions": suggestions,
                "styleAdvice": f"For {request.occasion}, consider coordinating colors and maintaining a cohesive style."
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Outfit generation failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Outfit generation failed",
            headers={"X-Error-Code": "AI_SERVICE_ERROR"}
        )


@router.post("/randomize", response_model=ApiResponse)
async def randomize_outfit(
    request: RandomizeOutfitRequest = None,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get a random outfit suggestion.
    """
    import random
    
    # Get user's active items (excludes archived/offboarding/removed)
    user_items = db.get_active_items(user_id=current_user["user_id"])
    
    if not user_items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No items in closet"
        )
    
    # Filter by constraints
    constraints = request.constraints if request else {}
    occasion = constraints.get('occasion')
    season = constraints.get('season')
    exclude_recently_worn = constraints.get('excludeRecentlyWorn', False)
    recent_days = constraints.get('recentDays', 7)
    
    # Apply filters
    filtered_items = user_items
    
    if season:
        filtered_items = [
            i for i in filtered_items
            if i.get('season') == season or not i.get('season')
        ]
    
    if exclude_recently_worn:
        cutoff_date = date.today() - timedelta(days=recent_days)
        filtered_items = [
            i for i in filtered_items
            if not i.get('last_worn_date') or i['last_worn_date'] < cutoff_date
        ]
    
    # Group by canonical category (clothing_taxonomy.py: top, pants, skirt, dress, shoes, bag, accessories)
    tops = [i for i in filtered_items if i.get('category') == 'top']
    bottoms = [i for i in filtered_items if i.get('category') in ('pants', 'skirt')]
    dresses = [i for i in filtered_items if i.get('category') == 'dress']
    shoes = [i for i in filtered_items if i.get('category') == 'shoes']
    accessories = [i for i in filtered_items if i.get('category') == 'accessories']

    # Required slots: top + bottom, OR dress
    outfit_items = []
    if dresses and (not tops or not bottoms or random.random() < 0.3):
        outfit_items.append(random.choice(dresses))
    elif tops and bottoms:
        outfit_items.append(random.choice(tops))
        outfit_items.append(random.choice(bottoms))
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Not enough items for a random outfit"
        )

    # Optional slots: shoes and accessories when available
    if shoes:
        outfit_items.append(random.choice(shoes))
    if accessories:
        outfit_items.append(random.choice(accessories))

    # Create response
    outfit_response = {
        "id": str(uuid.uuid4()),
        "userId": current_user["user_id"],
        "name": "Random Outfit",
        "items": [item_to_response(i) for i in outfit_items],
        "itemIds": [str(i['item_id']) for i in outfit_items],
        "occasion": occasion,
        "season": season,
        "isGenerated": True,
        "isFavorite": False,
        "wearCount": 0,
        "tags": [],
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "updatedAt": datetime.now(timezone.utc).isoformat()
    }
    
    return {
        "success": True,
        "data": outfit_response
    }



@router.post("/schedule", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def schedule_outfit(
    request: ScheduleOutfitRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Schedule an outfit for a specific date.
    """
    # Verify outfit exists and belongs to user
    outfit = db.get_outfit(request.outfit_id)
    
    if not outfit:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outfit not found",
            headers={"X-Error-Code": "OUTFIT_NOT_FOUND"}
        )
    
    if str(outfit['user_id']) != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # Schedule the outfit
    try:
        scheduled = scheduled_model.schedule_outfit(
            user_id=current_user["user_id"],
            outfit_id=request.outfit_id,
            date=request.date,
            occasion=request.occasion,
            notes=request.notes
        )
    except Exception as e:
        # Catch duplicate scheduling (unique constraint on user_id, scheduled_date, outfit_id)
        from psycopg2.errors import UniqueViolation
        if isinstance(getattr(e, '__cause__', None), UniqueViolation) or 'unique' in str(e).lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This outfit is already scheduled for this date"
            )
        raise
    
    # Get full outfit details
    item_ids = db.get_outfit_items(request.outfit_id)
    items = [item for id in item_ids if (item := db.get_item(str(id))) is not None]
    
    return {
        "success": True,
        "data": {
            "id": scheduled['id'],
            "outfitId": scheduled['outfitId'],
            "date": scheduled['date'],
            "outfit": outfit_to_response(outfit, items, get_base_url()),
            "occasion": scheduled.get('occasion'),
            "notes": scheduled.get('notes')
        },
        "message": "Outfit scheduled successfully"
    }


@router.delete("/schedule/{schedule_id}", response_model=ApiResponse)
async def delete_scheduled_outfit(
    schedule_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Remove a scheduled outfit.
    """
    deleted = scheduled_model.delete_scheduled_outfit(schedule_id, user_id=current_user["user_id"])
    
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled outfit not found"
        )
    
    return {
        "success": True,
        "message": "Schedule removed"
    }


# Import timedelta for date calculations
from datetime import timedelta
import base64


# ============================================
# VISUALIZATION ENDPOINTS
# ============================================

@router.post("/visualize", response_model=VisualizeOutfitResponse)
async def visualize_outfit_endpoint(
    request: VisualizeOutfitRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Generate a visualization of an outfit on a mannequin.

    Takes garment images (base64) and composites them onto a mannequin
    using AI image generation.
    """
    logger.info(f"Visualization request: {len(request.garments)} garments (user: {current_user.get('user_id') if current_user else 'anonymous'})")
    
    if not request.garments:
        return {
            "success": False,
            "image": None,
            "error": "No garments provided"
        }
    
    # Convert to format expected by visualization method
    garment_data = [
        {"image": g.image, "category": g.category}
        for g in request.garments
    ]
    
    # Generate visualization using the method
    result = visualize_outfit(
        garment_images=garment_data,
        mannequin_gender=request.mannequin_gender,
        mannequin_body_type=request.mannequin_body_type
    )
    
    if not result["success"]:
        logger.error(f"Visualization failed: {result['error']}")
        return {
            "success": False,
            "image": None,
            "error": result["error"]
        }
    
    logger.info(f"Visualization successful: {len(result['image_bytes'])} bytes")
    return {
        "success": True,
        "image": result["image"],
        "error": None
    }


@router.post("/visualize-items", response_model=VisualizeOutfitResponse)
async def visualize_outfit_by_items(
    request: VisualizeOutfitByItemsRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Generate a visualization of an outfit using item IDs.
    
    This endpoint fetches the images from the database and generates
    a visualization without requiring the client to send base64 images.
    More efficient than /visualize endpoint for mobile clients.
    """
    import base64
    
    logger.info(f"Visualization by items request: {len(request.item_ids)} items (user: {current_user.get('user_id')})")
    
    # Validate item count
    if len(request.item_ids) > 10:
        return {
            "success": False,
            "image": None,
            "error": "Too many items. Maximum 10 items allowed for visualization."
        }
    
    # Fetch items from database
    try:
        items_data = []
        for item_id in request.item_ids:
            item = db.get_item(item_id)
            if not item:
                logger.warning(f"Item not found: {item_id}")
                continue
            
            # Verify item belongs to user
            if str(item.get('user_id')) != str(current_user.get('user_id')):
                logger.warning(f"Item {item_id} does not belong to user {current_user.get('user_id')}")
                continue
            
            # Get item image
            image_bytes = db.get_item_display_image(item_id) or db.get_item_image(item_id)
            if not image_bytes:
                logger.warning(f"No image found for item {item_id}")
                continue
            
            # Convert to base64
            image_base64 = base64.b64encode(bytes(image_bytes)).decode('utf-8')
            
            # Map category to visualization format
            category_mapping = {
                'top': 'top',
                'pants': 'pants',
                'dress': 'dress',
                'outerwear': 'outerwear',
                'shoes': 'shoes',
                'accessories': 'accessories',
                'skirt': 'skirt',
                'shorts': 'pants'
            }
            
            category = item.get('category', 'top')
            mapped_category = category_mapping.get(category.lower(), 'top')
            
            items_data.append({
                "image": image_base64,
                "category": mapped_category
            })
        
        if not items_data:
            return {
                "success": False,
                "image": None,
                "error": "No valid items found. Please check item IDs and try again."
            }
        
        logger.info(f"Fetched {len(items_data)} items from database, generating visualization...")
        
        # Generate visualization using the method
        result = visualize_outfit(
            garment_images=items_data,
            mannequin_gender=request.mannequin_gender,
            mannequin_body_type=request.mannequin_body_type
        )
        
        if not result["success"]:
            logger.error(f"Visualization failed: {result['error']}")
            return {
                "success": False,
                "image": None,
                "error": result["error"]
            }
        
        logger.info(f"Visualization successful: {len(result['image_bytes'])} bytes")
        return {
            "success": True,
            "image": result["image"],
            "error": None
        }
        
    except Exception as e:
        logger.error(f"Error in visualization by items: {str(e)}", exc_info=True)
        return {
            "success": False,
            "image": None,
            "error": "Visualization failed. Please try again."
        }
