"""
Tier 1 / Tier 2 Session Memory.

Tier 1: Always-loaded at session start. Zero retrieval cost.
    - User profile, taste ledger, wardrobe knowledge, last session summary.
    - Called once via load_tier1_memory(), cached on MiraController.

Tier 2: pgvector retrieval on specific triggers only.
    - Episodic session recall ("that interview outfit").
    - Uses OpenAI text-embedding-3-small (1536-dim), NOT FashionCLIP.
    - Only fires when triggered, not by default.
"""

import asyncio
import logging

from services.llm.model_router import get_model_for_task

logger = logging.getLogger(__name__)


def _sync_load_tier1(user_id: str, db) -> dict:
    """Synchronous DB work — called via asyncio.to_thread()."""
    with db.get_connection() as conn:
        cursor = conn.cursor()

        # User profile
        cursor.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
        user = cursor.fetchone() or {}

        # Recent distilled sessions — load the last 3 so the coaching prompt
        # can surface implicit continuity ("you've been doing smart casual
        # lately") without needing a separate pattern detector. At ~200
        # words per summary that's ~600 extra prompt tokens, well inside
        # budget. Fewer than 3 existing sessions is fine — empty tail.
        recent_sessions = []
        try:
            cursor.execute(
                """
                SELECT * FROM distilled_sessions
                WHERE user_id = %s ORDER BY distilled_at DESC LIMIT 3
                """,
                (user_id,),
            )
            recent_sessions = cursor.fetchall() or []
        except Exception:
            # Table may not exist yet if migrations haven't run
            pass
        last_session = recent_sessions[0] if recent_sessions else None

        # Wardrobe knowledge: conversational entries + closet items
        wardrobe = []
        try:
            cursor.execute(
                """
                SELECT text, 'conversational' as source FROM conversational_entries
                WHERE user_id = %s
                UNION ALL
                SELECT COALESCE(
                    category || ' ' || COALESCE(color, '') || ' ' || COALESCE(style, ''),
                    'unknown item'
                ), 'closet' as source
                FROM closet_items WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
                ORDER BY source
                LIMIT 200
                """,
                (user_id, user_id),
            )
            wardrobe = cursor.fetchall()
        except Exception:
            # conversational_entries table may not exist yet
            try:
                cursor.execute(
                    """
                    SELECT COALESCE(
                        category || ' ' || COALESCE(color, '') || ' ' || COALESCE(style, ''),
                        'unknown item'
                    ) as text, 'closet' as source
                    FROM closet_items WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
                    LIMIT 200
                    """,
                    (user_id,),
                )
                wardrobe = cursor.fetchall()
            except Exception:
                pass

    # Tolerant to pre-migration schema: users rows may lack style_dna/
    # gender_preference columns until migration 030 runs. Use .get() for
    # everything so this never raises, even on an unmigrated DB.
    # `preferences` and `style_dials` are the legacy columns that carry
    # taste/aesthetic data in production today.
    return {
        "taste_ledger": user.get("preferences") or user.get("taste_preferences") or {},
        # Phase A §1.2: preserve source tag so the prompt can tier confidence
        # (closet = assertive, conversational = hedged, else = uncategorized).
        # The coaching prompt's _format_wardrobe_for_prompt consumes this shape;
        # legacy list[str] callers are tolerated but should migrate.
        "wardrobe_knowledge": (
            [{"text": row["text"], "source": row.get("source") or "unknown"} for row in wardrobe]
            if wardrobe else []
        ),
        "color_palette": user.get("color_palette") or {},
        "aesthetic_fingerprint": user.get("style_dna") or user.get("style_dials") or {},
        "last_session_summary": dict(last_session) if last_session else None,
        # Recent sessions (up to 3, most-recent first) — gives Eura implicit
        # continuity. Empty list on first session.
        "recent_sessions": [dict(s) for s in recent_sessions],
        # Accumulating identity / life facts. Merged across all sessions by
        # the distillation service. Flat dict: name, occupation, pronouns, etc.
        "known_facts": user.get("known_facts") or {},
        "gender_preference": user.get("gender_preference"),
        # Phase A §2.4: three-register taste articulation. None = never extracted
        # (first-session consultation gate reads this); dict with confidence
        # >= 0.5 surfaces in the coaching prompt as the TASTE IDENTITY block.
        "taste_identity": user.get("taste_identity"),
    }


async def load_tier1_memory(user_id: str, db) -> dict:
    """Called once at session start. Wraps sync DB work in thread."""
    return await asyncio.to_thread(_sync_load_tier1, user_id, db)


async def embed_text_for_memory(text: str, openai_client) -> list:
    """
    General-purpose text embedding for session memory.
    Uses OpenAI text-embedding-3-small (1536-dim), NOT FashionCLIP.
    """
    response = await openai_client.async_client.embeddings.create(
        model=get_model_for_task("memory_embedding"),
        input=text,
    )
    return response.data[0].embedding


async def retrieve_tier2_memory(trigger: str, user_id: str, db, openai_client) -> list:
    """
    Episodic session recall. Only called on specific triggers:
    - Occasion named ("that interview outfit")
    - User explicitly references past

    Cost: one embedding API call + one pgvector query per trigger.
    """
    try:
        query_embedding = await embed_text_for_memory(trigger, openai_client)

        def _sync_retrieve():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT *, 1 - (session_embedding <=> %s::vector) AS similarity
                    FROM distilled_sessions
                    WHERE user_id = %s
                    ORDER BY session_embedding <=> %s::vector
                    LIMIT 3
                    """,
                    (query_embedding, user_id, query_embedding),
                )
                return cursor.fetchall()

        results = await asyncio.to_thread(_sync_retrieve)
        # Threshold tuning notes:
        # - 0.75 was too strict for keyword queries like "that interview" —
        #   embedding a 2-word phrase against a full-session summary rarely
        #   clears 0.75 even for exact-topic matches.
        # - 0.5 surfaces exact-topic matches while still filtering out
        #   unrelated past sessions. False-positive cost is low: the coaching
        #   prompt says "if weak match, ask a clarifier instead of guessing."
        return [dict(r) for r in results if r.get("similarity", 0) > 0.5]
    except Exception as e:
        logger.error(f"Tier 2 retrieval failed: {e}")
        return []
