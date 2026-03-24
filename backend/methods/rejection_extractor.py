"""Rejection reason extraction for the Taste Ledger feedback loop.

Extracts structured rejection signals from user feedback when they reject
an outfit. Uses GPT-4o-mini for cost-efficient classification.

Key safety invariants:
- Only writes to negative/dislike taste fields (enforced by allowlist)
- Never infers positive preferences from negative statements
- Confidence threshold gates taste ledger writes (0.6 default)
"""

import json
import logging
from typing import Optional, Union

logger = logging.getLogger(__name__)

REJECTION_CATEGORIES = [
    "formality",    # "too formal", "too casual"
    "color",        # "colors don't work", "not my colors"
    "silhouette",   # "too baggy", "too tight", "wrong proportions"
    "fit",          # "wouldn't fit right", "too short/long"
    "pattern",      # "too busy", "don't like stripes"
    "material",     # "looks cheap", "too heavy for summer"
    "style",        # "not my vibe", "too trendy", "too basic"
    "occasion",     # "wouldn't work for X"
    "other",        # catch-all
]

# Structural enforcement: only these dot-paths may appear in taste_signals.
# Prevents the LLM from inferring positive preferences from negative statements.
_ALLOWED_TASTE_SIGNAL_KEYS = {
    "dislikes_constraints.items",
    "dislikes_constraints.attributes",
    "dislikes_constraints.stated_reasons",
    "color_preferences.avoids",
}

# Confidence tiers:
#   < AUDIT_ONLY_FLOOR (0.5) -> skip DB storage entirely (too noisy)
#   0.5 – 0.6               -> store on outcome row for audit, no taste write
#   >= TASTE_WRITE_THRESHOLD -> store + write to taste ledger
CONFIDENCE_TASTE_WRITE_THRESHOLD = 0.6
CONFIDENCE_AUDIT_ONLY_FLOOR = 0.5

# Bare rejection phrases that carry no extractable signal.
# Shared between voice (mira_controller.py) and REST (outfits.py) paths.
BARE_REJECTIONS = frozenset({'pass', 'no', 'nah', 'nope', 'skip', 'next', 'meh'})

# Singleton LLM client for extraction — avoids per-call connection pool churn.
_extraction_client = None

def get_extraction_client():
    """Lazy singleton OpenAIClient for rejection extraction."""
    global _extraction_client
    if _extraction_client is None:
        from services.llm import OpenAIClient
        _extraction_client = OpenAIClient()
    return _extraction_client

_EXTRACTION_SYSTEM_MESSAGE = "You are a fashion preference analyst. Extract structured rejection reasons from user feedback. Return valid JSON only."

_EXTRACTION_PROMPT_TEMPLATE = """You are analyzing why a user rejected an outfit suggestion.

User said: "{user_input}"
Outfit contained: {outfit_items_summary}
Occasion: {occasion}
User's known preferences: {taste_summary}

Extract:
1. categories: Which dimensions triggered rejection? Pick from: [formality, color, silhouette, fit, pattern, material, style, occasion, other]
2. reasoning: One sentence — why was it rejected?
3. taste_signals: What should we remember to AVOID? Structure as:
   - dislikes_constraints.items: specific items to avoid (list of strings)
   - dislikes_constraints.attributes: general attributes to avoid (list of strings)
   - dislikes_constraints.stated_reasons: {{item/attribute: reason}} (dict)
   - color_preferences.avoids: colors to avoid (list of strings)
   IMPORTANT: Only output fields from the list above. Do NOT output style_preferences, formality_range, or any positive preference fields. We only extract what the user wants to AVOID.
4. confidence: 0.0-1.0 (0.0 if user gave no reason, 1.0 if explicit and clear)

Rules:
- Only extract what the user EXPLICITLY stated or clearly implied
- "pass" alone = confidence 0.0, no signals
- Never infer the opposite preference (rejecting formal ≠ preferring casual)
- If the rejection contradicts known preferences, still extract it (preferences evolve)

Return JSON only, with keys: categories, reasoning, taste_signals, confidence"""


def _build_outfit_summary(outfit_context: dict) -> tuple[str, str]:
    """Extract outfit items summary and occasion from context."""
    items = outfit_context.get("outfit_items", [])
    if items:
        if isinstance(items[0], dict):
            summary = ", ".join(
                i.get("name", i.get("category", "unknown item")) for i in items
            )
        else:
            summary = ", ".join(str(i) for i in items)
    else:
        summary = "(outfit details not available)"

    occasion = outfit_context.get("occasion", "") or "(not specified)"
    return summary, occasion


def _enforce_allowlist(taste_signals: dict) -> dict:
    """Strip any taste_signals keys not in _ALLOWED_TASTE_SIGNAL_KEYS.

    Converts the flat dot-path LLM output into nested dict structure
    expected by upsert_taste_extraction, while enforcing the allowlist.
    """
    if not taste_signals:
        return {}

    allowed = {}
    for dot_key in _ALLOWED_TASTE_SIGNAL_KEYS:
        parts = dot_key.split(".")
        # Check both dot-path format ("dislikes_constraints.items")
        # and nested dict format ({"dislikes_constraints": {"items": [...]}})
        value = taste_signals.get(dot_key)
        if value is None and len(parts) == 2:
            nested = taste_signals.get(parts[0])
            if isinstance(nested, dict):
                value = nested.get(parts[1])

        if value is not None:
            # Build nested structure
            if parts[0] not in allowed:
                allowed[parts[0]] = {}
            allowed[parts[0]][parts[1]] = value

    return allowed


def _validate_extraction(raw: dict) -> dict:
    """Validate and normalize extraction output."""
    result = {
        "categories": [],
        "reasoning": "",
        "taste_signals": {},
        "confidence": 0.0,
    }

    # Categories: filter to known values
    cats = raw.get("categories", [])
    if isinstance(cats, list):
        result["categories"] = [c for c in cats if c in REJECTION_CATEGORIES]

    # Reasoning: string only
    reasoning = raw.get("reasoning", "")
    if isinstance(reasoning, str):
        result["reasoning"] = reasoning[:500]  # cap length

    # Confidence: clamp to [0.0, 1.0]
    conf = raw.get("confidence", 0.0)
    try:
        result["confidence"] = max(0.0, min(1.0, float(conf)))
    except (TypeError, ValueError):
        result["confidence"] = 0.0

    # Taste signals: enforce allowlist
    result["taste_signals"] = _enforce_allowlist(raw.get("taste_signals", {}))

    return result


async def extract_rejection_reason(
    llm_client,
    user_input: str,
    outfit_context: dict,
    existing_taste: Optional[Union[str, dict]] = None,
) -> dict:
    """Extract structured rejection reason from user feedback.

    Args:
        llm_client: OpenAIClient instance (must have async_client initialized)
        user_input: The user's rejection text
        outfit_context: {outfit_items, occasion} for the rejected outfit
        existing_taste: Current taste ledger for context (optional)

    Returns:
        {categories, reasoning, taste_signals, confidence}
        taste_signals is allowlist-enforced (only negative/dislike fields).
    """
    outfit_summary, occasion = _build_outfit_summary(outfit_context or {})
    if not existing_taste:
        taste_summary = "(no prior preferences)"
    elif isinstance(existing_taste, str):
        taste_summary = existing_taste[:1000]
    else:
        taste_summary = json.dumps(existing_taste, default=str)[:1000]

    prompt = _EXTRACTION_PROMPT_TEMPLATE.format(
        user_input=user_input,
        outfit_items_summary=outfit_summary,
        occasion=occasion,
        taste_summary=taste_summary,
    )

    try:
        raw = await llm_client.analyze_with_text_async(
            prompt=prompt,
            system_message=_EXTRACTION_SYSTEM_MESSAGE,
            max_tokens=400,
            temperature=0.3,
            model="gpt-4o-mini",
        )

        # Strip internal metadata
        raw.pop("_finish_reason", None)

        return _validate_extraction(raw)

    except Exception as e:
        logger.warning(f"Rejection extraction LLM call failed: {e}")
        return {
            "categories": [],
            "reasoning": "",
            "taste_signals": {},
            "confidence": 0.0,
        }
