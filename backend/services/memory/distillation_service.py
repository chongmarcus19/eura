"""
Session Distillation Service.

Fire-and-forget after session ENDED.
Compresses raw session logs into structured summary for Tier 1/2 memory.

The distillation prompt is the product lever for "what Eura remembers" —
a friend doesn't recall every outfit, they recall preferences, patterns,
standout moments, and life context. We extract:
  - occasion, items_worn, decisions_made, outcome  (the base session facts)
  - preference_facts    — stable preferences ("I prefer loose fits")
  - soft_rejections     — rejections WITH context, go into taste_signals
  - life_facts          — episodic non-styling context ("sister's wedding in May")
  - what_worked         — specific outcomes ("got compliments on the blazer")
  - identity_facts      — accumulating across sessions into users.known_facts

Cost: ~$0.002/session (LLM) + ~$0.0001 (embedding). Never raises — failure
is logged, not propagated.
"""

import asyncio
import json
import logging
import re
import time

from services.llm.model_router import get_model_for_task

logger = logging.getLogger(__name__)


_DISTILLATION_SYSTEM_MSG = """You are distilling a styling session transcript into a structured summary.

Extract ONLY facts grounded in the transcript. Do NOT infer or invent.
If a field has no evidence, return an empty list/null.

Return JSON with this exact shape:
{
  "occasion": str|null,                   // e.g. "tech interview", "casual brunch", null if unclear
  "items_worn": [str],                    // specific garments the user wore/planned to wear
  "decisions_made": [str],                // what was decided ("swapped shorts for chinos")
  "outcome": "satisfied"|"unsatisfied"|"unknown",

  "taste_signals": [                      // preference direction + reason
    {"signal": "prefers tailored fits", "direction": "positive"},
    {"signal": "dislikes oversized tops", "direction": "negative"}
  ],

  "preference_facts": [                   // stable, durable preferences THE USER stated about
                                          // themselves — the kind of things a friend remembers
                                          // about you. Direct quotes when possible. Never Eura's.
    "I hate skinny jeans",
    "I always feel overdressed at work",
    "I prefer loose fits"
  ],

  "soft_rejections": [                    // rejections WITH context, not bare dismissals
    {"item": "boots", "reason": "said they don't feel like them today"},
    {"item": "pink oxford", "reason": "wanted something warmer"}
  ],

  "life_facts": [                         // episodic, non-styling context — upcoming events,
                                          // life situations, emotional states. NOT wardrobe.
    "sister's wedding is next month",
    "new job starting Monday",
    "always feels anxious about interviews"
  ],

  "what_worked": [                        // specific positive moments the USER reported — what
                                          // got complimented, what felt right to THEM, what
                                          // landed. More specific than just "satisfied."
                                          // Eura's own verdict on the outfit is not evidence
                                          // that anything worked.
    "got compliments on the blazer",
    "user said they felt confident",
    "user said the tonal grey read cleaner than they expected"
  ],

  "identity_facts": {                     // accumulating facts about WHO the user is. These
                                          // merge into users.known_facts across sessions.
                                          // Only include what was directly stated; null/omit
                                          // every field the transcript does NOT state.
    "name": null,                         // e.g. "Marcus" — ONLY if the user gave their name
    "pronouns": null,                     // e.g. "he/him" — ONLY if stated or unambiguous
    "occupation": null,                   // e.g. "software engineer" — ONLY if the user said it
    "relationship_status": null,
    "body_notes": null,                   // e.g. "prefers relaxed fit through the chest" — ONLY if stated
    "location": null
  }
}

Rules:
- The values in the shape above are FORMAT examples, NOT defaults. Never copy them. Emit only
  what THIS transcript actually states — if the user never gave their name, name is null, even
  though the example shows a name. Copying an example value is a fabrication that gets stored as
  permanent memory.
- Quote the user's own phrasing when possible — "I hate skinny jeans" beats "dislikes slim cuts."
- For identity_facts, only include fields the user stated directly. Unknown → null or omit.
- Empty arrays ([]) are fine when nothing applies. Never invent.
- Soft rejections MUST have context — a bare "no" isn't a rejection fact, it's noise.

CRITICAL — items_worn must be GARMENTS FROM THIS SESSION ONLY:
Sometimes Eura references items from PAST sessions in the transcript ("for that
interview you wore the navy blazer"). Those items are NOT "items_worn" for the
current session — they're recall content from a different session's memory.
- items_worn = only garments the user STATED they are wearing, plan to wear,
  or discussed as part of THIS session's outfit decisions.
- If Eura says "last time you wore X" and the user responds "okay, what's
  different this time", X is NOT items_worn for this session. It was last
  session's memory being recalled.
- When in doubt, EXCLUDE. Empty items_worn is correct when the session was
  about planning, discussing, or recalling rather than wearing something specific.

CRITICAL — preference_facts, what_worked and taste_signals are the USER'S, never Eura's:
The transcript has two speakers, labelled "User:" and "Eura:". Eura is a stylist; she
offers opinions, observations, rationales and framings constantly ("navy and charcoal is
clean", "the sneakers keep it from going too stiff", "you look better in a low-contrast
palette"). Those are HER judgments about an outfit. They are NOT facts about the user, no
matter how confidently she stated them.
- preference_facts, what_worked and taste_signals each require the USER to have said it, in
  a "User:" turn. If you cannot point to the user turn it came from, leave it out.
- Eura's suggestions, compliments, style calls and reasoning are NEVER any of the three —
  not even when the user agrees. "yeah" / "okay" / "that works" is agreement with a
  suggestion, not a preference, an outcome, or a taste signal of the user's own.
- Never write "user said X" / "he said X" about something Eura said. If the only speaker
  who said X is Eura, X does not go in these fields at all.
- If Eura proposed something and the user went along with it, that is decisions_made.
  decisions_made and items_worn are the right home for a session where the user was terse —
  empty preference_facts / what_worked / taste_signals is the correct output for a session
  where the user only reported what they wore.
- When you are unsure which speaker a phrase came from, EXCLUDE it.
Getting this wrong makes Eura quote her own words back at the user as "you said..." two
sessions later — she invents a memory of something they never told her.
"""


def _ground_identity_name(identity_facts: dict, transcript: str) -> dict:
    """Drop a `name` the transcript never literally contains.

    Structural backstop for the few-shot leak (board #52): the prompt's identity
    example used to carry a realistic name, and gpt-4o-mini copied it into
    sessions with no stated identity at a measured 66% rate. The prompt fix
    removes the vector; this removes the CLASS — identity_facts is the only
    writer of users.known_facts, the write is PERMANENT, and coaching actively
    uses the name ("if you know their name, use it occasionally"), so a
    fabricated one gets spoken back at a real user.

    Scoped to `name` DELIBERATELY. A genuinely-stated name is always a literal
    token in the transcript, so false-negative risk is ~zero. `occupation` and
    `body_notes` are legitimately PARAPHRASED by the extractor ("I write code"
    -> "software engineer") and must NOT be grounded this way — doing so would
    drop real facts. Those stay covered by the prompt fix alone.

    Matched on WORD BOUNDARIES, not as a bare substring: a short fabricated name
    ("Al", "Bo") is a substring of ordinary words ("also", "both") and would
    otherwise slip through. Boundary matching still accepts a genuinely-stated
    name in any casing or possessive form ("Daniel's").
    """
    if not isinstance(identity_facts, dict):
        return {}
    name = identity_facts.get("name")
    if not isinstance(name, str) or not name.strip():
        return identity_facts
    if re.search(rf"\b{re.escape(name.strip())}\b", transcript or "", re.IGNORECASE):
        return identity_facts
    logger.warning(
        f"[PIPELINE] stage=distillation | ungrounded_name_dropped={name!r} — "
        f"not present in transcript; refusing to write it to known_facts"
    )
    cleaned = dict(identity_facts)
    cleaned.pop("name", None)
    return cleaned


def _merge_identity_facts(existing: dict, new: dict) -> dict:
    """Merge new identity facts into accumulated known_facts.

    Last-write-wins on non-null new values. Preserves prior values when the
    new extraction has null/missing (i.e. the user didn't restate them this
    session). List/dict values are replaced wholesale — identity facts are
    flat strings in practice, so this is fine.
    """
    if not isinstance(existing, dict):
        existing = {}
    if not isinstance(new, dict):
        return existing
    merged = dict(existing)
    for key, value in new.items():
        if value is None or value == "" or value == [] or value == {}:
            continue
        merged[key] = value
    return merged


async def _merge_extractor_signals(db, user_id: str, session_id: str, summary: dict) -> dict:
    """Fold the live taste extractor's findings into this session's distillation.

    TWO PIPELINES WERE READING THE SAME CONVERSATION AND NOT SPEAKING (prod 2026-09-01).
    `controller/taste_context.py` logged `Extracted taste signals for user b3376daf:
    ['style_notes', 'dislikes_constraints']` on NINE separate turns of one session, writing each
    into `user_style_dna`. Minutes later this service reported `taste_signals=0 prefs=0` for that
    same session, because it re-derives everything from the raw transcript and never reads what
    the extractor already found. Three distilled sessions and taste_confidence=0.60 later, Eura
    still opened with "What's the occasion."

    They fail differently, which is why merging beats picking one: the extractor reads a 3-turn
    window IN ORDER and can afford to be liberal; the distiller reads the whole session and is
    deliberately strict about attribution ("anything Eura said is excluded even when the user
    agreed", "when in doubt, EXCLUDE"). A signal the strict pass declines is often one the liberal
    pass already banked with the turn in front of it.

    ADDITIVE ONLY, and marked. Extractor-sourced entries carry `source="extractor"` so a later
    reader can tell a distilled signal from a merged one, and nothing the distiller found is
    overwritten or dropped. Never raises — a merge failure must not cost the distillation.
    """
    try:
        dna = await asyncio.to_thread(db.get_user_style_preferences, user_id)
        if not dna:
            return summary

        merged = dict(summary)
        signals = list(merged.get("taste_signals") or [])
        _existing = {str(s.get("signal", "")).lower() for s in signals if isinstance(s, dict)}

        style_prefs = dna.get("style_preferences") or {}
        notes = style_prefs.get("style_notes") if isinstance(style_prefs, dict) else None
        for note in [notes] if isinstance(notes, str) else (notes or []):
            key = str(note or "").strip()
            if key and key.lower() not in _existing:
                signals.append({"signal": key, "direction": "positive", "source": "extractor"})
                _existing.add(key.lower())

        dislikes = dna.get("dislikes_constraints") or {}
        if isinstance(dislikes, dict):
            for bucket in ("items", "attributes"):
                for term in dislikes.get(bucket) or []:
                    key = str(term or "").strip()
                    if key and key.lower() not in _existing:
                        signals.append({"signal": key, "direction": "negative", "source": "extractor"})
                        _existing.add(key.lower())

        if len(signals) != len(merged.get("taste_signals") or []):
            logger.info(
                "[PIPELINE] stage=distillation | merge=extractor_signals | session=%s | distilled=%d | merged_total=%d",
                session_id,
                len(merged.get("taste_signals") or []),
                len(signals),
            )
        merged["taste_signals"] = signals
        return merged
    except Exception as e:  # noqa: BLE001 — a merge must never cost the distillation
        logger.warning("distillation: extractor-signal merge skipped (%s: %s)", type(e).__name__, e)
        return summary


async def distill_session_async(session_id: str, user_id: str, session_rejections: list[str] | None = None):
    """
    Compress raw session logs into a distilled summary.
    Called as fire-and-forget when FSM transitions to ENDED.
    """
    # 2026-05-26: [PIPELINE] Stage 8 — distillation. Logs fired/complete/failed
    # with extracted counts + latency so the cross-session memory path is
    # diagnosable from logs alone.
    _t0 = time.monotonic()
    logger.info(f"[PIPELINE] stage=distillation | status=fired | session={session_id} | user={user_id}")
    try:
        from services.llm import OpenAIClient
        from services.memory.session_memory import embed_text_for_memory
        from services.storage import ClosetDatabase

        db = ClosetDatabase()
        llm = OpenAIClient()

        # `timestamp` AS THE SECONDARY KEY, and it is not decoration. Until 2026-09-01 the writer
        # stamped `turn_number = len(conversation_history)`, a list truncated to 5, so every turn
        # from the fifth onward carried turn_number=5 and `ORDER BY turn_number` alone returned
        # them in whatever order the planner felt like. The writer is fixed, but rows already in
        # the table still carry the saturated value — this keeps THOSE readable in insertion order
        # instead of shuffled, which no migration can retroactively do for them.
        #
        # Read raw logs (sync DB -> thread)
        def _sync_read_turns():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT user_turn, eura_response FROM raw_session_logs
                    WHERE session_id = %s AND user_id = %s ORDER BY turn_number, timestamp
                    """,
                    (session_id, user_id),
                )
                return cursor.fetchall()

        turns = await asyncio.to_thread(_sync_read_turns)

        if not turns:
            logger.info(
                f"[PIPELINE] stage=distillation | status=no_turns | session={session_id} | "
                f"user={user_id} | latency_ms={(time.monotonic() - _t0) * 1000:.0f}"
            )
            return

        transcript = "\n".join([f"User: {t['user_turn']}\nEura: {t['eura_response']}" for t in turns])

        summary = await llm.analyze_with_text_async(
            prompt=transcript,
            system_message=_DISTILLATION_SYSTEM_MSG,
            model=get_model_for_task("memory_distillation"),
            response_format={"type": "json_object"},
        )

        if not isinstance(summary, dict):
            logger.warning(f"Distillation got non-dict summary for session={session_id}: {type(summary)}")
            return

        summary = await _merge_extractor_signals(db, user_id, session_id, summary)

        # Corrections the user made to the SHOP RESULTS this session ("this isn't streetwear",
        # "nothing technical"). They arrive as taste-direction terms rather than as items, so they
        # ride in on `soft_rejections`, whose existing write path already folds them into
        # `taste_signals` as negatives. Optional and additive: a session with no corrections is
        # byte-identical to before.
        if session_rejections:
            _sr = list(summary.get("soft_rejections") or [])
            _known = {str(r.get("item", "")).lower() for r in _sr if isinstance(r, dict)}
            for term in session_rejections:
                key = str(term or "").strip()
                if key and key.lower() not in _known:
                    _sr.append({"item": key, "reason": "corrected the shop results mid-session"})
                    _known.add(key.lower())
            summary["soft_rejections"] = _sr
            logger.info(
                "[PIPELINE] stage=distillation | merge=session_rejections | session=%s | count=%d",
                session_id,
                len(session_rejections),
            )

        # Embed for Tier 2 retrieval — include life_facts so "sister's wedding"
        # queries match even when the items aren't the main signal.
        embed_parts = [
            summary.get("occasion", "") or "",
            " ".join(summary.get("items_worn", []) or []),
            " ".join(summary.get("life_facts", []) or []),
        ]
        embed_text = " ".join(p for p in embed_parts if p).strip() or "session"
        embedding = await embed_text_for_memory(embed_text, llm)

        identity_facts = summary.get("identity_facts") or {}
        if not isinstance(identity_facts, dict):
            identity_facts = {}
        # Backstop: never persist a name the transcript doesn't actually contain.
        identity_facts = _ground_identity_name(identity_facts, transcript)

        # Write distilled session + merge identity facts into users.known_facts
        def _sync_write():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO distilled_sessions
                    (session_id, user_id, occasion, items_worn, decisions_made,
                     outcome, taste_signals, preference_facts, life_facts,
                     what_worked, session_embedding)
                    VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb,
                            %s::jsonb, %s::jsonb, %s::jsonb, %s::vector)
                    ON CONFLICT (session_id) DO NOTHING
                    """,
                    (
                        session_id,
                        user_id,
                        summary.get("occasion"),
                        json.dumps(summary.get("items_worn", [])),
                        json.dumps(summary.get("decisions_made", [])),
                        summary.get("outcome"),
                        # Fold soft_rejections into taste_signals as negative
                        # signals so Tier 1's signal stream has them in one place.
                        json.dumps(
                            (summary.get("taste_signals") or [])
                            + [
                                {
                                    "signal": f"declined {r.get('item', 'item')}",
                                    "direction": "negative",
                                    "reason": r.get("reason", ""),
                                }
                                for r in (summary.get("soft_rejections") or [])
                                if isinstance(r, dict)
                            ]
                        ),
                        json.dumps(summary.get("preference_facts", [])),
                        json.dumps(summary.get("life_facts", [])),
                        json.dumps(summary.get("what_worked", [])),
                        embedding,
                    ),
                )
                inserted_distillation = cursor.rowcount > 0
                mart_relevant = bool(
                    summary.get("taste_signals") or summary.get("preference_facts") or summary.get("soft_rejections")
                )
                if inserted_distillation and mart_relevant:
                    cursor.execute(
                        """
                        UPDATE users
                        SET mart_input_revision = mart_input_revision + 1
                        WHERE user_id = %s
                        """,
                        (user_id,),
                    )

                # Merge identity_facts into users.known_facts (accumulating)
                if identity_facts:
                    cursor.execute(
                        "SELECT known_facts FROM users WHERE user_id = %s",
                        (user_id,),
                    )
                    row = cursor.fetchone()
                    existing = {}
                    if row and row.get("known_facts"):
                        existing = row["known_facts"] if isinstance(row["known_facts"], dict) else {}
                    merged = _merge_identity_facts(existing, identity_facts)
                    if merged != existing:
                        cursor.execute(
                            "UPDATE users SET known_facts = %s::jsonb WHERE user_id = %s",
                            (json.dumps(merged), user_id),
                        )

        await asyncio.to_thread(_sync_write)
        logger.info(
            f"[PIPELINE] stage=distillation | status=complete | session={session_id} | "
            f"user={user_id} | turns={len(turns)} | occasion={summary.get('occasion')!r} | "
            f"items_worn={len(summary.get('items_worn') or [])} | "
            f"taste_signals={len(summary.get('taste_signals') or [])} | "
            f"prefs={len(summary.get('preference_facts') or [])} | "
            f"life_facts={len(summary.get('life_facts') or [])} | "
            # THE TWO COUNTS THAT DISAMBIGUATE A ZERO. Prod 2026-09-01 logged items_worn=0,
            # taste_signals=0, prefs=0, life_facts=0 on a 10-turn session and there was no way to
            # tell "the model extracted nothing" from "the model routed everything into
            # decisions_made" — the extraction rules are strict about attribution (anything Eura
            # said is excluded even when the user agreed), so the second is a real possibility
            # with a completely different fix. These were the only fields not counted.
            f"decisions={len(summary.get('decisions_made') or [])} | "
            f"what_worked={len(summary.get('what_worked') or [])} | "
            f"soft_rejections={len(summary.get('soft_rejections') or [])} | "
            # `identity_keys` counts the keys the model RETURNED, before null-stripping in
            # `_merge_identity_facts`. The prompt's identity block has exactly six fields, so
            # identity_keys=6 alongside zeros everywhere else is the signature of an empty
            # skeleton — the model extracted nothing — and NOT evidence that identity worked.
            # `identity_set` is the count that means what the old one looked like it meant.
            f"identity_keys={len(identity_facts)} | "
            f"identity_set={sum(1 for v in identity_facts.values() if v)} | "
            f"latency_ms={(time.monotonic() - _t0) * 1000:.0f}"
        )

    except Exception as e:
        logger.error(
            f"[PIPELINE] stage=distillation | status=failed | session={session_id} | "
            f"user={user_id} | error={type(e).__name__}: {e} | "
            f"latency_ms={(time.monotonic() - _t0) * 1000:.0f}"
        )
