"""
CV Gate — Transport layer entry point for camera-on processing.

Called by the transport layer (Hume CLM or LiveKit agent) when camera_active=True.
NOT called by MiraController directly — MiraController receives the result
via cv_context parameter on process_user_request.

Person already detected by iOS Vision framework before frame arrives here.
Returns structured context for the coaching prompt — GPT-4o never sees raw images.
"""

import asyncio
import logging

logger = logging.getLogger(__name__)


async def run_cv_pipeline(frame_data: bytes, user_id: str) -> dict:
    """
    Process a camera frame and return structured clothing context.

    Called by transport layer when camera is active. Returns a dict
    that the transport passes to process_user_request(cv_context=...).

    Returns:
        {
            "items": list[dict],        # identified items
            "closet_matches": list[dict],
            "source": "closet" | "cold" | "none",
            "cold_identified": bool,
        }
    """
    try:
        from services.computer_vision.clothing_segmentor_fashn import ClothingSegmentorFashn
        from services.storage import ClosetDatabase

        segmentor = ClothingSegmentorFashn()
        db = ClosetDatabase()

        # Segment and embed (sync, CPU-intensive — must not block event loop)
        segments = await asyncio.to_thread(segmentor.segment_image, frame_data)

        if not segments:
            return {"items": [], "closet_matches": [], "source": "none", "cold_identified": False}

        # Match against closet via pgvector
        closet_matches = []

        def _sync_match():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                for seg in segments[:5]:  # Cap at 5 segments
                    embedding = seg.get("embedding")
                    if not embedding:
                        continue
                    cursor.execute(
                        """
                        SELECT id, category, color, style, description,
                               1 - (embedding <=> %s::vector) AS similarity
                        FROM closet_items
                        WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
                        ORDER BY embedding <=> %s::vector
                        LIMIT 3
                        """,
                        (embedding, user_id, embedding),
                    )
                    matches = cursor.fetchall()
                    closet_matches.extend(
                        [dict(m) for m in matches if m.get("similarity", 0) > 0.7]
                    )

        await asyncio.to_thread(_sync_match)

        if closet_matches:
            return {
                "items": closet_matches,
                "closet_matches": closet_matches,
                "source": "closet",
                "cold_identified": False,
            }
        else:
            # Cold identification — no closet match
            identified = [
                {
                    "description": seg.get("description", "unknown item"),
                    "category": seg.get("category", "unknown"),
                }
                for seg in segments
            ]
            return {
                "items": identified,
                "closet_matches": [],
                "source": "cold",
                "cold_identified": True,
            }

    except Exception as e:
        logger.error(f"CV gate error: {e}")
        return {"items": [], "closet_matches": [], "source": "error", "error": str(e)}
