"""
Heard-item extraction (the "heard" track of the two-track internal closet).

Extracts clothing items the user mentions owning from conversation and writes them
into `closet_items` as `source='heard'` rows — the same wardrobe table the seen/bought
tracks use, so the coaching prompt tiers all three by a single `source` + `confidence`
read (root CLAUDE.md phrasing discipline). Heard rows carry NO image embedding (there is no
photo), but DO carry a real FashionCLIP `text_embedding` — the same joint space the seen
track's image crops occupy — so a heard item is vector-searchable exactly like a seen one.
They start at the heard confidence anchor, decayed by recency at read time.

Runs async after Eura starts speaking. Never blocks the voice path. A regex pre-filter
avoids wasting LLM calls on turns that mention no wardrobe items ("yeah", "okay",
"what about shoes?").
"""

import asyncio
import logging
import re
from datetime import datetime, timezone

from services.closet.confidence import assign_confidence
from services.closet.text_embed import safe_text_embedding
from services.clothing_taxonomy import classify_clothing_item, derive_layer_position
from services.fashion.brand_graph import get_brand_graph
from services.llm.model_router import get_model_for_task

logger = logging.getLogger(__name__)

CONFIDENCE_THRESHOLD = 0.75

# Leading determiners/articles that don't change an item's identity. Stripped before the
# cross-session dedup key so "a navy blazer", "the navy blazer", and "navy blazer" collapse to
# one heard row instead of duplicating on every re-mention. Kept deliberately small/conservative
# — only tokens that never distinguish two different garments — so distinct items never merge.
_HEARD_LEADING_STOPWORDS = ("a ", "an ", "the ", "my ", "some ", "this ", "that ", "these ", "those ")


def _normalize_heard_name(text: str) -> str:
    """Canonicalize a heard mention for dedup: lowercase, collapse internal whitespace, and strip
    a leading article/determiner (and a leading "pair of", e.g. "a pair of loafers" -> "loafers")."""
    normalized = " ".join(text.lower().split())
    changed = True
    while changed:
        changed = False
        for stopword in _HEARD_LEADING_STOPWORDS:
            if normalized.startswith(stopword):
                normalized = normalized[len(stopword) :]
                changed = True
        if normalized.startswith("pair of "):
            normalized = normalized[len("pair of ") :]
            changed = True
    return normalized.strip()


def _denied_here(transcript: str, text: str) -> bool:
    """Did the user say he does NOT own THIS garment, in the clause that names it?

    Same thin-wrapper discipline as `_divested_here` below and for the same reason: ONE
    implementation of the question, in `item_state`, never a second copy here. `item_extractor`
    has called `denied_here` since T2; this writer never did, which is how a denial became an
    ownership row (board #157).
    """
    try:
        from controller.item_state import denied_here

        return denied_here(transcript, text)
    except Exception:  # pragma: no cover - never block a memory write on this
        return False


def _divested_here(transcript: str, text: str) -> bool:
    """Is THIS garment described as gone, in the clause that mentions it?

    Thin wrapper over `item_state.divested_here` — ONE implementation of this
    question, not a second copy here. The first version of this function carried its
    own clause splitter, that splitter broke on "and", and "i sold the vest and the
    parka" leaked the parka. Meanwhile `item_extractor` was asking the same question
    of the WHOLE sentence and over-applying it. Two copies, two scopes, both wrong,
    in opposite directions.
    """
    try:
        from controller.item_state import divested_here

        return divested_here(transcript, text)
    except Exception:  # pragma: no cover - never block a memory write on this
        return False


def _detect_brand(*spans: str | None) -> str | None:
    """The canonical brand name for a heard mention — ONLY when the user literally named one.

    Grounded in the curated brand graph's own detector (`brand_graph.detect_brands_in_text`, the
    same matcher coaching already runs on every turn), so a "brand" that isn't a brand we know
    can't get onto the row. Returns the display `full_name` ("Taylor Stitch", "H&M") because
    that's what the coaching prompt renders back to the user, not the slug.

    Scoped to the EXTRACTED MENTION SPANS, never the whole turn. That scoping is the safety
    property: "I wore my Uniqlo oxford with my old blazer" must not stamp Uniqlo on the blazer.
    No match -> None, which is the correct and expected outcome for "my navy blazer" — inventing
    a brand would have Eura say "your Uniqlo blazer" about a garment nobody identified.
    """
    text = " ".join(s for s in spans if isinstance(s, str) and s.strip())
    if not text:
        return None
    try:
        matches = get_brand_graph().detect_brands_in_text(text, max_brands=1)
    except Exception as e:  # a brand-graph hiccup must not cost the whole turn's extraction
        logger.debug(f"Heard brand detection failed: {e}")
        return None
    if not matches:
        return None
    record = matches[0]
    name = record.get("full_name") or record.get("brand")
    return name.strip() if isinstance(name, str) and name.strip() else None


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
                "A garment they say they GOT RID OF is not owned — if they sold it, donated it, "
                "gave it away or no longer have it, do not return it at all. "
                "A garment they DENY owning is not owned either — if they say they never owned it, "
                "never said they owned it, do not own it or do not have it, do not return it at "
                "all. A correction is the strongest signal about their own wardrobe, and the "
                "clause will still contain the garment's name. "
                "Keep the user's own wording in `text`, INCLUDING the brand when they named one "
                '("my Uniqlo oxford", "the Taylor Stitch chore coat"). Never add a brand they '
                "did not say. "
                'Return JSON: {"items": [{"text": str, "item_type": str, "confidence": float}]}'
            ),
            model=get_model_for_task("memory_extraction"),
            response_format={"type": "json_object"},
        )

        items = result.get("items", []) if isinstance(result, dict) else []
        if not items:
            return

        def _sync_save():
            now = datetime.now(timezone.utc)
            for item in items:
                if not isinstance(item, dict):
                    continue
                text = item.get("text")
                extract_conf = item.get("confidence", 0)
                if not text or not isinstance(text, str) or extract_conf < CONFIDENCE_THRESHOLD:
                    continue

                # A DIVESTED GARMENT IS NOT AN OWNED GARMENT. See `_divested_here`.
                if _divested_here(transcript, text):
                    logger.info("[HEARD] skipping %r — divested in this turn", text)
                    continue

                # A DENIED GARMENT IS NOT AN OWNED GARMENT EITHER, and this writer never asked.
                #
                # Board #157, wave run `correction_ownership` warm-aeaf2ad8. The user says
                # "i never said i owned chelsea boots"; she agrees in speech; and the state line on
                # that same turn gains `chelsea boots`. THE CORRECTION ADDED THE GARMENT IT DENIED.
                #
                # `denied_here` already existed for exactly this (T2, 2026-08-25) and
                # `item_extractor` has called it since — this writer only ever asked about
                # DIVESTMENT, which is a different claim: divestment says the garment existed and
                # is gone, denial says it was never there. Same shape as C2 and V4 gap 2: the rule
                # was written, and the call site that needed it did not reach it.
                #
                # THIS OUTRANKS EVERY OTHER CONFIDENCE SOURCE, per #157, and it matters more now
                # than it did in August: distillation actually writes to memory this round, so a
                # denial recorded as ownership persists across sessions and comes back in session
                # two as a high-confidence fact.
                if _denied_here(transcript, text):
                    logger.info("[HEARD] skipping %r — the user DENIED owning it in this turn", text)
                    continue

                normalized = _normalize_heard_name(text)
                item_type = item.get("item_type")

                # Cross-session dedup: skip if the user already has an ACTIVE heard row for the
                # same item (normalized name). A repeat mention shouldn't inflate the wardrobe;
                # it refreshes recency instead (bump last_referenced_at so decay resets).
                if _touch_existing_heard(db, user_id, normalized, now):
                    continue

                # Classify the mention up to a canonical category/layer so a heard "navy blazer"
                # occupies the same slot a seen blazer would. Use the LLM's item_type when present,
                # else the raw text (always non-empty). classify_clothing_item NEVER returns None
                # (unknown → ('top','tees')), so category is always set — closet_items.category is
                # NOT NULL, and a missing item_type must not crash the whole turn's extraction.
                category, subcategory = classify_clothing_item(item_type or text)
                layer_position = derive_layer_position(category, subcategory)

                # Heard confidence is provenance-based (the heard anchor), NOT the extraction
                # confidence — "how sure we are they said it" is a different axis than the phrasing
                # tier. Recency decay is applied at read time from last_referenced_at.
                #
                # Real FashionCLIP text_embedding so the heard item is vector-searchable in the same
                # joint space as the seen track's image crops (degrades to NULL without CV weights;
                # never blocks the write). Embedded from the LLM-normalized item_type when present
                # (e.g. "navy blazer") else the raw mention — the same signal that drives category.
                text_embedding = safe_text_embedding(item_type or text)

                # Brand, only when the user actually named one in THIS mention. Until this
                # landed, closet_items.brand was NULL for every real user and the bought/seen
                # phrasing tier ("the Taylor Stitch blazer") was structurally unreachable — the
                # read half (#423) rendered a column nothing ever wrote. None stays the norm.
                brand = _detect_brand(text, item_type)

                db.add_seen_item(
                    user_id=user_id,
                    name=text,
                    category=category,
                    subcategory=subcategory,
                    brand=brand,
                    layer_position=layer_position,
                    source="heard",
                    confidence=assign_confidence(source="heard"),
                    text_embedding=text_embedding,
                    last_referenced_at=now,
                    semantic_data={
                        "heard": True,
                        "item_type": item_type,
                        "session_id": session_id,
                        "normalized_text": normalized,
                        "extraction_confidence": extract_conf,
                    },
                )

        await asyncio.to_thread(_sync_save)

    except Exception as e:
        logger.error(f"Heard-item extraction failed: {e}")


def _touch_existing_heard(db, user_id: str, normalized_text: str, now) -> bool:
    """Return True (and refresh recency) if the user already has an ACTIVE heard row whose
    normalized name matches. Matching is on the normalized_text stashed in semantic_data, so a
    re-mention bumps last_referenced_at (recency reset) rather than inserting a duplicate."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT item_id FROM closet_items
            WHERE user_id = %s AND source = 'heard' AND lifecycle_state = 'ACTIVE'
            AND lower(semantic_data->>'normalized_text') = %s
            LIMIT 1
            """,
            (user_id, normalized_text),
        )
        row = cursor.fetchone()
        if not row:
            return False
        cursor.execute(
            "UPDATE closet_items SET last_referenced_at = %s WHERE item_id = %s",
            (now, row["item_id"]),
        )
        return True
