"""
Post-Onboarding Bridge API Routes

Handles outfit generation and item swaps using the mock closet,
allowing new users to experience Eura's styling before adding their own clothes.
"""

import logging
from typing import Dict, Any, Optional, List
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status, Depends
from pydantic import BaseModel, Field

from api.auth import get_current_user, rate_limiter
from services.storage.closet_db import ClosetDatabase
from methods.generation import create_outfit, suggest_complementary_items
from methods.retrieval import count_active_items, get_item_by_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/bridge", tags=["Bridge"])

db = ClosetDatabase()

# Mock closet uses a dedicated user_id — all retrieval functions scope by user_id,
# so passing this UUID queries mock items with zero schema changes.
MOCK_CLOSET_USER_ID = '00000000-0000-0000-0000-000000000000'


# --- Request/Response Models ---

class BridgeOutfitRequest(BaseModel):
    color_palette: Dict[str, Any] = Field(
        ..., description="User's color palette: season, undertone, best_colors, avoid_colors"
    )
    gender: str = Field(
        ..., description="'womenswear' | 'menswear' | 'both-fluid'"
    )
    aesthetic_picks: List[str] = Field(
        ..., description="1-3 aesthetic identifiers from style screen"
    )
    occasion: str = Field(
        default="casual", description="Occasion for the outfit"
    )
    pinterest_keywords: Optional[List[str]] = Field(
        default=None, description="Optional Pinterest-derived style keywords"
    )


class BridgeSwapRequest(BaseModel):
    current_outfit_item_ids: List[str] = Field(
        ..., description="Item IDs in the current outfit"
    )
    swap_out_item_id: str = Field(
        ..., description="Item ID to replace"
    )
    color_palette: Dict[str, Any] = Field(
        ..., description="User's color palette"
    )
    gender: str = Field(
        ..., description="'womenswear' | 'menswear' | 'both-fluid'"
    )
    aesthetic_picks: List[str] = Field(
        ..., description="Aesthetic identifiers"
    )
    occasion: Optional[str] = Field(
        default=None, description="If changing scenario"
    )


def _build_generation_prompt(
    palette: Dict[str, Any],
    gender: str,
    aesthetics: List[str],
    occasion: str,
    pinterest_keywords: Optional[List[str]] = None,
) -> str:
    """Build a natural-language prompt for create_outfit from bridge parameters."""
    season = palette.get('season', '')
    best_colors = palette.get('best_colors', [])

    # Core request
    parts = [f"Style a {occasion} outfit"]

    # Gender context
    if gender == 'womenswear':
        parts.append("for women")
    elif gender == 'menswear':
        parts.append("for men")
    else:
        parts.append("gender-fluid styling")

    # Aesthetic direction
    if aesthetics:
        parts.append(f"with a {', '.join(aesthetics)} aesthetic")

    # Color guidance from palette
    if best_colors:
        color_str = ', '.join(best_colors[:4])
        parts.append(f"using colors like {color_str}")

    if season:
        parts.append(f"(color season: {season})")

    # Pinterest enrichment
    if pinterest_keywords:
        parts.append(f"inspired by: {', '.join(pinterest_keywords[:5])}")

    return '. '.join(parts) + '.'


def _build_user_profile(
    palette: Dict[str, Any],
    gender: str,
    aesthetics: List[str],
) -> Dict[str, Any]:
    """Build user_profile dict for create_outfit's scoring boost."""
    return {
        'style_preferences': {
            'aesthetics': aesthetics,
            'gender': gender,
        },
        'color_preferences': {
            'season': palette.get('season'),
            'undertone': palette.get('undertone'),
            'best_colors': palette.get('best_colors', []),
            'avoid_colors': palette.get('avoid_colors', []),
            'depth': palette.get('depth'),
            'chroma': palette.get('chroma'),
        },
    }


def _format_outfit_response(result: Dict) -> Dict[str, Any]:
    """Format create_outfit result into bridge response shape."""
    if 'error' in result:
        return {'error': result['error']}

    items = []
    for item in result.get('items', []):
        item_id = item.get('item_id', '')
        items.append({
            'id': item_id,
            'category': item.get('category', ''),
            'color': item.get('color', ''),
            'name': item.get('name', item.get('item_type', '')),
            'style': item.get('style', ''),
            'imageUrl': f'/closet/items/{item_id}/image' if item_id else None,
            'role': item.get('role', 'suggested'),
            'layer_position': item.get('layer_position', ''),
        })

    return {
        'outfit_id': result.get('outfit_id', ''),
        'items': items,
        'matchScore': result.get('score', 0.8) * 100,
        'reasoning': result.get('reasoning', ''),
        'strengths': result.get('strengths', []),
        'improvements': result.get('improvements', []),
    }


# --- Endpoints ---

@router.post("/generate-outfit")
async def generate_bridge_outfit(
    request: BridgeOutfitRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Generate an outfit from mock closet items, personalized to user's
    palette + gender + aesthetic picks. Used during post-onboarding bridge.
    """
    user_id = current_user["user_id"]

    # Rate limit: 20 generations per minute during bridge
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"bridge_generate:{user_id}", limit=20, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many bridge outfit requests",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time),
            },
        )

    logger.info(f"Bridge generate-outfit for user {user_id[:8]}, "
                f"gender={request.gender}, aesthetics={request.aesthetic_picks}, "
                f"occasion={request.occasion}")

    prompt = _build_generation_prompt(
        palette=request.color_palette,
        gender=request.gender,
        aesthetics=request.aesthetic_picks,
        occasion=request.occasion,
        pinterest_keywords=request.pinterest_keywords,
    )

    user_profile = _build_user_profile(
        palette=request.color_palette,
        gender=request.gender,
        aesthetics=request.aesthetic_picks,
    )

    try:
        result = create_outfit(
            user_id=MOCK_CLOSET_USER_ID,
            user_prompt=prompt,
            user_profile=user_profile,
            top_n_candidates=3,
        )
    except Exception as e:
        logger.error(f"Bridge outfit generation failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Outfit generation failed",
        )

    if 'error' in result:
        logger.warning(f"Bridge generation returned error: {result['error']}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=result['error'],
        )

    formatted = _format_outfit_response(result)

    return {"success": True, "data": formatted, "error": None}


@router.post("/swap-item")
async def swap_bridge_item(
    request: BridgeSwapRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Swap one item in a mock closet outfit. Eura auto-picks the best alternative.
    For scenario changes (occasion provided), does a full regeneration with an anchor.
    """
    user_id = current_user["user_id"]

    # Rate limit: 30 swaps per minute
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"bridge_swap:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many swap requests",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time),
            },
        )

    logger.info(f"Bridge swap-item for user {user_id[:8]}, "
                f"swapping out {request.swap_out_item_id[:8]}")

    # Get the item being swapped out to know its category/layer
    swap_out_item = get_item_by_id(request.swap_out_item_id, include_embedding=True)
    if not swap_out_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item to swap not found",
        )

    swap_category = swap_out_item.get('category', '')

    # If occasion is provided, this is a scenario change — full regeneration
    if request.occasion:
        logger.info(f"Scenario change to '{request.occasion}' — full regeneration")

        # Keep one anchor item from the current outfit (not the swapped-out one)
        remaining_ids = [
            iid for iid in request.current_outfit_item_ids
            if iid != request.swap_out_item_id
        ]
        anchor_id = remaining_ids[0] if remaining_ids else None

        prompt = _build_generation_prompt(
            palette=request.color_palette,
            gender=request.gender,
            aesthetics=request.aesthetic_picks,
            occasion=request.occasion,
        )
        user_profile = _build_user_profile(
            palette=request.color_palette,
            gender=request.gender,
            aesthetics=request.aesthetic_picks,
        )

        try:
            result = create_outfit(
                user_id=MOCK_CLOSET_USER_ID,
                user_prompt=prompt,
                seed_items=[anchor_id] if anchor_id else [],
                anchor={"type": "item", "item_id": anchor_id} if anchor_id else None,
                user_profile=user_profile,
                top_n_candidates=3,
            )
        except Exception as e:
            logger.error(f"Bridge scenario change failed: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Scenario change failed",
            )

        if 'error' in result:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=result['error'],
            )

        formatted = _format_outfit_response(result)
        formatted['comment'] = _scenario_comment(request.occasion)

        return {"success": True, "data": formatted, "error": None}

    # Standard item swap — use suggest_complementary_items
    try:
        suggestions = suggest_complementary_items(
            seed_item_id=request.swap_out_item_id,
            user_id=MOCK_CLOSET_USER_ID,
            category=swap_category,
            top_k=3,
        )
    except Exception as e:
        logger.error(f"Bridge item swap failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Item swap failed",
        )

    if 'error' in suggestions:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=suggestions['error'],
        )

    swap_suggestions = suggestions.get('suggestions', [])

    # Filter out items already in the outfit
    available = [
        s for s in swap_suggestions
        if s.get('item_id') not in request.current_outfit_item_ids
    ]

    if not available:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No alternative items available for swap",
        )

    new_item_data = available[0]
    new_item_id = new_item_data.get('item_id', '')

    # Build updated outfit item list
    updated_items = []
    for iid in request.current_outfit_item_ids:
        if iid == request.swap_out_item_id:
            updated_items.append({
                'id': new_item_id,
                'category': new_item_data.get('category', swap_category),
                'color': new_item_data.get('color', ''),
                'name': new_item_data.get('name', new_item_data.get('item_type', '')),
                'style': new_item_data.get('style', ''),
                'imageUrl': f'/closet/items/{new_item_id}/image' if new_item_id else None,
                'role': 'suggested',
                'layer_position': new_item_data.get('layer_position', ''),
            })
        else:
            # Keep existing item — fetch its details
            existing = get_item_by_id(iid)
            if existing:
                updated_items.append({
                    'id': iid,
                    'category': existing.get('category', ''),
                    'color': existing.get('color', ''),
                    'name': existing.get('name', existing.get('item_type', '')),
                    'style': existing.get('style', ''),
                    'imageUrl': f'/closet/items/{iid}/image' if iid else None,
                    'role': 'seed',
                    'layer_position': existing.get('layer_position', ''),
                })

    comment = _swap_comment(swap_category, new_item_data)

    return {
        "success": True,
        "data": {
            "swappedItem": {
                'id': new_item_id,
                'category': new_item_data.get('category', swap_category),
                'color': new_item_data.get('color', ''),
                'name': new_item_data.get('name', ''),
                'imageUrl': f'/closet/items/{new_item_id}/image' if new_item_id else None,
            },
            "updatedOutfit": {
                "items": updated_items,
            },
            "comment": comment,
        },
        "error": None,
    }


def _swap_comment(category: str, new_item: Dict) -> str:
    """Generate Eura's one-line comment about a swap."""
    color = new_item.get('color', '')
    style = new_item.get('style', '')

    templates = [
        f"That {color} {category} shifts the whole mood — more grounded now.",
        f"Better. The {color} plays nicer with everything else here.",
        f"Good call swapping that — this {style} piece ties it together.",
        f"This one works. The {color} connects to the rest of the palette.",
    ]

    # Simple deterministic pick based on item id hash
    item_id = new_item.get('item_id', '')
    idx = hash(item_id) % len(templates)
    return templates[idx]


def _scenario_comment(occasion: str) -> str:
    """Generate Eura's comment about a scenario change."""
    comments = {
        'casual': "Dialed it down — this feels easy but still intentional.",
        'date night': "Date-ready. Just enough effort to look like you didn't try too hard.",
        'work': "Professional but still you. No costume vibes.",
        'dress it up': "Stepped it up — this could go to dinner or an event.",
        'formal': "Clean and elevated. You'll stand out without trying.",
        'weekend': "Weekend mode. Comfortable but put-together.",
    }
    return comments.get(
        occasion.lower(),
        f"Restyled for {occasion} — let me know what you think."
    )
