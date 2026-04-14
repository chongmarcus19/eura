"""
Session Distillation Service.

Fire-and-forget after session ENDED.
Compresses raw session log into structured summary for Tier 1/2 memory.
Cost: ~$0.002/session (LLM) + ~$0.0001 (embedding).

Never raises — failure is logged, not propagated.
"""

import asyncio
import json
import logging

from services.llm.model_router import get_model_for_task

logger = logging.getLogger(__name__)


async def distill_session_async(session_id: str, user_id: str):
    """
    Compress raw session logs into a distilled summary.
    Called as fire-and-forget when FSM transitions to ENDED.
    """
    try:
        from services.llm import OpenAIClient
        from services.memory.session_memory import embed_text_for_memory
        from services.storage import ClosetDatabase

        db = ClosetDatabase()
        llm = OpenAIClient()

        # Read raw logs (sync DB -> thread)
        def _sync_read_turns():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT user_turn, eura_response FROM raw_session_logs
                    WHERE session_id = %s AND user_id = %s ORDER BY turn_number
                    """,
                    (session_id, user_id),
                )
                return cursor.fetchall()

        turns = await asyncio.to_thread(_sync_read_turns)

        if not turns:
            return

        transcript = "\n".join(
            [f"User: {t['user_turn']}\nEura: {t['eura_response']}" for t in turns]
        )

        summary = await llm.analyze_with_text_async(
            prompt=transcript,
            system_message=(
                "Summarize this styling session. Extract key facts only. "
                'Return JSON: {"occasion": str|null, "items_worn": [str], '
                '"decisions_made": [str], "outcome": "satisfied"|"unsatisfied"|"unknown", '
                '"taste_signals": [{"signal": str, "direction": "positive"|"negative"}]}'
            ),
            model=get_model_for_task("memory_distillation"),
            response_format={"type": "json_object"},
        )

        if not isinstance(summary, dict):
            logger.warning(f"Distillation got non-dict summary for session={session_id}: {type(summary)}")
            return

        # Embed for Tier 2 retrieval using general-purpose text embedding
        embed_text = f"{summary.get('occasion', '')} {' '.join(summary.get('items_worn', []))}"
        embedding = await embed_text_for_memory(embed_text, llm)

        # Write distilled session (sync DB -> thread)
        def _sync_write():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO distilled_sessions
                    (session_id, user_id, occasion, items_worn, decisions_made,
                     outcome, taste_signals, session_embedding, turn_count)
                    VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb, %s::vector, %s)
                    ON CONFLICT (session_id) DO NOTHING
                    """,
                    (
                        session_id,
                        user_id,
                        summary.get("occasion"),
                        json.dumps(summary.get("items_worn", [])),
                        json.dumps(summary.get("decisions_made", [])),
                        summary.get("outcome"),
                        json.dumps(summary.get("taste_signals", [])),
                        embedding,
                        len(turns),
                    ),
                )

        await asyncio.to_thread(_sync_write)
        logger.info(f"Session {session_id[:8]} distilled ({len(turns)} turns)")

    except Exception as e:
        logger.error(f"Distillation failed session={session_id}: {e}")
