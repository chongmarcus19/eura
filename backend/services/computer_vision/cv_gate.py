"""
CV Gate — Transport layer entry point for camera-on processing.

DEPRECATED: superseded by the pure `extract_seen_items` in `services/closet/extract.py`.
Slated for deletion once the founder-lane closet wiring lands; do not extend.

Called by the transport layer (Hume CLM or LiveKit agent) when camera_active=True.
NOT called by MiraController directly — MiraController receives the result
via cv_context parameter on process_user_request.

Person already detected by iOS Vision framework before frame arrives here.
Returns structured context for the coaching prompt — GPT-4o never sees raw images.
"""

import asyncio
import io
import logging

import cv2
import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)


async def run_cv_pipeline(frame_data: bytes, user_id: str) -> dict:
    """
    Process a camera frame and return structured clothing context.

    Called by transport layer when camera is active. Returns a dict
    that the transport passes to process_user_request(cv_context=...).

    Returns:
        {
            "items": list[dict],        # identified items with category
            "closet_matches": list[dict],
            "source": "closet" | "cold" | "none",
            "cold_identified": bool,
        }
    """
    try:
        from services.computer_vision.clothing_segmentor_fashn import (
            FashnSegmentor,
            SegFormerB2Segmentor,
            segment_with_fallback,
        )
        from services.computer_vision.fashion_clip import generate_image_embedding
        from services.storage import ClosetDatabase

        db = ClosetDatabase()

        def _sync_segment_and_embed():
            """Segment frame → extract items → compute embeddings. All sync/CPU."""
            # Decode bytes to numpy array
            nparr = np.frombuffer(frame_data, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            if frame is None:
                return []
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            # Segment with the actual segmentor API
            primary = FashnSegmentor()
            fallback = SegFormerB2Segmentor()
            items, _metadata = segment_with_fallback(
                frame_rgb,
                primary_segmentor=primary,
                fallback_segmentor=fallback,
                validation_config=None,
            )

            if not items:
                return []

            # For each segmented item, extract cutout and compute embedding
            results = []
            pil_image = Image.fromarray(frame_rgb)
            for item in items[:5]:  # Cap at 5 items
                try:
                    # Extract cutout using mask + bbox
                    x1, y1, x2, y2 = item.bbox
                    cutout = frame_rgb[y1:y2, x1:x2].copy()
                    mask_crop = item.mask[y1:y2, x1:x2]
                    # Apply mask (zero out background)
                    cutout[mask_crop == 0] = [255, 255, 255]
                    cutout_pil = Image.fromarray(cutout)

                    # Compute FashionCLIP embedding
                    embedding = generate_image_embedding(cutout_pil)
                    emb_list = embedding.tolist() if hasattr(embedding, "tolist") else list(embedding)

                    results.append(
                        {
                            "category": item.category,
                            "embedding": emb_list,
                        }
                    )
                except Exception as e:
                    logger.warning(f"Failed to embed segment {item.category}: {e}")
                    results.append({"category": item.category, "embedding": None})

            return results

        segments = await asyncio.to_thread(_sync_segment_and_embed)

        if not segments:
            return {"items": [], "closet_matches": [], "source": "none", "cold_identified": False}

        # Batch closet matching: collect all embeddings, run one query per segment
        # that has an embedding (segments without embeddings are cold-identified)
        embeddings = [s["embedding"] for s in segments if s.get("embedding")]

        if not embeddings:
            # All segments failed embedding — cold identify by category
            identified = [{"category": s["category"], "description": s["category"]} for s in segments]
            return {"items": identified, "closet_matches": [], "source": "cold", "cold_identified": True}

        def _sync_match_closet():
            """Match segment embeddings against closet via pgvector."""
            all_matches = []
            with db.get_connection() as conn:
                cursor = conn.cursor()
                for emb in embeddings:
                    cursor.execute(
                        """
                        SELECT item_id, category, color, style, description,
                               1 - (embedding <=> %s::vector) AS similarity
                        FROM closet_items
                        WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
                        ORDER BY embedding <=> %s::vector
                        LIMIT 3
                        """,
                        (emb, user_id, emb),
                    )
                    matches = cursor.fetchall()
                    all_matches.extend([dict(m) for m in matches if m.get("similarity", 0) > 0.7])
            return all_matches

        closet_matches = await asyncio.to_thread(_sync_match_closet)

        if closet_matches:
            return {
                "items": closet_matches,
                "closet_matches": closet_matches,
                "source": "closet",
                "cold_identified": False,
            }
        else:
            identified = [{"category": s["category"], "description": s["category"]} for s in segments]
            return {
                "items": identified,
                "closet_matches": [],
                "source": "cold",
                "cold_identified": True,
            }

    except Exception as e:
        logger.error(f"CV gate error: {e}")
        return {"items": [], "closet_matches": [], "source": "error", "error": str(e)}
