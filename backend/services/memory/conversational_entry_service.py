"""
Conversational Entry Extraction.

Extracts clothing items the user mentions owning from conversation.
Runs async after Eura starts speaking. Never blocks voice path.

Regex pre-filter avoids wasting LLM calls on turns that mention
no wardrobe items ("yeah", "okay", "what about shoes?").
"""

import asyncio
import logging
import re

from services.llm.model_router import get_model_for_task

logger = logging.getLogger(__name__)

CONFIDENCE_THRESHOLD = 0.75

# Pre-filter: possessive/ownership/wear language + clothing nouns. Still a cheap
# PRE-FILTER, not the precision gate — the gpt-4o-mini call + the 0.75 confidence
# threshold downstream are what actually decide what gets written. The job here is
# only to skip the LLM call on turns with no ownership/wear signal at all.
#
# Ownership group broadened for natural voice phrasing: acquisition verbs ("picked
# up", "grabbed", "copped", "snagged", "got myself") and bare "-ing" wear forms
# ("wearing", "rocking", "living in") alongside the original possessives. It still
# REQUIRES an ownership/wear signal before the noun — buy-intent ("should I buy a
# peacoat") and dislikes ("I hate skinny jeans") have no such signal and stay out.
#
# Noun group: head-noun suffix match (\w*coat, \w*shirt) so compound garments
# (overcoat, peacoat, trenchcoat; sweatshirt, overshirt, t-shirt) match without
# enumerating every variant; neck-compounds added explicitly (turtleneck/crewneck)
# rather than via \w*neck, which would admit "my neck hurts".
_OWNERSHIP_PATTERN = re.compile(
    r"\b(my|i have|i own|i got|i bought|i wear|got myself|picked up|grabbed|"
    r"copped|snagged|wearing|rocking|living in|those|that pair of|the)\b.*"
    r"\b(\w*shirt|blazer|jacket|pants|jeans|shoes|sneakers|boots|dress|skirt|"
    r"sweater|hoodie|\w*coat|belt|watch|bag|hat|scarf|tie|suit|shorts|top|"
    r"cardigan|vest|polo|chinos|trousers|loafers|sandals|heels|oxford|"
    r"bomber|parka|henley|flannel|denim|khakis|joggers|slides|turtleneck|"
    r"crewneck)\b",
    re.IGNORECASE,
)


async def extract_and_save_entries(
    transcript: str,
    session_id: str,
    user_id: str,
    db,
    llm_client,
):
    """Fire-and-forget. Called after each response via asyncio.create_task()."""
    try:
        # Pre-filter: skip LLM call if no ownership + clothing mentions
        if not _OWNERSHIP_PATTERN.search(transcript):
            return

        result = await llm_client.analyze_with_text_async(
            prompt=transcript,
            system_message=(
                "Extract clothing items the user said they OWN. "
                "Explicit mentions only. Never infer. "
                'Return JSON: {"items": [{"text": str, "item_type": str, "confidence": float}]}'
            ),
            model=get_model_for_task("memory_extraction"),
            response_format={"type": "json_object"},
        )

        items = result.get("items", []) if isinstance(result, dict) else []
        if not items:
            return

        def _sync_save():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    text = item.get("text")
                    confidence = item.get("confidence", 0)
                    if not text or not isinstance(text, str) or confidence < CONFIDENCE_THRESHOLD:
                        continue

                    normalized = text.lower().strip()

                    # Dedup: same session + same normalized text
                    cursor.execute(
                        """
                        SELECT id FROM conversational_entries
                        WHERE user_id = %s AND session_id = %s
                        AND normalized_text ILIKE %s
                        """,
                        (user_id, session_id, f"%{normalized}%"),
                    )

                    if cursor.fetchone():
                        continue

                    cursor.execute(
                        """
                        INSERT INTO conversational_entries
                        (user_id, session_id, text, normalized_text, item_type, confidence)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            user_id,
                            session_id,
                            text,
                            normalized,
                            item.get("item_type"),
                            confidence,
                        ),
                    )

        await asyncio.to_thread(_sync_save)

    except Exception as e:
        logger.error(f"Conversational entry extraction failed: {e}")
