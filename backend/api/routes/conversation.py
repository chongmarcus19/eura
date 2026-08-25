"""
Conversation and AI routes for Mira API.
Handles chat conversations, voice input, and style advice.
"""

import asyncio
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from cachetools import TTLCache
from fastapi import APIRouter, Depends, HTTPException, Query, status

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from api.auth import get_current_user, rate_limiter
from api.models import ConversationModel
from api.schemas import ApiResponse, SendMessageRequest, StartConversationRequest
from controller.ambient_context import refresh_ambient_if_stale_budgeted
from controller.camera_transport import receive_invocation_frame
from controller.mira_controller import MiraController
from services.mart.card_contract import MAX_SHOP_CARDS, SHOP_CARD_FIELDS
from services.mart.reference_card import MAX_REFERENCE_CARDS, REFERENCE_CARD_FIELDS
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/conversation", tags=["Conversation/AI"])

# Initialize models
conversation_model = ConversationModel()

# Cache for active controllers
_controllers: TTLCache = TTLCache(maxsize=100, ttl=900)


def get_or_create_controller(user_id: str, session_id: str | None = None) -> MiraController:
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
                        pairs.append(
                            {
                                "user": msg.get("content", ""),
                                "mira": assistant_msg.get("content", ""),
                                "timestamp": msg.get("timestamp", datetime.now()),
                                "intents": [],
                            }
                        )
                    else:
                        i += 1

                # Load all pairs (session_state.add_to_history trims to 5, but
                # we set directly to keep the most recent exchanges)
                if pairs:
                    controller.state.conversation_history = pairs[-10:]  # Keep last 10 for richer context
                    logger.info(
                        f"[TextMode] Hydrated {len(controller.state.conversation_history)} exchanges from DB for conversation {session_id[:8]}"
                    )
            except Exception as e:
                logger.warning(f"[TextMode] Failed to hydrate history: {e}")

        _controllers[key] = controller

    return _controllers[key]


def _normalize_outfit_items(candidate: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize items from a single outfit candidate."""
    items = candidate.get("items") or candidate.get("suggestions") or []
    if not isinstance(items, list):
        return []
    normalized: list[dict[str, Any]] = []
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
        normalized.append(
            {
                "item_id": item_id,
                "category": item.get("category", "item"),
                "color": item.get("color", "unknown"),
                "display_name": display_name,
                "description": description,
                "image": image_b64,
            }
        )
    return normalized


def _extract_outfit_payload(data: Any) -> dict[str, Any] | None:
    """
    Normalize controller result data into a frontend-friendly outfit payload.
    Returns None when no outfit/suggestion items are present.

    Multi-outfit: returns {"outfits": [{"label": ..., "items": [...], "score": ..., "reasoning": ...}, ...]}
    Single outfit: returns {"items": [...], "score": ..., "reasoning": ...}
    """
    # Multi-outfit response: {'outfits': [outfit1, outfit2, ...], 'count': N}
    if isinstance(data, dict) and "outfits" in data and isinstance(data["outfits"], list):
        labels = ["Option A", "Option B", "Option C", "Option D", "Option E"]
        outfit_groups = []
        for i, outfit in enumerate(data["outfits"]):
            if not isinstance(outfit, dict):
                continue
            items = _normalize_outfit_items(outfit)
            if items:
                outfit_groups.append(
                    {
                        "label": labels[i] if i < len(labels) else f"Option {i + 1}",
                        "items": items,
                        "score": outfit.get("score", 0),
                        "reasoning": outfit.get("reasoning", ""),
                    }
                )
        if len(outfit_groups) > 1:
            return {"outfits": outfit_groups}
        elif len(outfit_groups) == 1:
            # Only one valid outfit — return as single
            return outfit_groups[0]
        return None

    # Single outfit or list of responses
    candidates: list[dict[str, Any]] = []
    if isinstance(data, dict):
        candidates.append(data)
        # Also check nested 'outfit' key (from _apply_item_swap responses)
        if "outfit" in data and isinstance(data["outfit"], dict):
            candidates.append(data["outfit"])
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
        item
        for item in items
        if isinstance(item, dict) and item.get("item_id") and not (item.get("image_base64") or item.get("image"))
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

        from utils.image_utils import get_image_bytes_from_item

        backfilled = 0
        for item in needs_image:
            item_id_str = str(item["item_id"])
            db_item = items_batch.get(item_id_str)
            if not db_item:
                logger.warning(f"[TextMode] Item {item_id_str[:8]} not found in DB batch")
                continue
            # Prefer S3 URL, fall back to DB blob
            img = get_image_bytes_from_item(db_item)
            if img:
                item["image_base64"] = base64.b64encode(img if isinstance(img, bytes) else bytes(img)).decode("utf-8")
                backfilled += 1
            else:
                logger.warning(f"[TextMode] Item {item_id_str[:8]} has no image data in DB or S3")

        logger.info(f"[TextMode] Backfilled {backfilled}/{len(needs_image)} items with images")
    except Exception as e:
        logger.error(f"[TextMode] Image backfill failed: {e}", exc_info=True)


@router.post("/start", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def start_conversation(
    request: StartConversationRequest = None, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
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
            "weather": request.context.weather.model_dump() if request.context.weather else None,
        }

    # Create conversation in database
    conversation = conversation_model.create_conversation(user_id=current_user["user_id"], context=context)
    if not conversation or "id" not in conversation:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to create conversation")

    # Get or create controller
    controller = get_or_create_controller(user_id=current_user["user_id"], session_id=conversation["id"])

    # Resolve proactive ambient context (weather + calendar_season) at session init —
    # SAME shared seam the voice door uses, so text and voice coaching see identical
    # ambient state. context.location should carry "lat,lon"; other/None -> weather
    # no-ops, calendar_season still fires. Silent + non-fatal.
    #
    # BUDGETED (2026-08-25). get_weather underneath carries a 10s httpx timeout, so a
    # bare await here is up to ten seconds of nothing on the first turn of a
    # conversation — the exact turn this resolve exists to improve. Same budget and
    # same helper as the voice door.
    location = request.context.location if (request and request.context) else None
    await refresh_ambient_if_stale_budgeted(controller, current_user["user_id"], location, log_tag=conversation["id"])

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
        conversation_id=conversation["id"], role="assistant", content=greeting
    )

    # Process initial message if provided
    if request and request.initial_message:
        # Add user message
        user_message = conversation_model.add_message(
            conversation_id=conversation["id"], role="user", content=request.initial_message
        )

        # Get AI response
        try:
            response = await controller.process_user_request(request.initial_message)

            # Add assistant response
            assistant_message = conversation_model.add_message(
                conversation_id=conversation["id"], role="assistant", content=response
            )

            conversation["messages"] = [greeting_message, user_message, assistant_message]
        except Exception as e:
            logger.error(f"Failed to process initial message: {e}")
            conversation["messages"] = [greeting_message]
    else:
        conversation["messages"] = [greeting_message]

    return {"success": True, "data": {"conversation": conversation, "greeting": greeting}}


@router.get("/history", response_model=ApiResponse)
async def get_conversation_history(
    page: int = Query(1, ge=1), limit: int = Query(20, ge=1, le=100), current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Get user's conversation history.
    """
    conversations = conversation_model.get_user_conversations(user_id=current_user["user_id"], page=page, limit=limit)

    return {
        "success": True,
        "data": conversations,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": len(conversations),
            "totalPages": 1,
            "hasMore": len(conversations) == limit,
        },
    }


@router.post("/{conversation_id}/message", response_model=ApiResponse)
async def send_message(
    conversation_id: str, request: SendMessageRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Send a text message in a conversation.
    """
    # Rate limiting: 100 requests per minute.
    #
    # OFF THE EVENT LOOP. `is_rate_limited` tries PostgreSQL first: a three-query
    # transaction behind a pg_advisory_xact_lock, synchronous, inside an async handler.
    # It stalls the loop for EVERY concurrent request, not just this one —
    # tests/test_turn_record.py caught exactly that on the voice path (a turn went from
    # <0.3s to 1.05s), which is why hume.py refuses the DB path outright.
    #
    # DELIBERATELY NOT `_mem_check` (the voice door's answer). Voice's 30/min is a
    # runaway-loop fuse and a per-process count is fine for it. This is 100/min on the
    # user-facing text door, and going in-memory would make the limit per-worker —
    # 100xN with N workers — which is a quota change wearing a latency fix's clothes.
    # to_thread keeps the shared DB-backed count and costs one off-loop round-trip.
    is_limited, remaining, reset_time = await asyncio.to_thread(
        rate_limiter.is_rate_limited, f"message:{current_user['user_id']}", 100, 60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many messages",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    # Verify conversation exists and belongs to user
    conversation = conversation_model.get_conversation(conversation_id)

    if not conversation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

    if conversation["userId"] != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    # Add user message
    user_message = conversation_model.add_message(
        conversation_id=conversation_id,
        role="user",
        content=request.content,
        attachments=[a.model_dump() for a in request.attachments] if request.attachments else None,
    )

    # Get or create controller
    controller = get_or_create_controller(user_id=current_user["user_id"], session_id=conversation_id)

    # Resolve/refresh ambient context (weather + calendar_season) from the stored
    # conversation location — covers the case where the controller was evicted mid-
    # conversation (TTLCache) and recreated here without going back through /start.
    # Shared seam with the voice door; silent + non-fatal.
    stored_location = (conversation.get("context") or {}).get("location")
    await refresh_ambient_if_stale_budgeted(
        controller, current_user["user_id"], stored_location, log_tag=conversation_id
    )

    # Touch activity so session doesn't appear expired (prevents
    # clear_temporary_state from wiping the frame we're about to set)
    controller.state.touch()

    # Y1 (fable review, board #497): the text door never initialised the FSM — only hume.py did — so
    # `self.fsm is None` on every text turn, and everything stored there was dead code on this door:
    # the venue ask-once guard (venue_asked_frame, so a stubbornly-conditional read could re-ask on
    # every message) and the rating occasion mirror. Idempotent; the voice door has always done it.
    try:
        controller.init_fsm()
    except Exception as e:  # never cost a turn over session bookkeeping
        logger.warning(f"[TextMode] FSM init skipped: {e}")

    # Process attachments if any
    if request.attachments:
        for attachment in request.attachments:
            if attachment.type == "image":
                try:
                    import base64

                    image_bytes = base64.b64decode(attachment.data)
                    # Same seam as the voice door, minus Camera Mode (board #483). A bare set_frame
                    # here left the PREVIOUS photo's reasoner verdict in session state, and the fork
                    # narrator's staleness guard keys on the occasion rather than the frame — so with
                    # the fork flag on, a newly attached photo could be answered with the old read.
                    # camera_mode=False keeps text out of the parallel/partial arm, whose reply is a
                    # deferral that only makes sense when she speaks again a beat later.
                    receive_invocation_frame(
                        controller, image_bytes, camera_mode=False, prewarm=False, provenance="attachment"
                    )
                    # prewarm=False: the text RATING TURN runs the fork synchronously (board #488), so
                    # a background run here would duplicate a ~42s pipeline and put two writers on
                    # set_verdict for the same frame. The supersede above still runs — text STORES its
                    # verdict, and a stored verdict is exactly what can outlive its photo.
                    # provenance="attachment": recorded for observability (board #497 R1); it does not
                    # gate lifetime — a captured frame is that outfit until replaced, either door.
                    # The log line is countable on purpose: it is how the volume of text photo turns
                    # gets measured now that the answer is computed on the turn itself.
                    logger.info("[TEXT_DOOR] photo attached | verdict superseded | fork runs on the turn")
                except Exception as e:
                    logger.warning(f"Failed to process image attachment: {e}")
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid image attachment: could not decode base64 data",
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
            data_keys = (
                list(response_data.keys())
                if isinstance(response_data, dict)
                else f"len={len(response_data)}"
                if isinstance(response_data, list)
                else "N/A"
            )
            logger.info(
                f"[TextMode] response_data type={data_type}, keys={data_keys}, outfit_payload={'found' if outfit_payload else 'None'}"
            )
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
                outfit_attachment = [
                    {
                        "type": "outfit",
                        "data": json.dumps(single_payload),
                    }
                ]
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
                },
            }

        # Single outfit
        if outfit_payload:
            attachments = [
                {
                    "type": "outfit",
                    "data": json.dumps(outfit_payload),
                }
            ]
            # Shorten text when outfit images are shown inline — strip item listing
            import re

            item_names = [
                item.get("display_name", "") for item in outfit_payload.get("items", []) if item.get("display_name")
            ]
            if item_names and len(item_names) >= 2:
                escaped = [re.escape(name) for name in item_names]
                listing_pattern = r":\s*" + r",?\s*(?:and\s+)?".join(escaped) + r"\.?"
                shortened = re.sub(listing_pattern, ".", response_text, flags=re.IGNORECASE).strip()
                shortened = re.sub(r"\.{2,}", ".", shortened).strip()
                if len(shortened) > 10:
                    response_text = shortened

        # A shop turn's picks (board id 5 P3). The voice door has pushed these to the phone over
        # the sidecar since the card surface landed; the text door has been dropping them on the
        # floor — `response_data` arrives carrying {"products", "query", "budget_max"}, gets
        # logged, and nothing ever reads the products key. So a user typing "find me a navy
        # blazer" got the narration with no cards, having paid for a live search either way.
        #
        # Same contract as the sidecar, deliberately: SHOP_CARD_FIELDS is the whitelist both
        # doors send, so the phone can render one card component for both. Ships ahead of the
        # renderer — MessageBubble ignores attachment types it doesn't know, so this is inert
        # until the frontend branch lands and gives it a real payload to build against.
        #
        # TODO: product attachments go stale. Prices and availability move within hours and this
        # payload is PERSISTED on the message, so scrolling back through history will show old
        # prices and possibly dead links. Acceptable for TestFlight; revisit when card
        # tap-through lands (the outfit attachment has the same shape of problem, but an outfit
        # is the user's own composition rather than someone else's live inventory).
        products = response_data.get("products") if isinstance(response_data, dict) else None
        # `isinstance(products, list)` and not merely truthiness — the same guard
        # push_shop_products takes on the voice side, and for a sharper reason here: a non-list
        # (a dict, say) raises on the slice below, the route's broad except turns that into a 502,
        # and the user loses the whole coaching answer over a card. Cards are fire-and-forget on
        # every other surface; the text door must not be the one place a card can cost the turn.
        if isinstance(products, list) and products and not outfit_payload:
            cards = [
                {k: (p.get(k) or "") for k in SHOP_CARD_FIELDS}
                for p in products[:MAX_SHOP_CARDS]
                # Titleless/brandless rows would render as an empty card, which is worse than one
                # fewer — the same rule push_shop_products applies on the voice side.
                if isinstance(p, dict) and (p.get("title") or p.get("brand"))
            ]
            if cards:
                attachments = (attachments or []) + [
                    {
                        "type": "products",
                        "data": json.dumps({"query": response_data.get("query") or "", "products": cards}),
                    }
                ]
                logger.info(f"[TextMode] shop cards attached | products={len(cards)}")

        # The visual reference card — the piece she NAMED mid-coaching, not a shop turn's picks.
        # Same whitelist discipline and the same isinstance guard as the products branch above:
        # a malformed value must not raise into the route's broad except and cost the user the
        # whole coaching answer over a decoration.
        #
        # `elif`-equivalent via the `not products` term: a shop turn owns the card surface, so
        # the two can never both attach. Mirrors the voice door (hume.py).
        reference_cards = response_data.get("reference_cards") if isinstance(response_data, dict) else None
        if isinstance(reference_cards, list) and reference_cards and not outfit_payload and not products:
            refs = [
                {k: (c.get(k) or "") for k in REFERENCE_CARD_FIELDS}
                for c in reference_cards[:MAX_REFERENCE_CARDS]
                # Imageless or nameless renders as an empty card, which is worse than none.
                if isinstance(c, dict) and (c.get("image_url") or "").strip() and (c.get("item_name") or "").strip()
            ]
            if refs:
                attachments = (attachments or []) + [{"type": "reference_card", "data": json.dumps({"cards": refs})}]
                logger.info(f"[TextMode] reference cards attached | cards={len(refs)}")

        # Handle fit preference prompt — surface options as tappable suggestions
        if (
            not outfit_payload
            and isinstance(response_data, dict)
            and response_data.get("type") == "fit_preference_prompt"
        ):
            options = response_data.get("options", [])
            if options:
                suggestions = [
                    {"type": "action", "label": opt.get("label", opt.get("value", "")), "data": opt.get("value", "")}
                    for opt in options
                ]

        # Add assistant message
        assistant_message = conversation_model.add_message(
            conversation_id=conversation_id,
            role="assistant",
            content=response_text,
            attachments=attachments,
            suggestions=suggestions,
            actions=actions,
        )

        return {"success": True, "data": {"userMessage": user_message, "assistantMessage": assistant_message}}

    except Exception as e:
        logger.error(f"Failed to process message: {e}", exc_info=True)

        raise HTTPException(status_code=502, detail="AI processing failed. Please try again.")


@router.get("/{conversation_id}", response_model=ApiResponse)
async def get_conversation(conversation_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get a conversation by ID with full message history.
    """
    conversation = conversation_model.get_conversation(conversation_id)

    if not conversation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

    if conversation["userId"] != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    return {"success": True, "data": conversation}


@router.delete("/{conversation_id}", response_model=ApiResponse)
async def delete_conversation(conversation_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Delete a conversation.
    """
    conversation = conversation_model.get_conversation(conversation_id)

    if not conversation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

    if conversation["userId"] != current_user["user_id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    conversation_model.delete_conversation(conversation_id)

    # Clean up controller cache
    key = f"{current_user['user_id']}:{conversation_id}"
    if key in _controllers:
        del _controllers[key]

    return {"success": True, "message": "Conversation deleted"}
