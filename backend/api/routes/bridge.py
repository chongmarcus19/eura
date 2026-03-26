"""
Post-Onboarding Bridge API — generates outfits from a mock closet
so new users experience Eura's styling before adding their own clothes.
"""

import asyncio
import logging
import os
import random
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from api.auth import get_current_user, decode_token, rate_limiter
from services.storage.closet_db import ClosetDatabase
from methods.generation import create_outfit, suggest_complementary_items

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/bridge", tags=["Bridge"])
db = ClosetDatabase()

# Mock closet user — the pre-populated closet used for post-onboarding demos.
MOCK_CLOSET_USER_ID = "53aecb24-7674-4459-9901-82e2e87841e5"


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------

class ColorPalette(BaseModel):
    season: str
    undertone: str
    best_colors: List[str] = Field(default_factory=list, alias="bestColors")
    avoid_colors: List[str] = Field(default_factory=list, alias="avoidColors")
    depth: Optional[str] = None
    chroma: Optional[str] = None

    model_config = ConfigDict(populate_by_name=True)


class BridgeOutfitRequest(BaseModel):
    color_palette: ColorPalette = Field(alias="colorPalette")
    gender: str
    aesthetic_picks: List[str] = Field(alias="aestheticPicks")
    occasion: str = "casual"
    pinterest_keywords: Optional[List[str]] = Field(default=None, alias="pinterestKeywords")

    model_config = ConfigDict(populate_by_name=True)


class BridgeSwapRequest(BaseModel):
    current_outfit_item_ids: List[str] = Field(alias="currentOutfitItemIds")
    swap_out_item_id: str = Field(alias="swapOutItemId")
    color_palette: ColorPalette = Field(alias="colorPalette")
    gender: str
    aesthetic_picks: List[str] = Field(alias="aestheticPicks")
    occasion: Optional[str] = None

    model_config = ConfigDict(populate_by_name=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_base_url() -> str:
    return os.getenv("PUBLIC_API_URL", "https://api.eura.style")


def _item_to_bridge_response(item: Dict, role: str = "suggested") -> Dict:
    """Slim item dict tailored to the bridge frontend contract."""
    sd = item.get("semantic_data", {}) or {}
    # Prefer display_name for the label (concise) but use description for
    # the detailed stylist-quality name shown on the outfit card.
    display = sd.get("display_name") or ""
    desc = sd.get("description") or ""
    # Use description if available (richer), truncated to first sentence.
    if desc:
        name = desc.split(".")[0].strip()
        # Remove leading "A " / "An " for cleaner labels
        for prefix in ("A pair of ", "A ", "An "):
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        # Capitalize first letter and cap length
        name = name[0].upper() + name[1:] if name else display
        if len(name) > 50:
            name = name[:47].rsplit(" ", 1)[0] + "..."
    else:
        name = display
    return {
        "id": str(item["item_id"]),
        "category": item.get("category", ""),
        "color": item.get("color") or sd.get("primary_color", ""),
        "name": name or item.get("name", ""),
        "style": item.get("style", ""),
        "imageUrl": f"/bridge/items/{item['item_id']}/image",
        "role": role,
        "layer_position": item.get("layer_position", ""),
    }


def _build_generation_prompt(
    palette: ColorPalette,
    gender: str,
    aesthetics: List[str],
    occasion: str,
    pinterest_keywords: Optional[List[str]] = None,
) -> str:
    """Build a natural-language prompt from the user's onboarding data.

    Includes 'cool weather' hint so the pipeline targets 4-5 items
    (base + bottom + shoes + outer layer, optionally an accessory)
    instead of the bare-minimum 3 for 'Mild'.
    """
    # Include gender context so the LLM styles appropriately
    gender_hint = ""
    if gender == "womenswear":
        gender_hint = "women's "
    elif gender == "menswear":
        gender_hint = "men's "

    parts = [f"complete {gender_hint}{occasion} outfit for cool weather"]

    if aesthetics:
        if len(aesthetics) == 1:
            parts.append(f"in {aesthetics[0]} style")
        else:
            parts.append(f"blending {' and '.join(aesthetics)} style")

    if palette.best_colors:
        top = palette.best_colors[:3]
        parts.append(f"featuring {', '.join(top)} tones")

    parts.append("with a layered look including an accessory")

    if pinterest_keywords:
        parts.append(f"inspired by {', '.join(pinterest_keywords[:3])}")

    return " ".join(parts)


def _get_excluded_ids_for_gender(gender: str) -> List[str]:
    """
    Return item IDs from the mock closet that do NOT match the user's gender.
    Used as excluded_item_ids in create_outfit / suggest_complementary_items
    so the generation pipeline never sees wrong-gender items.
    """
    if gender == "both-fluid":
        return []

    target = "male" if gender == "menswear" else "female"
    all_items = db.get_user_items(MOCK_CLOSET_USER_ID)
    excluded = []
    for item in all_items:
        sd = item.get("semantic_data", {}) or {}
        tag = sd.get("gender_tag", "")
        if tag and tag != target and tag != "unisex":
            excluded.append(str(item["item_id"]))
    return excluded


def _get_aesthetic_excluded_ids(
    gender: str, aesthetics: List[str], gender_excluded: List[str]
) -> List[str]:
    """
    Exclude items that don't match ANY of the requested aesthetics.

    Uses the `aesthetics` array in semantic_data (populated by
    update_mock_closet_aesthetics.py). Only excludes items that have
    aesthetics tags but none overlap with the request. Items with no
    aesthetics tags are kept (safe fallback for untagged items).

    Items already excluded by gender are skipped (already excluded).
    """
    if not aesthetics:
        return list(gender_excluded)

    gender_set = set(gender_excluded)
    requested = {a.lower() for a in aesthetics}
    all_items = db.get_user_items(MOCK_CLOSET_USER_ID)
    excluded = list(gender_excluded)

    for item in all_items:
        item_id = str(item["item_id"])
        if item_id in gender_set:
            continue  # Already excluded

        sd = item.get("semantic_data", {}) or {}
        item_aesthetics = {a.lower() for a in (sd.get("aesthetics") or [])}

        # Only exclude if the item HAS aesthetic tags but none match
        if item_aesthetics and not (item_aesthetics & requested):
            excluded.append(item_id)

    return excluded


def _deduplicate_outfit_items(items: List[Dict]) -> List[Dict]:
    """Remove duplicate items from outfit (same item_id appearing twice)."""
    seen = set()
    deduped = []
    for item in items:
        item_id = str(item.get("item_id", ""))
        if item_id not in seen:
            seen.add(item_id)
            deduped.append(item)
    return deduped


def _ensure_accessory(
    outfit_items: List[Dict], excluded_ids: List[str], gender: str
) -> List[Dict]:
    """
    If the outfit has no accessory/bag, try to add one from the mock closet.
    Picks the first available accessory not already excluded or in the outfit.
    """
    has_accessory = any(
        it.get("category") in ("accessories", "bag")
        or it.get("layer_position") == "accent"
        for it in outfit_items
    )
    if has_accessory:
        return outfit_items

    excluded_set = set(excluded_ids)
    outfit_ids = {str(it.get("item_id", "")) for it in outfit_items}

    all_items = db.get_user_items(MOCK_CLOSET_USER_ID)
    candidates = [
        it for it in all_items
        if it.get("category") in ("accessories", "bag")
        and str(it["item_id"]) not in excluded_set
        and str(it["item_id"]) not in outfit_ids
    ]

    if candidates:
        # Pick a random accessory for variety
        pick = random.choice(candidates)
        outfit_items = list(outfit_items) + [pick]
        logger.info(
            f"[BRIDGE] Added accessory: {pick.get('semantic_data', {}).get('display_name', '?')}"
        )

    return outfit_items


# ---------------------------------------------------------------------------
# POST /bridge/generate-outfit
# ---------------------------------------------------------------------------

@router.post("/generate-outfit")
async def generate_bridge_outfit(
    request: BridgeOutfitRequest,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Generate an outfit from the mock closet, personalized to the user's
    color palette, gender, and aesthetic picks.
    """
    user_id = current_user["user_id"]

    # Rate limit: 10 per minute
    is_limited, _, reset_time = rate_limiter.is_rate_limited(
        f"bridge_gen:{user_id}", limit=10, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many bridge outfit requests",
            headers={"X-Error-Code": "RATE_LIMITED"},
        )

    try:
        prompt = _build_generation_prompt(
            request.color_palette,
            request.gender,
            request.aesthetic_picks,
            request.occasion,
            request.pinterest_keywords,
        )

        # Build user_profile for the scoring pipeline.
        # `preferred_style` is what score_item_against_targets uses for
        # style alignment scoring — set it to the primary aesthetic pick.
        user_profile = {
            "style_preferences": {
                "style": request.aesthetic_picks[0] if request.aesthetic_picks else "",
                "preferred_style": request.aesthetic_picks[0] if request.aesthetic_picks else "",
                "aesthetics": request.aesthetic_picks,
                "gender": request.gender,
            },
            "color_preferences": {
                "palette": request.color_palette.best_colors,
                "avoid": request.color_palette.avoid_colors,
                "best_colors": request.color_palette.best_colors,
            },
        }

        # Exclude items: wrong gender + wrong aesthetic
        gender_excluded = _get_excluded_ids_for_gender(request.gender)
        excluded_ids = _get_aesthetic_excluded_ids(
            request.gender, request.aesthetic_picks, gender_excluded
        )

        logger.info(
            f"[BRIDGE:{user_id[:8]}] Generating outfit — "
            f"gender={request.gender}, aesthetics={request.aesthetic_picks}, "
            f"occasion={request.occasion}, prompt='{prompt}', "
            f"excluded={len(gender_excluded)} gender + "
            f"{len(excluded_ids) - len(gender_excluded)} aesthetic = "
            f"{len(excluded_ids)} total excluded"
        )

        result = await create_outfit(
            user_id=MOCK_CLOSET_USER_ID,
            user_prompt=prompt,
            seed_items=[],
            top_n_candidates=3,
            user_profile=user_profile,
            excluded_item_ids=excluded_ids,
        )

        if not result or result.get("error") or not result.get("items"):
            err = result.get("error", "No outfit generated") if result else "Generation returned None"
            logger.warning(f"[BRIDGE:{user_id[:8]}] Generation failed: {err}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Outfit generation failed: {err}",
            )

        # Post-process: remove any excluded items that leaked through the pipeline
        excluded_set = set(excluded_ids)
        outfit_items = [
            it for it in result["items"]
            if str(it.get("item_id", "")) not in excluded_set
        ]

        # Post-process: deduplicate items
        outfit_items = _deduplicate_outfit_items(outfit_items)

        # Post-process: ensure at least one accessory
        outfit_items = _ensure_accessory(outfit_items, excluded_ids, request.gender)

        item_ids = [str(it.get("item_id")) for it in outfit_items]
        layer_roles = result.get("layer_roles", {})

        items_response = []
        for item_id in item_ids:
            item = db.get_item(item_id)
            if item:
                if not item.get("layer_position") and item_id in layer_roles:
                    item = dict(item)
                    item["layer_position"] = layer_roles[item_id]
                items_response.append(_item_to_bridge_response(item, "suggested"))

        data = {
            "outfit_id": str(uuid.uuid4()),
            "items": items_response,
            "matchScore": min((result.get("score", 7) or 7) * 10, 100),
            "reasoning": result.get("reasoning", "Styled to match your color palette and aesthetic."),
            "strengths": result.get("strengths", []),
            "improvements": result.get("improvements", []),
        }

        logger.info(
            f"[BRIDGE:{user_id[:8]}] Generated outfit with {len(items_response)} items, "
            f"score={data['matchScore']:.0f}"
        )

        return {"success": True, "data": data}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[BRIDGE:{user_id[:8]}] Unexpected error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Bridge outfit generation failed",
        )


# ---------------------------------------------------------------------------
# POST /bridge/swap-item
# ---------------------------------------------------------------------------

@router.post("/swap-item")
async def swap_bridge_item(
    request: BridgeSwapRequest,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Swap one item in a mock closet outfit. Eura picks the best replacement
    from the same category, considering the remaining outfit context.
    """
    user_id = current_user["user_id"]

    # Rate limit: 20 per minute
    is_limited, _, reset_time = rate_limiter.is_rate_limited(
        f"bridge_swap:{user_id}", limit=20, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many swap requests",
            headers={"X-Error-Code": "RATE_LIMITED"},
        )

    try:
        swap_out_id = request.swap_out_item_id

        # Get the item being swapped out to know its category
        swap_out_item = db.get_item(swap_out_id)
        if not swap_out_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item to swap not found",
            )

        swap_category = swap_out_item.get("category", "top")

        # Remaining item IDs (everything except the swapped-out item)
        remaining_ids = [
            iid for iid in request.current_outfit_item_ids if iid != swap_out_id
        ]

        logger.info(
            f"[BRIDGE:{user_id[:8]}] Swapping item {swap_out_id[:8]} "
            f"(category={swap_category}), {len(remaining_ids)} remaining items"
        )

        # Use suggest_complementary_items to find a replacement
        # It needs a seed item — use the first remaining item as the seed
        seed_id = remaining_ids[0] if remaining_ids else None

        # Exclude wrong-gender items from swap candidates
        excluded_ids = _get_excluded_ids_for_gender(request.gender)
        excluded_set = set(excluded_ids)

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: suggest_complementary_items(
                seed_item_id=seed_id,
                user_id=MOCK_CLOSET_USER_ID,
                category=swap_category,
                top_k=5,
            ),
        )

        suggestions = result.get("suggestions", []) if result else []

        # Filter out items already in the outfit AND wrong-gender items
        all_outfit_ids = set(request.current_outfit_item_ids)
        candidates = [
            s for s in suggestions
            if str(s.get("item_id")) not in all_outfit_ids
            and str(s.get("item_id")) not in excluded_set
        ]

        if not candidates:
            # Fallback: get any item from same category in mock closet
            fallback_items = db.get_user_items(
                user_id=MOCK_CLOSET_USER_ID,
                category=swap_category,
            )
            candidates = [
                {"item_id": str(it["item_id"])}
                for it in fallback_items
                if str(it["item_id"]) not in all_outfit_ids
                and str(it["item_id"]) not in excluded_set
            ]

        if not candidates:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No alternative items available for this category",
            )

        # Pick the top candidate
        new_item_id = str(candidates[0]["item_id"])
        new_item = db.get_item(new_item_id)
        if not new_item:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not retrieve replacement item",
            )

        # Build updated outfit items list
        updated_items = []
        for iid in request.current_outfit_item_ids:
            if iid == swap_out_id:
                updated_items.append(_item_to_bridge_response(new_item, "suggested"))
            else:
                existing = db.get_item(iid)
                if existing:
                    updated_items.append(_item_to_bridge_response(existing, "seed"))

        # Build a contextual swap comment
        sd = new_item.get("semantic_data", {}) or {}
        new_name = sd.get("display_name") or new_item.get("name") or f"{new_item.get('color', '')} {swap_category}"
        swap_comments = [
            f"Swapped in {new_name} — keeps the palette but shifts the energy.",
            f"Went with {new_name}. Plays better with the rest of the outfit.",
            f"{new_name} — this changes the feel a bit but it works.",
        ]
        comment = random.choice(swap_comments)

        data = {
            "swappedItem": {
                "id": str(new_item["item_id"]),
                "category": new_item.get("category", ""),
                "color": new_item.get("color", ""),
                "name": new_name,
                "imageUrl": f"/bridge/items/{new_item['item_id']}/image",
            },
            "updatedOutfit": {
                "items": updated_items,
            },
            "comment": comment,
        }

        logger.info(
            f"[BRIDGE:{user_id[:8]}] Swapped {swap_out_id[:8]} → {new_item_id[:8]} "
            f"({swap_category})"
        )

        return {"success": True, "data": data}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[BRIDGE:{user_id[:8]}] Swap error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Bridge item swap failed",
        )


# ---------------------------------------------------------------------------
# Image endpoint — serves mock closet item images without ownership check
# ---------------------------------------------------------------------------

@router.get("/items/{item_id}/image")
async def get_bridge_item_image(
    item_id: str,
    token: str = Query(None),
    transparent: bool = Query(False),
    request: Request = None,
):
    """
    Get the display image for a mock closet item.
    Only serves items belonging to the mock closet user — prevents
    bypassing ownership checks on real user items.

    ?transparent=true → returns original PNG with transparent background
    (for editorial outfit card rendering on dark backgrounds).
    """
    # Authenticate
    current_user = None
    tok = token
    if not tok:
        auth_header = request.headers.get("Authorization") if request else None
        if auth_header and auth_header.startswith("Bearer "):
            tok = auth_header.replace("Bearer ", "")
    if tok:
        try:
            payload = decode_token(tok)
            current_user = {"user_id": payload.get("sub")}
        except Exception:
            raise HTTPException(status_code=401, detail="Invalid token")
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    item = db.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    # Only serve mock closet items — never bypass ownership for real items
    if str(item["user_id"]) != MOCK_CLOSET_USER_ID:
        raise HTTPException(status_code=403, detail="Access denied")

    # Redirect to S3 if URL available
    if transparent:
        s3_url = item.get("image_url")
    else:
        s3_url = item.get("display_image_url") or item.get("image_url")

    if s3_url:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url=s3_url, status_code=302)

    # Fallback to DB blobs (legacy items without S3)
    if transparent:
        image_data = db.get_item_image(item_id)
        media_type = "image/png"
    else:
        display = db.get_item_display_image(item_id)
        if display:
            image_data = display
            media_type = "image/jpeg"
        else:
            image_data = db.get_item_image(item_id)
            media_type = "image/png"

    if not image_data:
        raise HTTPException(status_code=404, detail="Image not found")

    return Response(content=bytes(image_data), media_type=media_type)


# ---------------------------------------------------------------------------
# TTS endpoint — synthesize Eura's voice for bridge text
# ---------------------------------------------------------------------------

class BridgeTTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)

    model_config = ConfigDict(populate_by_name=True)


@router.post("/tts")
async def bridge_tts(
    request: BridgeTTSRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Synthesize speech for bridge text using OpenAI TTS (nova voice).
    Returns MP3 audio bytes. Used for style read and Eura comments
    during the post-onboarding bridge.
    """
    user_id = current_user["user_id"]

    # Rate limit: 30 per minute
    is_limited, _, _ = rate_limiter.is_rate_limited(
        f"bridge_tts:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many TTS requests",
        )

    # Strip whitespace — min_length=1 catches empty strings but not " "
    clean_text = request.text.strip()
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Text must not be empty or whitespace-only",
        )

    try:
        from openai import OpenAI, APITimeoutError, RateLimitError, APIConnectionError, InternalServerError
        from services.llm.openai_client import _MAX_RETRIES, _BACKOFF_BASE

        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=20.0)

        # OpenAI TTS is synchronous — run in executor with retry for transient failures
        loop = asyncio.get_event_loop()
        last_exc = None
        for attempt in range(_MAX_RETRIES):
            try:
                response = await loop.run_in_executor(
                    None,
                    lambda: client.audio.speech.create(
                        model="tts-1",
                        voice="nova",
                        input=clean_text,
                        response_format="mp3",
                        speed=0.95,
                    ),
                )
                break
            except (RateLimitError, InternalServerError, APITimeoutError, APIConnectionError) as e:
                last_exc = e
                if attempt < _MAX_RETRIES - 1:
                    wait = _BACKOFF_BASE * (2 ** attempt)
                    logger.warning(f"[BRIDGE:{user_id[:8]}] TTS transient error (attempt {attempt + 1}): {e}")
                    await asyncio.sleep(wait)
                else:
                    raise

        audio_bytes = response.content
        logger.info(
            f"[BRIDGE:{user_id[:8]}] TTS generated {len(audio_bytes)} bytes "
            f"for {len(request.text)} chars"
        )

        return Response(content=audio_bytes, media_type="audio/mpeg")

    except Exception as e:
        logger.error(f"[BRIDGE:{user_id[:8]}] TTS error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="TTS generation failed",
        )


# ---------------------------------------------------------------------------
# Collage endpoint — flat-lay collage of bridge outfit items
# ---------------------------------------------------------------------------

class BridgeVisualizeRequest(BaseModel):
    item_ids: List[str] = Field(alias="itemIds")
    gender: str = "menswear"

    model_config = ConfigDict(populate_by_name=True)


@router.post("/visualize")
async def visualize_bridge_outfit(
    request: BridgeVisualizeRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Generate a flat-lay collage of a bridge outfit.
    Uses the deterministic collage renderer (no API calls).
    Returns base64 PNG image data.
    """
    import base64

    user_id = current_user["user_id"]

    try:
        collage_items = []

        for item_id in request.item_ids:
            item = db.get_item(item_id)
            if not item:
                continue

            # Only mock closet items
            if str(item["user_id"]) != MOCK_CLOSET_USER_ID:
                continue

            # Use raw segmented image (PNG with transparency) for best compositing
            # Prefer S3 URL, fall back to DB blob
            from utils.image_utils import get_image_bytes_from_item
            image_bytes = get_image_bytes_from_item(item, prefer_original=True)
            if not image_bytes:
                image_bytes = db.get_item_image(item_id)
            if not image_bytes:
                image_bytes = db.get_item_display_image(item_id)
            if not image_bytes:
                continue

            collage_items.append({
                "image_data": bytes(image_bytes),
                "category": item.get("category", "top"),
                "subcategory": item.get("subcategory"),
                "layer_position": item.get("layer_position"),
            })

        if not collage_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No valid items found for collage",
            )

        logger.info(f"[BRIDGE:{user_id[:8]}] Generating collage for {len(collage_items)} items")

        from services.visualization.collage import generate_collage

        loop = asyncio.get_event_loop()
        png_bytes = await loop.run_in_executor(
            None,
            lambda: generate_collage(collage_items, canvas_size=(900, 1200)),
        )

        image_base64 = base64.b64encode(png_bytes).decode("utf-8")

        logger.info(f"[BRIDGE:{user_id[:8]}] Collage complete: {len(png_bytes)} bytes")
        return {
            "success": True,
            "data": {
                "image": image_base64,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[BRIDGE:{user_id[:8]}] Collage error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Bridge collage generation failed",
        )
