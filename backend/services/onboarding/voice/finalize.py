"""Move the conversation out of the scratch table and into Eura's actual memory.

Everything before this commit is bookkeeping. This is the step that makes session 1
different: the answers stop being rows in `onboarding_accumulator` and become
`users.known_facts`, taste terms in `user_style_dna`, and a `taste_identity` anchor
the coaching prompt renders.

FOUR WRITES, EACH THROUGH THE EXISTING WRITER, none of them new plumbing:
  1. known_facts        — `_merge_identity_facts` from the distillation service
  2. taste terms        — `upsert_taste_extraction`, source `onboarding_voice`
  3. taste_identity     — `upsert_taste_identity` at 0.50, with the verbatim quotes
  4. raw_session_logs   — the append-only training corpus

AND ONE WRITE THAT MUST NEVER HAPPEN: `distilled_sessions`. The coaching formation
window is `1 <= count_distilled_sessions <= 3` and it counts ROWS, so a row from
here would consume a slot and close the window at the end of coaching session 2 —
measured on the seeded-persona arc (docs/analysis/ARC10_BASELINE.md), confirmed as
board #138 Q1. There is a permanent test asserting the count stays 0.

IDEMPOTENT BY CONSTRUCTION, because `complete_run` is a CAS the writers run BEFORE:
a crash mid-write leaves the run `awaiting_finalize` and the next `/state` re-kicks
it. `upsert_taste_identity` is confidence-monotonic, `upsert_taste_extraction` gets
the FIXED `onboarding` session marker so a repeat can't inflate conviction, and
known_facts is a last-write-wins merge of the same values. Losing a finalize costs a
cold session 1; repeating one costs nothing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from services.fashion.color_vocab import is_color_term
from services.memory.distillation_service import _ground_identity_name, _merge_identity_facts
from services.onboarding.voice import store
from services.onboarding.voice.prompts import get_prompt
from services.taste.confidence import ONBOARDING_SESSION, SOURCE_ONBOARDING_VOICE

logger = logging.getLogger(__name__)

# How long finalize will wait for extractions still running from the last turn or
# two. They were dispatched as the user was answering, so in practice everything
# has landed; this exists so a slow tail doesn't silently drop the final answer.
# Bounded because a user is sitting on a "setting up..." screen.
PENDING_EXTRACTION_TIMEOUT_S = 6.0
_POLL_INTERVAL_S = 0.4

# The anchor is written only when there's something behind it (board #137 §5 Q5):
# at least two answers that extracted, and at least one verbatim quote. Below that
# we still write known_facts and the taste terms — they're independently gated and
# independently useful — but an anchor sentence synthesized from one thin answer
# would be a confident summary of almost nothing, and the coaching prompt renders
# it as if Eura had concluded it.
MIN_OK_EXTRACTIONS_FOR_ANCHOR = 2

# A taste descriptor is "tailored" or "low contrast" — one or two words, and it
# describes the clothes. Two shapes of speech fragment get past the extractor and
# both read as nonsense once composed into the anchor sentence:
#   - too long   — "everything sat right"
#   - not a descriptor at all — "no tie" (a garment choice), "it all worked"
# Length catches the first; a leading determiner, negation or pronoun catches the
# second. Deliberately a small explicit list rather than anything cleverer: the
# only job is to keep the lead position clean, and a descriptor wrongly dropped
# costs one word in a sentence that has two others.
_MAX_ANCHOR_TERM_WORDS = 2
_NON_DESCRIPTOR_LEADS = frozenset({"no", "not", "nothing", "never", "everything", "it", "that", "this", "they", "i"})


def _is_anchor_descriptor(term: str) -> bool:
    words = term.strip().lower().split()
    if not words or len(words) > _MAX_ANCHOR_TERM_WORDS:
        return False
    return words[0] not in _NON_DESCRIPTOR_LEADS


def _collect(turns: list[store.OnboardingTurn]) -> dict[str, dict[str, Any]]:
    """Fold turns into `{prompt_id: fields}`, last successful answer winning.

    Last-wins matters for a re-asked prompt: the second attempt is the one the
    user actually completed.
    """
    out: dict[str, dict[str, Any]] = {}
    for turn in turns:
        if turn.extraction_status != store.EXTRACTION_OK:
            continue
        fields = (turn.extracted or {}).get("fields") or {}
        if fields:
            out[turn.prompt_id] = fields
    return out


def _all_quotes(turns: list[store.OnboardingTurn]) -> list[str]:
    """Every verbatim fragment, in ask order, deduped case-insensitively.

    These are the payload that outlives everything else here: `upsert_taste_identity`
    accumulates `user_phrasing` independent of its confidence branch, so a stronger
    coaching extraction replaces the anchor sentence and leaves these standing.
    """
    seen: set[str] = set()
    quotes: list[str] = []
    for turn in turns:
        for quote in (turn.extracted or {}).get("quotes") or []:
            if not isinstance(quote, str):
                continue
            cleaned = quote.strip()
            key = cleaned.lower()
            if cleaned and key not in seen:
                seen.add(key)
                quotes.append(cleaned)
    return quotes


def build_identity_facts(collected: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The `known_facts` payload — identity only, never wardrobe.

    `known_facts` is the identity store: proportions, occupation, life context.
    Garments live in the internal closet, and putting "owns a navy suit" here would
    be writing wardrobe into the one place the product decision says it must not go.
    """
    facts: dict[str, Any] = {}
    intro = collected.get("intro_who", {})
    for key in ("name", "occupation", "location"):
        if intro.get(key):
            facts[key] = intro[key]

    fit = collected.get("fit_body", {})
    if fit.get("fit_preferences"):
        # Joined into one line because `known_facts` values are flat strings that
        # get rendered into a prompt, not a structure anything queries.
        facts["body_notes"] = "; ".join(fit["fit_preferences"][:3])

    life = list(intro.get("life_context") or [])
    occasions = collected.get("occasions", {})
    life += list(occasions.get("life_context") or [])
    if occasions.get("occasions"):
        life.append("dresses for: " + ", ".join(occasions["occasions"][:3]))
    if occasions.get("dress_codes"):
        life.append("dress codes: " + ", ".join(occasions["dress_codes"][:2]))
    if life:
        facts["life_context"] = "; ".join(life[:4])

    return facts


# Basic colour words the SHARED vocabulary doesn't know. `COLOR_FAMILY` in
# `services/fashion/color_vocab` covers 14 families built for MART RETRIEVAL — the
# colours products actually come in — so it has navy, olive and burgundy but no
# yellow, pink, red, orange or purple. Fine for matching a boot; wrong for routing
# "I never wear yellow", which lands in `dislikes_constraints.attributes` instead of
# `color_preferences.avoids` and so is invisible to the feed's colour rejection.
#
# Supplemented LOCALLY rather than fixed upstream on purpose: `color_vocab` is
# shared with the Mart and the look resolver, and its docstring records what
# happened last time its routing changed ("Japanese raw denim" read as a colour,
# which cost a whole feed). Widening it is Marcus's call on his own lane; this list
# keeps onboarding correct in the meantime. Raised on the board.
_SUPPLEMENTARY_COLOUR_WORDS = frozenset(
    {
        "yellow",
        "pink",
        "red",
        "orange",
        "purple",
        "violet",
        "gold",
        "silver",
        "teal",
        "turquoise",
        "maroon",
        "mustard",
        "neon",
        "pastel",
        "fluorescent",
    }
)


def _is_colour(term: str) -> bool:
    """Does this avoid belong in the colour lane or the attribute lane?

    One deterministic rule, applied at the writer, because BOTH stores have to
    agree — a term in the wrong one is a dislike Eura holds but the feed can't see.

    TOKEN-WISE, not whole-term. Measured on the first real Qwen run: he said
    "bright yellows or neon", and whole-term matching sent both to the attribute
    lane, where the feed's colour rejection never looks. People state colours with
    modifiers and in the plural; "yellow" on its own is the rare form.

    The garment guard is what keeps this from becoming the bug `color_vocab`'s own
    docstring records — "navy blazer" is a GARMENT the user avoids, not a colour,
    and routing it to the colour lane would strip navy from a wardrobe over one
    disliked jacket.
    """
    if is_color_term(term):
        return True

    from services.mart.garment_vocab import has_garment_noun

    if has_garment_noun(term):
        return False

    for token in re.findall(r"[a-z]+", term.lower()):
        # Crude de-pluralisation: "yellows" -> "yellow". Enough for spoken colour
        # words, and wrong only for words no colour vocabulary contains.
        singular = token[:-1] if token.endswith("s") and len(token) > 3 else token
        if singular in _SUPPLEMENTARY_COLOUR_WORDS or is_color_term(singular):
            return True
    return False


def build_taste_extraction(collected: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The `upsert_taste_extraction` payload, in the canonical coaching lanes.

    Same lanes the quiz path normalizes into (`quiz_taste.normalize_quiz_preferences`),
    so a term that arrives by voice and the same term from the form land in one place
    rather than in two stores that disagree.

    THE COLOUR SPLIT lives here rather than in the extractor: a stated dislike routes
    by KIND — colours to `color_preferences.avoids`, everything else to
    `dislikes_constraints.attributes` — and both destinations have to agree on one
    deterministic rule. `is_color_term` is that rule, already shared with the Mart
    and the look resolver.
    """
    extraction: dict[str, Any] = {}

    # ONLY LANES A READER KNOWS. `upsert_taste_extraction` merges an allowlist of
    # style keys and silently drops everything else, which is exactly how the quiz
    # wrote camelCase nobody read for months (the bug `quiz_taste` exists to fix).
    # So: aesthetic_references, color_preferences, dislikes_constraints — all three
    # rendered by the coaching prompt and read by the mart feed — and nothing else.
    aesthetics: list[str] = []
    aesthetics += list(collected.get("style_now", {}).get("aesthetic_references") or [])
    aesthetics += list(collected.get("aspiration", {}).get("references") or [])
    # Brands ride the same lane rather than getting one of their own: a named brand
    # IS a style anchor here ("I'd steal Aime Leon Dore's whole thing"), the same
    # way "old money" is, and `STYLE_TERM_LANES` already reads it.
    aesthetics += list(collected.get("aspiration", {}).get("brands") or [])
    # "clean lines", "unfussy layering" — what they admire when they can't name
    # who they admire. Same lane: it is a style anchor either way.
    aesthetics += list(collected.get("aspiration", {}).get("admired_qualities") or [])
    if aesthetics:
        extraction["aesthetic_references"] = aesthetics[:8]

    # `best_outfit.liked_attributes` deliberately does NOT get written here. There is
    # no positive-attribute lane any reader consumes, and inventing one would be the
    # quiz bug again. It earns its keep in the anchor instead, which IS read.

    # Colours he says he WEARS. `gravitates_toward` is the lane the quiz has always
    # written from favouriteColors and the feed reads for colour targeting; without
    # this, a spoken "mostly navy and olive" was heard and then dropped, leaving
    # voice onboarding behind the form on positive colour.
    #
    # Worth knowing: writing a positive colour also PRUNES a matching stored avoid
    # (upsert_taste_extraction's un-learn path). That is the correct precedence —
    # the newer statement wins, and a false permanent avoid is the costlier error.
    liked_colors = list(collected.get("style_now", {}).get("colors") or [])

    avoids = list(collected.get("never_wear", {}).get("avoids") or [])
    avoid_colors = [a for a in avoids if _is_colour(a)]
    avoid_attributes = [a for a in avoids if not _is_colour(a)]
    color_lane: dict[str, list[str]] = {}
    if liked_colors:
        color_lane["gravitates_toward"] = liked_colors[:6]
    if avoid_colors:
        color_lane["avoids"] = avoid_colors
    if color_lane:
        extraction["color_preferences"] = color_lane
    if avoid_attributes:
        extraction["dislikes_constraints"] = {"attributes": avoid_attributes}

    return extraction


async def build_anchor(
    collected: dict[str, dict[str, Any]], quotes: list[str], llm_client=None
) -> dict[str, Any] | None:
    """The `taste_identity` seed, or None when there isn't enough behind it.

    TWO WAYS TO GET THE SENTENCE, and the first is now preferred: pick one the user
    actually SAID (`anchor.choose_anchor_quote`). The model selects an index from
    their own quotes and never writes text, which keeps the property the original
    all-deterministic version was protecting — the anchor cannot assert a taste
    nobody stated — while producing a sentence that reads, because a person wrote it.

    Composition from extracted terms is the FALLBACK. It survives because a
    mediocre anchor beats none, but it produced "unstructured, clean look, good fit
    — leans simple and structured" on real speech: a description of a blazer in the
    slot where his identity goes.

    Reuses `quiz_taste.synthesize_onboarding_anchor` so voice and quiz produce the
    SAME anchor shape at the SAME 0.50 confidence, which is the coaching inclusion
    threshold: rendered from turn one of session 1, above the 0.40 an unconsulted
    behavioural extraction produces (so it survives sessions 1-2), and below the
    0.65 a strong session-3 extraction earns (so real coaching supersedes it). The
    seed self-heals rather than freezing.
    """
    if len(collected) < MIN_OK_EXTRACTIONS_FOR_ANCHOR or not quotes:
        return None

    from services.onboarding.quiz_taste import ONBOARDING_SEED_CONFIDENCE, synthesize_onboarding_anchor
    from services.onboarding.voice.anchor import choose_anchor_quote

    spoken = await choose_anchor_quote(quotes, llm_client)
    if spoken:
        return {
            "synthesized_anchor": spoken,
            "confidence": ONBOARDING_SEED_CONFIDENCE,
            "set_at_session": 0,
            "user_phrasing": quotes[:6],
        }

    # `overall_style` leads the anchor sentence, so it has to read like a stylist
    # wrote it. Only SHORT descriptors qualify: the extractor is told to return
    # "tailored" / "low contrast", but speech is messy and a fragment sometimes
    # gets through ("everything sat right"), and one of those in the lead position
    # turns the anchor into nonsense — measured on the first real drive, which
    # produced "no tie, everything sat right — leans workwear-ish". Filtering here
    # as well as prompting for it: the prompt reduces the rate, this bounds the
    # damage when it still happens.
    best = collected.get("best_outfit", {})
    descriptors = [a for a in (best.get("liked_attributes") or []) if _is_anchor_descriptor(a)]
    overall = ", ".join(descriptors[:3])
    if not overall:
        # Who they'd steal from is the next-best lead — a name is at least concrete.
        overall = ", ".join(collected.get("aspiration", {}).get("references") or [])

    styles = list(collected.get("style_now", {}).get("aesthetic_references") or [])

    seed = synthesize_onboarding_anchor(overall_style=overall or None, preferred_styles=styles)
    if seed is None:
        return None

    # The verbatim fragments. Capped at 6 here; `upsert_taste_identity` dedupes and
    # keeps 10 FIFO across every writer, so leaving room matters.
    seed["user_phrasing"] = quotes[:6]
    return seed


def _write_known_facts(db, user_id: str, facts: dict[str, Any], transcript_blob: str) -> bool:
    """Merge identity facts into `users.known_facts`.

    Uses the distillation service's own merge so onboarding and coaching accumulate
    identically — and its name grounding, because a name that isn't literally in the
    transcript is a fabrication that Eura will say out loud (board #52).
    """
    if not facts:
        return False
    grounded = _ground_identity_name(facts, transcript_blob)
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT known_facts FROM users WHERE user_id = %s FOR UPDATE", (user_id,))
        row = cursor.fetchone()
        existing = row["known_facts"] if row and isinstance(row.get("known_facts"), dict) else {}
        merged = _merge_identity_facts(existing, grounded)
        if merged == existing:
            return False
        cursor.execute(
            "UPDATE users SET known_facts = %s::jsonb WHERE user_id = %s",
            (json.dumps(merged), user_id),
        )
    return True


def _write_raw_logs(db, user_id: str, run_id: str, turns: list[store.OnboardingTurn]) -> int:
    """One append-only row per answered turn.

    `raw_session_logs` is the never-queried-at-runtime training corpus, and the
    onboarding conversation belongs in it: the question is Eura's turn, the answer
    is the user's. Written under the run_id as the session id — a real UUID, which
    is all that column wants. NOT distilled afterwards; see the module docstring.
    """
    written = 0
    with db.get_connection() as conn:
        cursor = conn.cursor()
        for turn in turns:
            if not turn.transcript:
                continue
            prompt = get_prompt(turn.prompt_id)
            cursor.execute(
                """
                INSERT INTO raw_session_logs
                    (session_id, user_id, turn_number, user_turn, eura_response, fsm_state)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    user_id,
                    turn.sequence_num,
                    turn.transcript,
                    prompt.text if prompt else turn.prompt_id,
                    "onboarding_voice",
                ),
            )
            written += 1
    return written


async def _await_pending_extractions(run_id: str, timeout: float = PENDING_EXTRACTION_TIMEOUT_S):
    """Give the last turn's extractor a moment to land, then proceed regardless.

    Bounded on purpose: the user is on a "setting up" screen, and a hung extractor
    must cost one field rather than the whole finalize.
    """
    waited = 0.0
    turns = await asyncio.to_thread(store.list_turns, run_id)
    while waited < timeout:
        if not any(t.extraction_status == store.EXTRACTION_PENDING and t.transcript for t in turns):
            return turns
        await asyncio.sleep(_POLL_INTERVAL_S)
        waited += _POLL_INTERVAL_S
        turns = await asyncio.to_thread(store.list_turns, run_id)
    pending = [t.prompt_id for t in turns if t.extraction_status == store.EXTRACTION_PENDING]
    logger.warning(f"[ONB_FINALIZE] proceeding with {len(pending)} extraction(s) still pending: {pending}")
    return turns


async def finalize_run(run_id: str, user_id: str) -> dict[str, Any]:
    """Write the conversation into Eura's memory and close the run.

    Returns the summary stored on the run (also what the endpoint echoes). Safe to
    call twice: the second caller loses the CAS and returns the stored result.
    """
    from services.storage.closet_db import ClosetDatabase

    run = await asyncio.to_thread(store.get_run, run_id, user_id)
    if run.status == store.RUN_COMPLETE:
        return dict(run.finalize_result or {})

    turns = await _await_pending_extractions(run_id)

    # Answers from earlier runs this user abandoned (board #137 §5 Q4) — they
    # restarted the flow, but the answers were never lost. Current-run answers
    # come last so they win the last-wins fold.
    prior = await asyncio.to_thread(store.list_mergeable_turns, user_id, run_id)
    all_turns = prior + turns

    collected = _collect(all_turns)
    quotes = _all_quotes(all_turns)
    transcript_blob = "\n".join(t.transcript for t in all_turns if t.transcript)

    db = ClosetDatabase()
    # How the answers arrived. Recorded because a run that was mostly typed is a
    # different signal from one that was spoken, and a mix that isn't written down
    # is a mix nobody can account for later.
    modes: dict[str, int] = {}
    for turn in all_turns:
        if turn.input_mode:
            modes[turn.input_mode] = modes.get(turn.input_mode, 0) + 1

    summary: dict[str, Any] = {
        "prompts_extracted": sorted(collected),
        "quotes": len(quotes),
        "merged_prior_turns": len(prior),
        "input_modes": modes,
    }

    facts = build_identity_facts(collected)
    summary["known_facts_written"] = await asyncio.to_thread(_write_known_facts, db, user_id, facts, transcript_blob)

    extraction = build_taste_extraction(collected)
    if extraction:
        # `user_text` is the whole conversation: these terms ARE what the user said,
        # so they attest. `session` is the FIXED onboarding marker, so re-running
        # onboarding is the same act repeated rather than the user insisting twice.
        summary["taste_terms_written"] = await asyncio.to_thread(
            db.upsert_taste_extraction,
            user_id,
            extraction,
            SOURCE_ONBOARDING_VOICE,
            ONBOARDING_SESSION,
            transcript_blob,
        )
        summary["taste_lanes"] = sorted(extraction)
    else:
        summary["taste_terms_written"] = False

    anchor = await build_anchor(collected, quotes)
    if anchor:
        summary["taste_identity_written"] = await asyncio.to_thread(db.upsert_taste_identity, user_id, anchor)
        summary["anchor"] = anchor["synthesized_anchor"]
    else:
        # Not a failure. known_facts and the taste terms are independently gated and
        # already written; a thin run still beats today's cold start.
        summary["taste_identity_written"] = False
        summary["anchor_skipped_reason"] = "insufficient_extractions" if len(collected) < 2 else "no_quotes"

    summary["raw_logs_written"] = await asyncio.to_thread(_write_raw_logs, db, user_id, run_id, turns)

    won = await asyncio.to_thread(store.complete_run, run_id, user_id, summary)
    summary["completed"] = won
    logger.info(f"[ONB_FINALIZE:{user_id[:8]}] run {run_id[:8]} | {summary}")
    return summary
