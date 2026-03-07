"""
Conversation and AI routes for Mira API.
Handles chat conversations, voice input, and style advice.
"""

from fastapi import APIRouter, HTTPException, status, Depends, Query, UploadFile, File
from typing import Dict, Any, Optional, List
from datetime import datetime
import logging
import json
from cachetools import TTLCache
import uuid
from pathlib import Path
import sys

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from api.schemas import (
    ApiResponse, StartConversationRequest, SendMessageRequest,
    StyleAdviceRequest
)
from api.auth import get_current_user, rate_limiter
from api.models import ConversationModel
from controller.mira_controller import MiraController
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/conversation", tags=["Conversation/AI"])

# Initialize models
conversation_model = ConversationModel()

# Cache for active controllers
_controllers: TTLCache = TTLCache(maxsize=100, ttl=900)


def get_or_create_controller(user_id: str, session_id: Optional[str] = None) -> MiraController:
    """Get or create a MiraController for a user session.

    When creating a fresh controller for an existing conversation,
    hydrate conversation_history from DB so Eura has full context.
    """
    key = f"{user_id}:{session_id}" if session_id else user_id

    if key not in _controllers:
        controller = MiraController(user_id=user_id, session_id=session_id)

        # Hydrate conversation history from DB if this is an existing conversation
        if session_id:
            try:
                db_messages = conversation_model.get_messages(session_id)
                # Build exchanges from user/assistant message pairs
                pairs = []
                i = 0
                while i < len(db_messages):
                    msg = db_messages[i]
                    if msg.get("role") == "user":
                        # Look for the next assistant message
                        assistant_msg = None
                        if i + 1 < len(db_messages) and db_messages[i + 1].get("role") == "assistant":
                            assistant_msg = db_messages[i + 1]
                            i += 2
                        else:
                            i += 1
                            continue
                        pairs.append({
                            'user': msg.get("content", ""),
                            'mira': assistant_msg.get("content", ""),
                            'timestamp': msg.get("timestamp", datetime.now()),
                            'intents': []
                        })
                    else:
                        i += 1

                # Load all pairs (session_state.add_to_history trims to 5, but
                # we set directly to keep the most recent exchanges)
                if pairs:
                    controller.state.conversation_history = pairs[-10:]  # Keep last 10 for richer context
                    logger.info(f"[TextMode] Hydrated {len(controller.state.conversation_history)} exchanges from DB for conversation {session_id[:8]}")
            except Exception as e:
                logger.warning(f"[TextMode] Failed to hydrate history: {e}")

        _controllers[key] = controller

    return _controllers[key]


def _normalize_outfit_items(candidate: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalize items from a single outfit candidate."""
    items = candidate.get("items") or candidate.get("suggestions") or []
    if not isinstance(items, list):
        return []
    normalized: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = item.get("item_id")
        if not item_id:
            continue
        image_b64 = item.get("image_base64") or item.get("image") or None
        semantic = item.get("semantic_data")
        semantic = semantic if isinstance(semantic, dict) else {}
        display_name = (
            semantic.get("display_name")
            or item.get("display_name")
            or f"{item.get('color', '')} {item.get('category', 'item')}".strip()
        )
        description = semantic.get("description") or item.get("description") or display_name
        normalized.append({
            "item_id": item_id,
            "category": item.get("category", "item"),
            "color": item.get("color", "unknown"),
            "display_name": display_name,
            "description": description,
            "image": image_b64,
        })
    return normalized


def _extract_outfit_payload(data: Any) -> Optional[Dict[str, Any]]:
    """
    Normalize controller result data into a frontend-friendly outfit payload.
    Returns None when no outfit/suggestion items are present.

    Multi-outfit: returns {"outfits": [{"label": ..., "items": [...], "score": ..., "reasoning": ...}, ...]}
    Single outfit: returns {"items": [...], "score": ..., "reasoning": ...}
    """
    # Multi-outfit response: {'outfits': [outfit1, outfit2, ...], 'count': N}
    if isinstance(data, dict) and "outfits" in data and isinstance(data["outfits"], list):
        labels = ['Option A', 'Option B', 'Option C', 'Option D', 'Option E']
        outfit_groups = []
        for i, outfit in enumerate(data["outfits"]):
            if not isinstance(outfit, dict):
                continue
            items = _normalize_outfit_items(outfit)
            if items:
                outfit_groups.append({
                    "label": labels[i] if i < len(labels) else f"Option {i+1}",
                    "items": items,
                    "score": outfit.get("score", 0),
                    "reasoning": outfit.get("reasoning", ""),
                })
        if len(outfit_groups) > 1:
            return {"outfits": outfit_groups}
        elif len(outfit_groups) == 1:
            # Only one valid outfit — return as single
            return outfit_groups[0]
        return None

    # Single outfit or list of responses
    candidates: List[Dict[str, Any]] = []
    if isinstance(data, dict):
        candidates.append(data)
    elif isinstance(data, list):
        candidates.extend([d for d in data if isinstance(d, dict)])

    for candidate in candidates:
        normalized = _normalize_outfit_items(candidate)
        if normalized:
            return {
                "items": normalized,
                "score": candidate.get("score", 0),
                "reasoning": candidate.get("reasoning", ""),
            }

    return None


def _backfill_outfit_images(data: Any, user_id: str = None) -> None:
    """
    Backfill missing image_base64 on outfit items by fetching from DB.
    The controller fetches display_image_data but some items may lack it.
    This falls back to raw image_data so items aren't silently dropped.
    Mutates items in-place.
    """
    import base64
    if not isinstance(data, dict):
        return
    items = data.get("items") or data.get("suggestions") or []
    if not isinstance(items, list):
        return

    # Log what the controller provided
    for i, item in enumerate(items):
        if isinstance(item, dict):
            has_img = bool(item.get("image_base64") or item.get("image"))
            logger.info(f"[TextMode] Item {i}: id={str(item.get('item_id', '?'))[:8]} has_image={has_img}")

    # Collect item_ids that need images
    needs_image = [
        item for item in items
        if isinstance(item, dict)
        and item.get("item_id")
        and not (item.get("image_base64") or item.get("image"))
    ]
    if not needs_image:
        logger.info(f"[TextMode] All {len(items)} items already have images, no backfill needed")
        return

    logger.info(f"[TextMode] {len(needs_image)}/{len(items)} items need image backfill")

    try:
        db = ClosetDatabase()
        # Convert all IDs to strings for consistent lookup
        item_ids = [str(item["item_id"]) for item in needs_image]
        items_batch = db.get_items_batch(item_ids, include_images=True, user_id=user_id)
        logger.info(f"[TextMode] DB batch returned {len(items_batch)} items for {len(item_ids)} IDs")

        backfilled = 0
        for item in needs_image:
            item_id_str = str(item["item_id"])
            db_item = items_batch.get(item_id_str)
            if not db_item:
                logger.warning(f"[TextMode] Item {item_id_str[:8]} not found in DB batch")
                continue
            img = db_item.get("display_image_data") or db_item.get("image_data")
            if img:
                item["image_base64"] = base64.b64encode(img if isinstance(img, bytes) else bytes(img)).decode("utf-8")
                backfilled += 1
            else:
                logger.warning(f"[TextMode] Item {item_id_str[:8]} has no image data in DB")

        logger.info(f"[TextMode] Backfilled {backfilled}/{len(needs_image)} items with images")
    except Exception as e:
        logger.error(f"[TextMode] Image backfill failed: {e}", exc_info=True)


@router.post("/start", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def start_conversation(
    request: StartConversationRequest = None,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Start a new conversation with Eura AI.
    
    Creates a new conversation session and returns a personalized greeting.
    """
    # Extract context
    context = None
    if request and request.context:
        context = {
            "currentOutfit": request.context.current_outfit,
            "occasion": request.context.occasion,
            "location": request.context.location,
            "weather": request.context.weather.model_dump() if request.context.weather else None
        }
    
    # Create conversation in database
    conversation = conversation_model.create_conversation(
        user_id=current_user["user_id"],
        context=context
    )
    if not conversation or "id" not in conversation:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create conversation"
        )

    # Get or create controller
    controller = get_or_create_controller(
        user_id=current_user["user_id"],
        session_id=conversation["id"]
    )
    
    # Generate personalized greeting
    greeting = "Hi! I'm Eura, your stylist. What are we working with today?"
    
    if context:
        if context.get("occasion"):
            greeting = f"Hey! Planning for {context['occasion']} \u2014 I'm on it. What are you thinking?"
        elif context.get("weather"):
            weather = context["weather"]
            if weather.get("condition"):
                greeting = f"Hi! It's looking {weather['condition'].lower()} out there. Let me help you dress appropriately while still looking great!"
    
    # Add greeting message to conversation
    greeting_message = conversation_model.add_message(
        conversation_id=conversation["id"],
        role="assistant",
        content=greeting
    )
    
    # Process initial message if provided
    if request and request.initial_message:
        # Add user message
        user_message = conversation_model.add_message(
            conversation_id=conversation["id"],
            role="user",
            content=request.initial_message
        )
        
        # Get AI response
        try:
            response = await controller.process_user_request(request.initial_message)
            
            # Add assistant response
            assistant_message = conversation_model.add_message(
                conversation_id=conversation["id"],
                role="assistant",
                content=response
            )
            
            conversation["messages"] = [greeting_message, user_message, assistant_message]
        except Exception as e:
            logger.error(f"Failed to process initial message: {e}")
            conversation["messages"] = [greeting_message]
    else:
        conversation["messages"] = [greeting_message]
    
    return {
        "success": True,
        "data": {
            "conversation": conversation,
            "greeting": greeting
        }
    }


@router.get("/history", response_model=ApiResponse)
async def get_conversation_history(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get user's conversation history.
    """
    conversations = conversation_model.get_user_conversations(
        user_id=current_user["user_id"],
        page=page,
        limit=limit
    )

    return {
        "success": True,
        "data": conversations,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": len(conversations),
            "totalPages": 1,
            "hasMore": len(conversations) == limit
        }
    }


@router.post("/{conversation_id}/message", response_model=ApiResponse)
async def send_message(
    conversation_id: str,
    request: SendMessageRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Send a text message in a conversation.
    """
    # Rate limiting: 100 requests per minute
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"message:{current_user['user_id']}", limit=100, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many messages",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time)
            }
        )
    
    # Verify conversation exists and belongs to user
    conversation = conversation_model.get_conversation(conversation_id)
    
    if not conversation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found"
        )
    
    if conversation["userId"] != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # Add user message
    user_message = conversation_model.add_message(
        conversation_id=conversation_id,
        role="user",
        content=request.content,
        attachments=[a.model_dump() for a in request.attachments] if request.attachments else None
    )
    
    # Get or create controller
    controller = get_or_create_controller(
        user_id=current_user["user_id"],
        session_id=conversation_id
    )
    
    # Touch activity so session doesn't appear expired (prevents
    # clear_temporary_state from wiping the frame we're about to set)
    controller.state.touch()

    # Process attachments if any
    if request.attachments:
        for attachment in request.attachments:
            if attachment.type == "image":
                try:
                    import base64
                    image_bytes = base64.b64decode(attachment.data)
                    controller.set_frame(image_bytes)
                except Exception as e:
                    logger.warning(f"Failed to process image attachment: {e}")
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid image attachment: could not decode base64 data"
                    )
    
    # Build content with image context hint for intent classifier
    has_image = request.attachments and any(a.type == "image" for a in request.attachments)
    content_for_controller = request.content
    if has_image:
        content_for_controller = f"[User attached a photo] {request.content}"

    # Get AI response
    try:
        result = await controller.process_user_request(
            content_for_controller,
            return_full_result=True,
        )
        response_text = result.get("response") if isinstance(result, dict) else str(result)
        response_text = str(response_text or "")
        response_data = result.get("data") if isinstance(result, dict) else None
        
        # Parse response for suggestions and actions
        suggestions = None
        actions = None
        attachments = None

        _backfill_outfit_images(response_data, user_id=current_user["user_id"])
        outfit_payload = _extract_outfit_payload(response_data)
        if response_data is not None:
            data_type = type(response_data).__name__
            data_keys = list(response_data.keys()) if isinstance(response_data, dict) else f"len={len(response_data)}" if isinstance(response_data, list) else "N/A"
            logger.info(f"[TextMode] response_data type={data_type}, keys={data_keys}, outfit_payload={'found' if outfit_payload else 'None'}")
        else:
            logger.info("[TextMode] response_data is None — no outfit data returned")

        # Multi-outfit: send each outfit as a separate message
        if outfit_payload and "outfits" in outfit_payload and len(outfit_payload["outfits"]) > 1:
            # Brief intro message
            assistant_message = conversation_model.add_message(
                conversation_id=conversation_id,
                role="assistant",
                content=response_text,
            )
            extra_messages = []
            for group in outfit_payload["outfits"]:
                single_payload = {
                    "items": group["items"],
                    "score": group.get("score", 0),
                    "reasoning": group.get("reasoning", ""),
                }
                outfit_attachment = [{
                    "type": "outfit",
                    "data": json.dumps(single_payload),
                }]
                msg = conversation_model.add_message(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=group.get("label", ""),
                    attachments=outfit_attachment,
                )
                extra_messages.append(msg)

            return {
                "success": True,
                "data": {
                    "userMessage": user_message,
                    "assistantMessage": assistant_message,
                    "extraMessages": extra_messages,
                }
            }

        # Single outfit
        if outfit_payload:
            attachments = [{
                "type": "outfit",
                "data": json.dumps(outfit_payload),
            }]
            # Shorten text when outfit images are shown inline — strip item listing
            import re
            item_names = [item.get("display_name", "") for item in outfit_payload.get("items", []) if item.get("display_name")]
            if item_names and len(item_names) >= 2:
                escaped = [re.escape(name) for name in item_names]
                listing_pattern = r':\s*' + r',?\s*(?:and\s+)?'.join(escaped) + r'\.?'
                shortened = re.sub(listing_pattern, '.', response_text, flags=re.IGNORECASE).strip()
                shortened = re.sub(r'\.{2,}', '.', shortened).strip()
                if len(shortened) > 10:
                    response_text = shortened

        # Handle fit preference prompt — surface options as tappable suggestions
        if not outfit_payload and isinstance(response_data, dict) and response_data.get('type') == 'fit_preference_prompt':
            options = response_data.get('options', [])
            if options:
                suggestions = [
                    {"type": "action", "label": opt.get('label', opt.get('value', '')), "data": opt.get('value', '')}
                    for opt in options
                ]

        # Add helpful suggestion chips when Eura gives style/fashion advice without generating an outfit
        if not outfit_payload and not suggestions:
            lower_text = response_text.lower()
            is_fashion_response = any(kw in lower_text for kw in [
                "outfit", "style", "wear", "wardrobe", "dress", "pair", "silhouette",
                "color palette", "look", "fashion", "layer", "accessori",
            ])
            if is_fashion_response:
                suggestions = [
                    {"type": "action", "label": "Make me an outfit", "data": "make_outfit"},
                    {"type": "action", "label": "Try a different style", "data": "different_style"},
                ]

        # Add assistant message
        assistant_message = conversation_model.add_message(
            conversation_id=conversation_id,
            role="assistant",
            content=response_text,
            attachments=attachments,
            suggestions=suggestions,
            actions=actions
        )

        return {
            "success": True,
            "data": {
                "userMessage": user_message,
                "assistantMessage": assistant_message
            }
        }
        
    except Exception as e:
        logger.error(f"Failed to process message: {e}", exc_info=True)

        raise HTTPException(
            status_code=502,
            detail="AI processing failed. Please try again."
        )


@router.post("/{conversation_id}/voice", response_model=ApiResponse)
async def send_voice_message(
    conversation_id: str,
    audio: UploadFile = File(...),
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Send voice input for transcription and response.
    """
    # Validate file type
    allowed_types = ['audio/wav', 'audio/mpeg', 'audio/mp3', 'audio/m4a', 'audio/x-m4a', 'audio/mp4']
    if audio.content_type not in allowed_types:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported audio format",
            headers={"X-Error-Code": "UNSUPPORTED_FILE_TYPE"}
        )
    
    # Check file size (25MB limit)
    contents = await audio.read()
    if len(contents) > 25 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Audio file too large (max 25MB)",
            headers={"X-Error-Code": "FILE_TOO_LARGE"}
        )
    
    # Verify conversation
    conversation = conversation_model.get_conversation(conversation_id)
    
    if not conversation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found"
        )
    
    if conversation["userId"] != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    try:
        # Use OpenAI Whisper for transcription
        from services.llm import OpenAIClient
        import tempfile
        import os
        
        llm_client = OpenAIClient()
        
        # Save audio to temp file for OpenAI API
        with tempfile.NamedTemporaryFile(delete=False, suffix='.wav') as tmp:
            tmp.write(contents)
            tmp_path = tmp.name
        
        try:
            # Transcribe using OpenAI Whisper
            with open(tmp_path, 'rb') as audio_file:
                transcription_response = llm_client.client.audio.transcriptions.create(
                    model="whisper-1",
                    file=audio_file
                )
            transcription = transcription_response.text
        finally:
            os.unlink(tmp_path)
        
        # Add user message with transcription
        user_message = conversation_model.add_message(
            conversation_id=conversation_id,
            role="user",
            content=transcription,
            attachments=[{"type": "audio", "transcription": transcription}]
        )
        
        # Get AI response
        controller = get_or_create_controller(
            user_id=current_user["user_id"],
            session_id=conversation_id
        )
        
        response_text = await controller.process_user_request(transcription)
        
        # Add assistant message
        assistant_message = conversation_model.add_message(
            conversation_id=conversation_id,
            role="assistant",
            content=response_text
        )
        
        return {
            "success": True,
            "data": {
                "transcription": transcription,
                "userMessage": user_message,
                "assistantMessage": assistant_message,
                "audioResponse": None  # TTS response would go here
            }
        }
        
    except Exception as e:
        logger.error(f"Voice processing failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process voice input",
            headers={"X-Error-Code": "AI_SERVICE_ERROR"}
        )


@router.get("/{conversation_id}", response_model=ApiResponse)
async def get_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get a conversation by ID with full message history.
    """
    conversation = conversation_model.get_conversation(conversation_id)
    
    if not conversation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found"
        )
    
    if conversation["userId"] != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    return {
        "success": True,
        "data": conversation
    }


@router.delete("/{conversation_id}", response_model=ApiResponse)
async def delete_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Delete a conversation.
    """
    conversation = conversation_model.get_conversation(conversation_id)
    
    if not conversation:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found"
        )
    
    if conversation["userId"] != current_user["user_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    conversation_model.delete_conversation(conversation_id)
    
    # Clean up controller cache
    key = f"{current_user['user_id']}:{conversation_id}"
    if key in _controllers:
        del _controllers[key]
    
    return {
        "success": True,
        "message": "Conversation deleted"
    }


@router.post("/style-advice", response_model=ApiResponse)
async def get_style_advice(
    request: StyleAdviceRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get quick style advice without a full conversation.
    """
    # Rate limiting
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"advice:{current_user['user_id']}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests"
        )
    
    try:
        # Create a temporary controller
        controller = MiraController(user_id=current_user["user_id"])
        
        # Process the question
        response = await controller.process_user_request(
            request.question,
            return_full_result=True
        )
        
        advice = response.get('response', response) if isinstance(response, dict) else response
        
        # Get suggestions if context includes items
        suggestions = None
        if request.context and request.context.get('itemIds'):
            # Could add item-based suggestions here
            pass
        
        return {
            "success": True,
            "data": {
                "advice": advice,
                "suggestions": suggestions
            }
        }
        
    except Exception as e:
        logger.error(f"Style advice failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get style advice",
            headers={"X-Error-Code": "AI_SERVICE_ERROR"}
        )
