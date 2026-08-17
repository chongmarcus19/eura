"""One narrow reader per prompt. Seven of them, and a runner they share.

WHY SEVEN AND NOT ONE. An omnibus extractor asked to pull everything out of every
answer has to be told about every field, which means every field is available to
be hallucinated into on every turn. Narrow beats broad here: the reader that
follows "what do you never wear?" only knows how to find dislikes, so the worst
it can do is find none.

WHAT EVERY EXTRACTOR OWES ITS CALLER:
  - `fields`  — typed, prompt-specific, the thing the writers consume
  - `quotes`  — the user's own words. `upsert_taste_identity` accumulates
                user_phrasing independent of the confidence branch, so these
                outlive the anchor sentence they were extracted alongside.
  - `chips`   — 1-4 short display labels. The app animates her learning as the
                user talks (board #138), and without a display-ready field the
                frontend would have to special-case seven JSON shapes and change
                every time we re-word a prompt.
  - `status`  — ok / empty / failed. `failed` is a value, never an exception:
                one dead extractor costs one field, never the turn.

TWO RULES COPIED INTO EVERY SYSTEM MESSAGE, both already paid for in this
codebase:
  1. "The values are FORMAT examples, NOT defaults." The distillation prompt's
     realistic example name got copied into `known_facts` at a measured 66% rate
     (board #52). Same model, same failure available here.
  2. Only what the transcript states. No inference, no filling in the obvious.
     This is someone's permanent profile written from four sentences of speech.

Confidence is computed STRUCTURALLY from how much actually landed, never asked of
the model — a model asked to rate its own certainty produces a number that tracks
its fluency, not its accuracy.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from services.llm.model_router import get_model_for_task
from services.onboarding.voice.store import (
    EXTRACTION_EMPTY,
    EXTRACTION_FAILED,
    EXTRACTION_OK,
)
from utils.prompt_guard import sanitize_for_prompt

logger = logging.getLogger(__name__)

# Same route the rest of the memory pipeline uses (gpt-4o-mini). These are small
# structured reads, not judgement calls — no reason to reach for anything heavier.
EXTRACTION_TASK = "memory_extraction"

EXTRACTOR_VERSION = 1

# Display labels are chips in a UI, not sentences. Anything longer is a paragraph
# in a pill, and more than four at once is a wall.
MAX_CHIPS = 4
MAX_CHIP_CHARS = 28

_SHARED_RULES = """
RULES — these matter more than completeness:
- The values in the shape above are FORMAT examples, NOT defaults. Never copy them.
  Emit only what THIS transcript states. If the user never said it, the field is
  null or an empty list — even though the example shows a value. A copied example
  becomes a permanent, confidently-wrong memory about a real person.
- Do NOT infer, complete, or tidy. "I work in tech" is not "software engineer".
- Quote the user's own words in `quotes` — their phrasing, not a paraphrase.
  Short fragments are better than whole sentences. Empty list if nothing is vivid.
- The speaker is the USER. There is no second speaker in this transcript.
- Return JSON only.
""".strip()


@dataclass(frozen=True)
class TurnInput:
    user_id: str
    prompt_id: str
    transcript: str
    # Earlier turns' extractions, read-only. Present so a later extractor can see
    # context without re-reading the database; unused by the V1 extractors, which
    # are deliberately independent of each other.
    prior: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractionResult:
    fields: dict[str, Any] = field(default_factory=dict)
    quotes: list[str] = field(default_factory=list)
    chips: list[str] = field(default_factory=list)
    confidence: float = 0.0
    status: str = EXTRACTION_EMPTY

    def to_json(self) -> dict[str, Any]:
        """The shape stored in `onboarding_accumulator.extracted`."""
        return {"fields": self.fields, "quotes": self.quotes, "chips": self.chips}


# (turn, llm_client=None) -> ExtractionResult. The client is a parameter rather
# than a module global purely so tests can drive every reader without a network.
Extractor = Callable[..., Awaitable[ExtractionResult]]


# --------------------------------------------------------------------------- #
# Shared plumbing
# --------------------------------------------------------------------------- #


def _clean_terms(value: Any, limit: int = 8) -> list[str]:
    """Coerce a model's list field into clean strings, deduped case-insensitively.

    Mirrors `quiz_taste._clean_terms` so both onboarding producers clean
    identically — a term arriving by voice and the same term arriving by quiz must
    not end up as two rows differing by whitespace.
    """
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        cleaned = item.strip().strip(".,;")
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
        if len(out) >= limit:
            break
    return out


# A style lane holds TERMS ("workwear", "quiet luxury"), not clauses. Measured on
# the first real Qwen run: "I try to keep it simple, but I do like a little
# structure" arrived as two entries in `aesthetic_references`, one of them opening
# with "but". That lane is read by the mart feed and rendered into the coaching
# prompt, so a clause there is wrong data in front of a user, not just untidy.
_MAX_LANE_TERM_WORDS = 3
_NON_TERM_LEADS = frozenset(
    {"i", "but", "and", "so", "it", "that", "they", "we", "you", "my", "the", "a", "an", "not", "no"}
)


def _lane_terms(value: Any, limit: int = 8) -> list[str]:
    """Clean a list down to things that can actually be a style lane.

    Filtered here rather than only asked for in the prompt: the prompt reduces the
    rate, and speech will always produce some clauses no instruction prevents.
    Dropping a real term costs one lane entry; keeping a clause pollutes a store
    two live readers consume.
    """
    out = []
    for term in _clean_terms(value, limit * 2):
        words = term.split()
        if not words or len(words) > _MAX_LANE_TERM_WORDS:
            continue
        if words[0].lower().strip(",.") in _NON_TERM_LEADS:
            continue
        out.append(term)
        if len(out) >= limit:
            break
    return out


def _clean_text(value: Any, max_len: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned[:max_len] if cleaned else None


def _unwrap(result: Any) -> dict[str, Any]:
    """Both LLM clients fall back to `{"response": <raw string>, ...}` when JSON
    parsing fails. Try the inner string before treating the extraction as dead —
    same defensive unwrap `taste_context` does on the identity path."""
    import json

    if not isinstance(result, dict):
        return {}
    if "response" in result and isinstance(result["response"], str):
        try:
            inner = json.loads(result["response"])
            if isinstance(inner, dict):
                return inner
        except (ValueError, TypeError):
            return {}
    return result


def _build_chips(*groups: list[str]) -> list[str]:
    """Flatten extracted terms into short display labels, in priority order."""
    chips: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for term in group:
            label = term.strip()
            if not label or len(label) > MAX_CHIP_CHARS:
                continue
            key = label.lower()
            if key in seen:
                continue
            seen.add(key)
            chips.append(label)
            if len(chips) >= MAX_CHIPS:
                return chips
    return chips


def _confidence_for(fields: dict[str, Any], quotes: list[str]) -> float:
    """How much of what we asked for actually landed.

    Structural on purpose. A model asked to score its own certainty returns a
    number that tracks how fluent the answer sounded, which is exactly the signal
    we don't want when the output becomes a permanent profile. Deliberately
    capped below the coaching thresholds — a single spoken answer is evidence,
    not conviction.
    """
    populated = sum(1 for v in fields.values() if v)
    if not populated:
        return 0.0
    base = 0.55 + 0.1 * min(populated, 3)
    if quotes:
        base += 0.05
    return round(min(base, 0.9), 3)


async def _run(
    turn: TurnInput,
    system_message: str,
    llm_client=None,
    max_tokens: int = 300,
) -> dict[str, Any]:
    """One extractor call. Returns {} on any failure — the caller decides what
    that means for its own fields."""
    if llm_client is None:
        from services.llm import OpenAIClient

        llm_client = OpenAIClient()

    transcript = sanitize_for_prompt(turn.transcript or "", max_len=2000)
    if not transcript:
        return {}

    raw = await llm_client.analyze_with_text_async(
        prompt=f'The user was asked a question and answered:\n\n"{transcript}"',
        system_message=system_message,
        model=get_model_for_task(EXTRACTION_TASK),
        max_tokens=max_tokens,
        temperature=0.1,
        response_format={"type": "json_object"},
    )
    return _unwrap(raw)


def _result(fields: dict[str, Any], quotes: list[str], chips: list[str]) -> ExtractionResult:
    """Assemble, and decide `ok` vs `empty` on whether anything survived."""
    populated = {k: v for k, v in fields.items() if v}
    if not populated and not quotes:
        return ExtractionResult(status=EXTRACTION_EMPTY)
    return ExtractionResult(
        fields=populated,
        quotes=quotes,
        chips=chips,
        confidence=_confidence_for(populated, quotes),
        status=EXTRACTION_OK,
    )


# --------------------------------------------------------------------------- #
# The seven
# --------------------------------------------------------------------------- #

_INTRO_WHO_SYSTEM = f"""You are reading one spoken answer to: "Tell me about you — what do you
do, where are you, and what does a normal week look like?"

Return JSON with EXACTLY this shape:
{{
  "name": null,            // e.g. "Marcus" — ONLY if they gave their name
  "occupation": null,      // e.g. "software engineer" — ONLY if they said what they do
  "location": null,        // e.g. "Brooklyn" — ONLY if they said where they are
  "life_context": [],      // e.g. ["works from home three days a week"] — routine, life stage
  "quotes": []
}}

{_SHARED_RULES}
"""


async def extract_intro_who(turn: TurnInput, llm_client=None) -> ExtractionResult:
    data = await _run(turn, _INTRO_WHO_SYSTEM, llm_client)
    fields = {
        "name": _clean_text(data.get("name"), 60),
        "occupation": _clean_text(data.get("occupation"), 80),
        "location": _clean_text(data.get("location"), 80),
        "life_context": _clean_terms(data.get("life_context"), 4),
    }
    quotes = _clean_terms(data.get("quotes"), 3)
    chips = _build_chips(
        [f for f in (fields["occupation"], fields["location"]) if f],
        fields["life_context"],
    )
    return _result(fields, quotes, chips)


_STYLE_NOW_SYSTEM = f"""You are reading one spoken answer to: "How would you describe what you
actually wear right now?"

Return JSON with EXACTLY this shape:
{{
  "aesthetic_references": [],  // e.g. ["workwear", "minimal"] — the style lanes they named
  "garments": [],              // e.g. ["chore jackets", "straight jeans"] — what they said they wear
  "colors": [],                // e.g. ["navy", "olive"] — colours they said they WEAR or reach for
  "quotes": []
}}

`aesthetic_references` are SHORT TERMS — one to three words, the kind of label a
stylist would use: "workwear", "quiet luxury", "minimal", "preppy". They are NOT
clauses lifted from the sentence. "I try to keep it simple" and "but I do like a
little structure" are NOT aesthetic references — they are quotes, and belong in
`quotes`. If the user described their style without naming a lane, return an empty
list and put their sentence in `quotes` instead. An empty list is the correct
answer far more often than a paraphrase is.

`colors` are colours they gravitate TOWARD, not ones they avoid — "mostly navy and
grey" is two entries here. A colour they mention disliking belongs to a different
question and must not appear in this list.

Use THEIR words for aesthetic_references where possible. Do not translate "I dress
pretty boring" into a fashion label they didn't use — put it in quotes instead.

{_SHARED_RULES}
"""


async def extract_style_now(turn: TurnInput, llm_client=None) -> ExtractionResult:
    data = await _run(turn, _STYLE_NOW_SYSTEM, llm_client)
    fields = {
        "aesthetic_references": _lane_terms(data.get("aesthetic_references"), 6),
        "garments": _clean_terms(data.get("garments"), 6),
        # Colours the user says they WEAR. Measured gap: a persona who said "navy,
        # black, olive mostly" had all three dropped, because this extractor had no
        # colour field and finalize wrote no positive colour lane — which made voice
        # onboarding WORSE than the quiz, where favouriteColors has always landed in
        # `color_preferences.gravitates_toward`.
        "colors": _clean_terms(data.get("colors"), 6),
    }
    quotes = _clean_terms(data.get("quotes"), 3)
    return _result(fields, quotes, _build_chips(fields["aesthetic_references"], fields["colors"], fields["garments"]))


_BEST_OUTFIT_SYSTEM = f"""You are reading one spoken answer to: "Tell me about something you
wore that you felt genuinely good in — what was it, and what made it work?"

Return JSON with EXACTLY this shape:
{{
  "garments": [],           // the actual pieces named
  "liked_attributes": [],   // e.g. ["tailored", "high contrast"] — WHY it worked
  "occasion": null,         // e.g. "my brother's wedding" — only if stated
  "quotes": []              // THE MOST IMPORTANT FIELD IN THIS EXTRACTION
}}

`liked_attributes` are SHORT DESCRIPTORS OF THE CLOTHES — one to three words each,
the kind of word a stylist would use: "tailored", "low contrast", "unfussy",
"sharp". Not sentence fragments. "everything sat right" and "no tie" are NOT
attributes; the first is a quote and the second is a garment choice. Return an
empty list rather than padding it with fragments — these words get composed into a
one-line summary of the user's taste, and a fragment there reads as nonsense.

`quotes` matters more here than anywhere else: this is the answer where people say
how clothes make them FEEL, in language nobody else would use. Capture those
fragments verbatim — "I felt like the sharpest guy in the room" — not a summary of
them. Prefer 2-3 short vivid fragments over one long sentence.

{_SHARED_RULES}
"""


async def extract_best_outfit(turn: TurnInput, llm_client=None) -> ExtractionResult:
    data = await _run(turn, _BEST_OUTFIT_SYSTEM, llm_client, max_tokens=400)
    fields = {
        "garments": _clean_terms(data.get("garments"), 6),
        "liked_attributes": _clean_terms(data.get("liked_attributes"), 6),
        "occasion": _clean_text(data.get("occasion"), 80),
    }
    quotes = _clean_terms(data.get("quotes"), 4)
    return _result(fields, quotes, _build_chips(fields["liked_attributes"], fields["garments"]))


_NEVER_WEAR_SYSTEM = f"""You are reading one spoken answer to: "What do you never wear? The
stuff that just feels wrong on you."

Return JSON with EXACTLY this shape:
{{
  "avoids": [],   // e.g. ["skinny jeans", "yellow", "anything shiny"] — one term each
  "reasons": [],  // e.g. ["makes me feel like I'm trying too hard"] — only if given
  "quotes": []
}}

Put colours and non-colours together in `avoids`; they are separated downstream.
A hesitation is not an avoid — "I guess I don't wear much pink" is weaker than "I
never wear pink", but both belong here. A stated LIKE never belongs here.

{_SHARED_RULES}
"""


async def extract_never_wear(turn: TurnInput, llm_client=None) -> ExtractionResult:
    data = await _run(turn, _NEVER_WEAR_SYSTEM, llm_client)
    fields = {
        # NOT split into colours vs attributes here. That routing is the writer's
        # job (`finalize`), using `services.fashion.color_vocab.is_color_term` —
        # a deterministic vocabulary beats asking a model to classify, and the two
        # destination stores have to agree on the rule.
        "avoids": _clean_terms(data.get("avoids"), 8),
        "reasons": _clean_terms(data.get("reasons"), 3),
    }
    quotes = _clean_terms(data.get("quotes"), 3)
    return _result(fields, quotes, _build_chips(fields["avoids"]))


_FIT_BODY_SYSTEM = f"""You are reading one spoken answer to: "How do clothes usually fit you?
Anything you're always adjusting, tugging at, or getting tailored?"

Return JSON with EXACTLY this shape:
{{
  "fit_preferences": [],  // e.g. ["relaxed through the chest", "hems always too long"]
  "alterations": [],      // e.g. ["gets sleeves shortened"] — only if stated
  "quotes": []
}}

WRITE ABOUT GARMENTS, NOT ABOUT THE BODY. "Shirts are tight across the chest" is
correct. "Broad chest", "big build", any description of their body, is not — even
if they said it themselves. This text is read back into a stylist's context, and
she comments on the clothes, never on the person.

{_SHARED_RULES}
"""


async def extract_fit_body(turn: TurnInput, llm_client=None) -> ExtractionResult:
    data = await _run(turn, _FIT_BODY_SYSTEM, llm_client)
    fields = {
        "fit_preferences": _clean_terms(data.get("fit_preferences"), 5),
        "alterations": _clean_terms(data.get("alterations"), 3),
    }
    quotes = _clean_terms(data.get("quotes"), 3)
    return _result(fields, quotes, _build_chips(fields["fit_preferences"]))


_OCCASIONS_SYSTEM = f"""You are reading one spoken answer to: "Where do you actually need to
look good? Work, dates, going out?"

Return JSON with EXACTLY this shape:
{{
  "occasions": [],      // e.g. ["client meetings", "dinners out"]
  "dress_codes": [],    // e.g. ["business casual"] — only if named
  "life_context": [],   // e.g. ["new job starting next month"]
  "quotes": []
}}

{_SHARED_RULES}
"""


async def extract_occasions(turn: TurnInput, llm_client=None) -> ExtractionResult:
    data = await _run(turn, _OCCASIONS_SYSTEM, llm_client)
    fields = {
        "occasions": _clean_terms(data.get("occasions"), 5),
        "dress_codes": _clean_terms(data.get("dress_codes"), 3),
        "life_context": _clean_terms(data.get("life_context"), 3),
    }
    quotes = _clean_terms(data.get("quotes"), 3)
    return _result(fields, quotes, _build_chips(fields["occasions"], fields["dress_codes"]))


_ASPIRATION_SYSTEM = f"""You are reading one spoken answer to: "Anyone whose style you'd steal
outright? A person, a brand, a whole era."

Return JSON with EXACTLY this shape:
{{
  "references": [],        // e.g. ["Paul Newman", "70s Italian tailoring"] — people, eras, films
  "brands": [],            // e.g. ["Aime Leon Dore"] — ONLY brands they actually named
  "admired_qualities": [], // e.g. ["clean lines", "unfussy layering"] — SHORT terms, 1-3 words
  "quotes": []
}}

MOST PEOPLE DO NOT NAME A CELEBRITY. They describe someone: "this guy I know who
wears a navy blazer with really clean lines, not flashy but intentional". That is
a complete answer, and the taste is in the DESCRIPTION — put it in
`admired_qualities` as short terms ("clean lines", "not flashy", "intentional").
Returning empty lists because nobody was NAMED throws away the entire answer, and
this is the common case, not the exception.

If they named nobody AND described nothing ("not really", "I don't follow
anyone"), then return empty lists. That is also a real answer, and inventing a
reference to fill the gap is the worst possible outcome here.

{_SHARED_RULES}
"""


async def extract_aspiration(turn: TurnInput, llm_client=None) -> ExtractionResult:
    data = await _run(turn, _ASPIRATION_SYSTEM, llm_client)
    fields = {
        "references": _clean_terms(data.get("references"), 5),
        "brands": _clean_terms(data.get("brands"), 5),
        # What they admire when they can't name who they admire — the common case.
        "admired_qualities": _lane_terms(data.get("admired_qualities"), 5),
    }
    quotes = _clean_terms(data.get("quotes"), 3)
    return _result(fields, quotes, _build_chips(fields["brands"], fields["references"], fields["admired_qualities"]))


# Keyed by (prompt_id, prompt_version) so a re-worded prompt is never parsed by an
# extractor written for the old wording — bump the prompt's `version` in
# `prompts.py` and register the new reader here.
EXTRACTORS: dict[tuple[str, int], Extractor] = {
    ("intro_who", 1): extract_intro_who,
    ("style_now", 1): extract_style_now,
    ("best_outfit", 1): extract_best_outfit,
    ("never_wear", 1): extract_never_wear,
    ("fit_body", 1): extract_fit_body,
    ("occasions", 1): extract_occasions,
    ("aspiration", 1): extract_aspiration,
}


async def extract_for_turn(
    prompt_id: str,
    prompt_version: int,
    user_id: str,
    transcript: str | None,
    prior: dict[str, dict[str, Any]] | None = None,
    llm_client=None,
) -> ExtractionResult:
    """Run the reader registered for this prompt. NEVER raises.

    A dead extractor is a missing field, not a failed turn — this runs off the hot
    path (board #138: extraction is backgrounded, the response carries what has
    landed so far), and there is nothing for an exception to usefully reach.
    """
    if not transcript:
        return ExtractionResult(status=EXTRACTION_EMPTY)

    extractor = EXTRACTORS.get((prompt_id, prompt_version))
    if extractor is None:
        logger.warning(f"[ONB_EXTRACT] no extractor for {prompt_id} v{prompt_version} — skipping")
        return ExtractionResult(status=EXTRACTION_FAILED)

    try:
        result = await extractor(TurnInput(user_id, prompt_id, transcript, prior or {}), llm_client)
        logger.info(
            f"[ONB_EXTRACT] {prompt_id} v{prompt_version} | status={result.status} "
            f"| fields={list(result.fields)} | quotes={len(result.quotes)} | conf={result.confidence}"
        )
        return result
    except Exception as e:
        logger.warning(f"[ONB_EXTRACT] {prompt_id} failed (non-fatal): {type(e).__name__}: {e}")
        return ExtractionResult(status=EXTRACTION_FAILED)
