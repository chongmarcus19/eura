"""Safe FashionCLIP text embedding for internal-closet rows.

One shared helper so every closet writer that has text but no image — the prod HEARD track
(`services/memory/conversational_entry_service`) and the MCP persona seeder
(`eura_mcp/profiles`) — embeds identically: a real 512-d FashionCLIP *text* vector in the same
joint space the seen track's image crops occupy, so a heard item is vector-searchable exactly
like a seen one.

Degrades to `None` (row written with NULL text_embedding — mig 042 permits it on heard rows)
when CV weights aren't available on the host, so no writer ever hard-fails for lack of a model.
The FashionCLIP model is lazy-loaded + process-cached inside `generate_text_embedding`.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def safe_text_embedding(text: str) -> list[float] | None:
    """Return a 512-d FashionCLIP text embedding for `text`, or None if the text is empty or the
    model is unavailable. Never raises — callers pass the result straight to a closet write."""
    if not text or not str(text).strip():
        return None
    try:
        from services.computer_vision.fashion_clip import generate_text_embedding

        vec = generate_text_embedding(str(text))
        return vec.tolist() if hasattr(vec, "tolist") else list(vec)
    except Exception as e:  # model/weights unavailable on this host — degrade to NULL, never fail
        logger.debug("safe_text_embedding degraded to NULL (%s): %s", type(e).__name__, e)
        return None
