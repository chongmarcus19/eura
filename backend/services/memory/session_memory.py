"""
Tier 1 / Tier 2 Session Memory.

Tier 1: Always-loaded at session start. Zero retrieval cost.
    - User profile, taste ledger, wardrobe knowledge, last session summary.
    - Called once via load_tier1_memory(), cached on EuraController.

Tier 2: pgvector retrieval on specific triggers only.
    - Episodic session recall ("that interview outfit").
    - Uses OpenAI text-embedding-3-small (1536-dim), NOT FashionCLIP.
    - Only fires when triggered, not by default.
"""

import asyncio
import logging
from datetime import datetime, timezone

from services.closet.confidence import assign_confidence, decay
from services.llm.model_router import get_model_for_task

logger = logging.getLogger(__name__)


def _shape_wardrobe(rows) -> list[dict]:
    """Rows from the closet_items wardrobe query → [{text, source, confidence}] for the coaching
    prompt. NULL source (legacy pre-D1 row) → the assertive `seen` default; NULL confidence →
    the source's anchor (assign_confidence); confidence is then recency-decayed at read time."""
    if not rows:
        return []
    now = datetime.now(timezone.utc)
    shaped = []
    for row in rows:
        source = row.get("source") or "seen"
        conf = row.get("confidence")
        if conf is None:
            conf = assign_confidence(source=source)
        shaped.append(
            {
                "text": row["text"],
                "source": source,
                "confidence": decay(conf, row.get("last_referenced_at"), now),
                # Carried for ALL source tiers where it is known. The confidence tiers above
                # already govern how assertively she names an item; brand is data she was
                # already storing and could not see, not a new rule. NULL/blank stays absent.
                "brand": (row.get("brand") or "").strip() or None,
                # T1 — CARRIED, NOT DROPPED. `seed_from_wardrobe` folds these straight
                # back onto the ItemState rows, so a session opens knowing the overshirt
                # is boxy on him. Without this the axes are written at session end and
                # never read again, which is a database column pretending to be memory.
                #
                # `.get` throughout because the row shape depends on which migration the
                # database is on — see the fallback query above.
                "fit_concern": row.get("fit_concern") or None,
                "condition_issue": row.get("condition_issue") or None,
                "wants_replacement": bool(row.get("wants_replacement")),
                "wants_variant": row.get("wants_variant") or None,
                "general_dislike": bool(row.get("general_dislike")),
            }
        )
    return shaped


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

        # Wardrobe knowledge: the single source of truth is now closet_items, source-tagged
        # (seen / bought / heard — all three tracks live in one table). The coaching prompt tiers
        # phrasing confidence off (source, confidence); confidence is decayed by recency at read
        # time below (no background job), so a long-unmentioned heard item goes stale.
        wardrobe = []
        # T1 (mig 062) — WHICH COLUMNS EXIST, ASKED RATHER THAN GUESSED.
        #
        # The first version of this ran the full SELECT and caught the failure, on the
        # reasoning that a database one migration behind should still coach. That is the
        # right intent and the wrong mechanism: psycopg2 ABORTS THE TRANSACTION on
        # UndefinedColumn, so every later query on the connection raises
        # InFailedSqlTransaction — including the fallback. The wardrobe came back EMPTY
        # rather than degraded.
        #
        # It cost a whole warm behaviour. `eura_mcp.server` does not run migrations (only
        # api/main.py's lifespan does), so every harness run hit an un-migrated dev DB and
        # every WARM run silently became a cold one: six seeded `closet_items` rows
        # present, `wardrobe_knowledge` empty, `owns` empty on turn 1. CD's live probe
        # caught it and I attributed it to the harness seeder, which had written the rows
        # correctly all along.
        #
        # So ask the catalog first. One cheap query, no exception, no aborted transaction,
        # and the degraded path is chosen deliberately instead of discovered by failure.
        # TWO LITERAL QUERIES, NOT AN INTERPOLATED ONE. CLAUDE.md's rule is absolute —
        # never an f-string in SQL — and while the interpolated value here would have
        # been a constant I chose rather than anything user-supplied, a rule with an
        # incident behind it does not want a judgement call at each call site.
        _WARDROBE_SELECT_WITH_PREDICATION = """
            SELECT
                COALESCE(
                    NULLIF(TRIM(name), ''),
                    NULLIF(TRIM(category || ' ' || COALESCE(color, '')), ''),
                    'unknown item'
                ) AS text,
                source, confidence, last_referenced_at, brand,
                fit_concern, condition_issue, wants_replacement, wants_variant, general_dislike
            FROM closet_items
            WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
            ORDER BY source, last_referenced_at DESC NULLS LAST
            LIMIT 200
        """
        _WARDROBE_SELECT_BASE = """
            SELECT
                COALESCE(
                    NULLIF(TRIM(name), ''),
                    NULLIF(TRIM(category || ' ' || COALESCE(color, '')), ''),
                    'unknown item'
                ) AS text,
                source, confidence, last_referenced_at, brand
            FROM closet_items
            WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
            ORDER BY source, last_referenced_at DESC NULLS LAST
            LIMIT 200
        """
        try:
            cursor.execute(
                """
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'closet_items' AND column_name = 'fit_concern'
                """
            )
            _query = _WARDROBE_SELECT_WITH_PREDICATION if cursor.fetchone() else _WARDROBE_SELECT_BASE
        except Exception:
            _query = _WARDROBE_SELECT_BASE
        try:
            cursor.execute(_query, (user_id,))
            wardrobe = cursor.fetchall()
        except Exception:
            # closet_items may lack the D1 source/confidence columns on an unmigrated DB.
            logger.warning("[TIER1] wardrobe query failed; coaching without a closet this session")

    # Tolerant to pre-migration schema: users rows may lack style_dna/
    # gender_preference columns until migration 030 runs. Use .get() for
    # everything so this never raises, even on an unmigrated DB.
    # `preferences` and `style_dials` are the legacy columns that carry
    # taste/aesthetic data in production today.
    return {
        "taste_ledger": user.get("preferences") or user.get("taste_preferences") or {},
        # Wardrobe rows carry {text, source, confidence} so _format_wardrobe_for_prompt can
        # tier phrasing (bought/seen/heard, by recency). Confidence is decayed here at read time
        # from last_referenced_at; a NULL source (legacy pre-D1 row) reads as the assertive
        # `seen` default, a NULL confidence falls back to the source's anchor.
        "wardrobe_knowledge": _shape_wardrobe(wardrobe),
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
