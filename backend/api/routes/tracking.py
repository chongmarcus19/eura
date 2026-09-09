"""
AI Quality Tracking Routes

Endpoints for logging Mart interactions and outfit generations
to improve personalization and recommendation quality.
"""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from psycopg2.extras import Json

from api.auth import get_current_user
from models.tracking_models import (
    MartEventBatchCreate,
    MartEventBatchResponse,
    OutfitGenerationCreate,
    OutfitGenerationResponse,
    OutfitGenerationUpdate,
)
from services.metadata_validators import (
    validate_outfit_generation_metadata,
)
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tracking", tags=["AI Quality Tracking"])

# Initialize database
db = ClosetDatabase()


class VoiceEventCreate(BaseModel):
    event: str = Field(min_length=1, max_length=80)
    occurred_at_ms: int
    fields: dict[str, Any] = Field(default_factory=dict)


@router.post("/voice/event", status_code=status.HTTP_204_NO_CONTENT)
async def log_voice_event(voice_event: VoiceEventCreate, current_user: dict = Depends(get_current_user)) -> None:
    """Write privacy-safe Hume lifecycle telemetry into the application log."""
    # Bound arbitrary client metadata before it reaches centralized logging.
    fields = dict(list(voice_event.fields.items())[:24])
    logger.info(
        "[VOICE_EVENT] user=%s event=%s occurred_at_ms=%s fields=%s",
        current_user["user_id"],
        voice_event.event,
        voice_event.occurred_at_ms,
        fields,
    )


# ============================================================================
# Mart Event Tracking
# ============================================================================


@router.post("/mart/events/batch", response_model=MartEventBatchResponse)
async def log_mart_events_batch(
    batch: MartEventBatchCreate, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Log multiple Mart interaction events at once (mobile optimization).

    Allows clients to buffer events locally and submit in bulk to reduce
    network requests and improve performance on mobile devices.

    All events are inserted in a single transaction for atomicity.
    """
    user_id = current_user["user_id"]

    if not batch.events:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No events provided in batch")

    if len(batch.events) > 100:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Batch size exceeds limit of 100 events")

    try:
        event_ids = []

        with db.get_connection() as conn:
            cursor = conn.cursor()

            # Insert all events in one transaction. gap_id/session_id/metadata
            # were retired (convergence cleanup): gap_id carried the dead
            # closet-first "gap" semantic, session_id was never written, and
            # metadata was never read. The request model still accepts them for
            # client compatibility; we just no longer persist them.
            for event in batch.events:
                cursor.execute(
                    """
                    INSERT INTO mart_events (user_id, event_type, product_id, drop_id, created_at)
                    VALUES (%s, %s, %s, %s, NOW())
                    RETURNING event_id
                """,
                    (
                        user_id,
                        event.event_type.value,
                        event.product_id,
                        str(event.drop_id) if event.drop_id else None,
                    ),
                )

                result = cursor.fetchone()
                event_ids.append(str(result["event_id"]))

            conn.commit()
            cursor.close()

        logger.info(f"[Mart Batch] User {user_id}: Logged {len(batch.events)} events")

        # FUNNEL: first_mart_interaction. The gate — which event types count as the user
        # having DONE something, rather than a card having rendered — lives in
        # `record_mart_interaction`, so this endpoint stays a dumb pipe and there is one
        # definition of "interaction". Best-effort: a funnel row must never fail a
        # tracking POST the client will retry.
        try:
            from services.observability import session_activity

            await asyncio.to_thread(
                session_activity.record_mart_interaction,
                db,
                user_id,
                [e.event_type.value for e in batch.events],
            )
        except Exception:
            logger.debug("[Mart Batch] milestone not recorded (non-fatal)", exc_info=True)

        return {"events_logged": len(batch.events), "event_ids": event_ids}

    except Exception as e:
        logger.error(f"Error logging mart event batch: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to log event batch")


# ============================================================================
# Outfit Generation Tracking
# ============================================================================


@router.post("/outfits/generations", response_model=OutfitGenerationResponse)
async def log_outfit_generation(
    generation: OutfitGenerationCreate, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Log when an outfit is generated and shown to user.

    Tracks every outfit presented (even if not saved) to learn
    which combinations resonate with users.
    """
    user_id = current_user["user_id"]

    # Validate and filter metadata
    validated_metadata = validate_outfit_generation_metadata(generation.outfit_metadata)

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()

            # user_action + saved_outfit_id can be supplied inline to make the
            # record atomic (avoids a second PATCH call from the client)
            action_value = generation.user_action.value if generation.user_action else None

            cursor.execute(
                """
                INSERT INTO outfit_generations (
                    user_id, outfit_items, generation_context,
                    outfit_metadata, shown_at,
                    user_action, action_at, saved_outfit_id
                )
                VALUES (%s, %s, %s, %s, NOW(),
                        %s, CASE WHEN %s IS NOT NULL THEN NOW() ELSE NULL END, %s)
                RETURNING id, user_id, outfit_items, generation_context,
                          outfit_metadata, shown_at, user_action,
                          action_at, saved_outfit_id
            """,
                (
                    user_id,
                    Json(generation.outfit_items),
                    Json(generation.generation_context) if generation.generation_context else None,
                    Json(validated_metadata) if validated_metadata else None,
                    action_value,
                    action_value,  # repeated for the CASE expression
                    generation.saved_outfit_id,
                ),
            )

            result = cursor.fetchone()
            conn.commit()
            cursor.close()

        logger.info(f"[Outfit Gen] User {user_id}: Generated outfit with {len(generation.outfit_items)} items")

        return {
            "id": str(result["id"]),
            "user_id": str(result["user_id"]),
            "outfit_items": result["outfit_items"] or [],
            "generation_context": result["generation_context"] or {},
            "outfit_metadata": result["outfit_metadata"] or {},
            "shown_at": result["shown_at"],
            "user_action": result["user_action"],
            "action_at": result["action_at"],
            "saved_outfit_id": str(result["saved_outfit_id"]) if result["saved_outfit_id"] else None,
        }

    except Exception as e:
        logger.error(f"Error logging outfit generation: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to log outfit generation")


@router.patch("/outfits/generations/{generation_id}", response_model=OutfitGenerationResponse)
async def update_outfit_generation(
    generation_id: str, update: OutfitGenerationUpdate, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Update outfit generation with user action (saved/dismissed/worn).

    Called when user takes action on a generated outfit.
    """
    user_id = current_user["user_id"]

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()

            # Build update query - only update saved_outfit_id if provided
            if update.saved_outfit_id:
                cursor.execute(
                    """
                    UPDATE outfit_generations
                    SET
                        user_action = %s,
                        action_at = NOW(),
                        saved_outfit_id = %s
                    WHERE id = %s AND user_id = %s
                    RETURNING id, user_id, outfit_items, generation_context,
                              outfit_metadata, shown_at, user_action,
                              action_at, saved_outfit_id
                """,
                    (update.user_action.value, update.saved_outfit_id, generation_id, user_id),
                )
            else:
                cursor.execute(
                    """
                    UPDATE outfit_generations
                    SET
                        user_action = %s,
                        action_at = NOW()
                    WHERE id = %s AND user_id = %s
                    RETURNING id, user_id, outfit_items, generation_context,
                              outfit_metadata, shown_at, user_action,
                              action_at, saved_outfit_id
                """,
                    (update.user_action.value, generation_id, user_id),
                )

            result = cursor.fetchone()

            if not result:
                cursor.close()
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generation not found")

            conn.commit()
            cursor.close()

        logger.info(f"[Outfit Gen] User {user_id}: {update.user_action} generation {generation_id}")

        return {
            "id": str(result["id"]),
            "user_id": str(result["user_id"]),
            "outfit_items": result["outfit_items"] or [],
            "generation_context": result["generation_context"] or {},
            "outfit_metadata": result["outfit_metadata"] or {},
            "shown_at": result["shown_at"],
            "user_action": result["user_action"],
            "action_at": result["action_at"],
            "saved_outfit_id": str(result["saved_outfit_id"]) if result["saved_outfit_id"] else None,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating outfit generation: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update outfit generation"
        )


@router.post("/outfits/{outfit_id}/wear", response_model=OutfitGenerationResponse)
async def log_outfit_worn(outfit_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Log when user wears a generated outfit.

    This is the ULTIMATE quality signal - generated → saved → actually worn.
    If someone saves 10 outfits but only wears 2, the 2 they wore are ground truth.
    """
    user_id = current_user["user_id"]

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                """
                UPDATE outfit_generations
                SET
                    user_action = 'worn',
                    action_at = NOW()
                WHERE id = %s AND user_id = %s
                RETURNING id, user_id, outfit_items, generation_context,
                          outfit_metadata, shown_at, user_action,
                          action_at, saved_outfit_id
            """,
                (outfit_id, user_id),
            )

            result = cursor.fetchone()

            if not result:
                cursor.close()
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outfit not found")

            conn.commit()
            cursor.close()

        logger.info(f"[Outfit Worn] User {user_id}: Wore outfit {outfit_id} - ULTIMATE QUALITY SIGNAL!")

        return {
            "id": str(result["id"]),
            "user_id": str(result["user_id"]),
            "outfit_items": result["outfit_items"] or [],
            "generation_context": result["generation_context"] or {},
            "outfit_metadata": result["outfit_metadata"] or {},
            "shown_at": result["shown_at"],
            "user_action": result["user_action"],
            "action_at": result["action_at"],
            "saved_outfit_id": str(result["saved_outfit_id"]) if result["saved_outfit_id"] else None,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error logging outfit worn: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to log wear event")
