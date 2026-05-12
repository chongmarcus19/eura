"""
Knowledge selector — pick relevant entries for a coaching turn.

Pure functions, no I/O, no async, no side effects. The hot path on every
coaching turn. Must complete in <10ms on the ~220-entry corpus.

Per Phase 2 plan §3.4. Reads `entry["_precomputed_keywords"]` populated at
load time by `knowledge_store._precompute_keywords` — never tokenizes per
call.
"""

from __future__ import annotations

from typing import Any

from prompts.fashion_reasoning import estimate_rendered_tokens
from services.fashion.knowledge_store import (
    _STOPWORDS,
    _tokenize,
    get_entries,
)


def select_knowledge(
    context: dict[str, Any],
    entries: list[dict[str, Any]] | None = None,
    max_entries: int = 5,
    max_tokens: int = 800,
) -> list[dict[str, Any]]:
    """Select coaching-relevant entries from the knowledge corpus.

    Reads from `context`:
      transcript, current_state, taste_identity, occasion, intent,
      modality, coaching_moment (optional; derived from the others if absent),
      camera_active (optional; defaults False).

    Returns entries sorted by descending relevance, capped at max_entries
    and approximate max_tokens. Empty list when no entries match — caller
    drops the section and Eura falls back to her general fashion knowledge.

    Never raises. The caller (`build_coaching_prompt`) wraps this in try/except
    anyway, but the function itself is defensive.
    """
    if entries is None:
        entries = get_entries()
    if not entries:
        return []

    coaching_moment = context.get("coaching_moment") or _derive_coaching_moment(context)
    allowed_act = _allowed_actionability_levels(coaching_moment)
    allowed_surfaces = _allowed_coaching_surfaces(context.get("current_state"))
    transcript_keywords = _extract_keywords(context.get("transcript", ""))

    occasion = _normalize(context.get("occasion"))
    taste_directions = _user_taste_directions(context.get("taste_identity"))

    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in entries:
        score = _score_entry(
            entry=entry,
            transcript_keywords=transcript_keywords,
            allowed_act=allowed_act,
            allowed_surfaces=allowed_surfaces,
            coaching_moment=coaching_moment,
            occasion=occasion,
            user_taste_directions=taste_directions,
        )
        if score > 0:
            scored.append((score, entry))

    scored.sort(key=lambda pair: pair[0], reverse=True)

    selected: list[dict[str, Any]] = []
    modality = context.get("modality", "voice")
    cumulative_tokens = 0
    for _score, entry in scored:
        if len(selected) >= max_entries:
            break
        cost = _estimate_tokens(entry, modality)
        if cumulative_tokens + cost > max_tokens and selected:
            break  # always include at least the top entry
        selected.append(entry)
        cumulative_tokens += cost

    return selected


# ---------------------------------------------------------------------------
# coaching_moment derivation
# ---------------------------------------------------------------------------

# Shopping-keyword indicators on the transcript itself.
_SHOPPING_KEYWORDS: frozenset[str] = frozenset(
    {
        "buy",
        "worth",
        "price",
        "brand",
        "dollar",
        "dollars",
        "afford",
        "purchase",
        "ordering",
        "ordered",
        "cost",
        "expensive",
    }
)

# Intent name string constants (mirror controller/intent_classifier.py taxonomy).
_OUTFIT_CHECK_INTENTS: frozenset[str] = frozenset({"analyze_outfit", "rate_outfit"})
_SHOPPING_INTENTS: frozenset[str] = frozenset({"find_complementary", "check_compatibility"})
_STYLE_EXPLORATION_INTENTS: frozenset[str] = frozenset(
    {
        "fashion_question",
        "celebrity_style",
        "accessory_question",
        "scent_question",
        "grooming_question",
        "venue_dress_code",
    }
)


def _derive_coaching_moment(context: dict[str, Any]) -> str:
    """Map (fsm_state, intent, camera_active, transcript) -> coaching_moment.

    Rule order matters; first match wins. Per Phase 2 plan §3.4 step 1, the
    intent-first rule for outfit_check fires regardless of camera_active —
    camera state is set via the WebSocket sidecar AFTER intent classification
    on the first vision turn, so gating on camera_active would mis-classify
    turn 1.
    """
    intent = context.get("intent")
    fsm_state = context.get("current_state")
    camera_active = bool(context.get("camera_active", False))

    if intent in _OUTFIT_CHECK_INTENTS:
        return "outfit_check"
    if fsm_state == "COACHING_CLOTHING" and camera_active:
        return "outfit_check"

    transcript = (context.get("transcript") or "").lower()
    has_shopping_kw = any(kw in transcript for kw in _SHOPPING_KEYWORDS) or "$" in transcript

    if intent in _SHOPPING_INTENTS or has_shopping_kw:
        return "shopping"
    if intent in _STYLE_EXPLORATION_INTENTS and not has_shopping_kw:
        return "style_exploration"
    return "general"


def _allowed_actionability_levels(coaching_moment: str) -> set[str]:
    """Per spec §2.6 step 1.

    Returns the set of allowed actionability_level values for the given
    coaching_moment. Entries with no actionability_level skip this filter.
    """
    if coaching_moment == "outfit_check":
        return {"mirror_fix", "planning"}
    if coaching_moment == "style_exploration":
        return {"education", "cultural_context", "planning"}
    if coaching_moment == "shopping":
        return {"shopping", "mirror_fix"}
    # general
    return {"mirror_fix", "planning", "education", "shopping", "cultural_context"}


def _allowed_coaching_surfaces(fsm_state: str | None) -> set[str] | None:
    """Per spec §2.6 step 2.

    None = no surface filter (every entry passes). Entries with no
    coaching_surface always pass the filter.
    """
    if fsm_state == "COACHING_CLOTHING":
        return {"clothing", "footwear"}
    if fsm_state == "COACHING_ACCESSORIES":
        return {"accessories"}
    if fsm_state == "COACHING_GROOMING":
        return {"grooming"}
    if fsm_state == "BUILDING_OUTFIT":
        return {"clothing", "footwear", "occasion", "accessories"}
    return None


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _score_entry(
    *,
    entry: dict[str, Any],
    transcript_keywords: set[str],
    allowed_act: set[str],
    allowed_surfaces: set[str] | None,
    coaching_moment: str,
    occasion: str | None,
    user_taste_directions: set[str],
) -> float:
    """Compute a relevance score. 0.0 means the entry was filtered out."""

    # Hard filter — actionability
    entry_act = entry.get("actionability_level")
    if entry_act is not None and entry_act not in allowed_act:
        return 0.0

    # Hard filter — surface
    entry_surfaces = entry.get("coaching_surface")
    if allowed_surfaces is not None and entry_surfaces and not (set(entry_surfaces) & allowed_surfaces):
        return 0.0

    # Hard filter — conditions (directive entries only)
    if entry.get("type") == "directive":
        # Type-guard: malformed entries with non-dict conditions (list, string)
        # must not raise AttributeError on .get() below. Per the selector's
        # "Never raises" contract, treat malformed conditions as absent.
        raw_conditions = entry.get("conditions")
        conditions = raw_conditions if isinstance(raw_conditions, dict) else {}
        # occasion: must overlap if entry constrains it and context provides it
        cond_occasions = conditions.get("occasion") or []
        if (
            isinstance(cond_occasions, list)
            and cond_occasions
            and "any" not in cond_occasions
            and occasion is not None
            and occasion not in cond_occasions
        ):
            return 0.0
        # taste_direction: case-insensitive substring match against any
        cond_taste = conditions.get("taste_direction") or []
        if (
            isinstance(cond_taste, list)
            and cond_taste
            and "any" not in cond_taste
            and user_taste_directions
            and not _taste_overlaps(cond_taste, user_taste_directions)
        ):
            return 0.0

    # Keyword match score — count overlap with pre-computed keyword set
    entry_keywords: set[str] = entry.get("_precomputed_keywords") or set()
    if entry_keywords and transcript_keywords:
        overlap = transcript_keywords & entry_keywords
        keyword_score = len(overlap) / len(entry_keywords) if entry_keywords else 0.0
    elif not transcript_keywords:
        # No transcript signal — score by domain + confidence only
        keyword_score = 0.1
    else:
        keyword_score = 0.0

    # If transcript has keywords but none overlap and we're not in the fallback
    # branch, this entry is irrelevant.
    if transcript_keywords and entry_keywords and not (transcript_keywords & entry_keywords):
        return 0.0

    # Domain boost — align coaching moment with entry domain
    domain = entry.get("domain")
    domain_boost = 1.0
    if domain in _DOMAIN_BOOSTS.get(coaching_moment, frozenset()):
        domain_boost = 1.5

    # Confidence weight — per plan §3.4 widened range (3x spread)
    confidence = entry.get("confidence", "medium")
    confidence_weight = _CONFIDENCE_WEIGHTS.get(confidence, 1.0)

    return keyword_score * domain_boost * confidence_weight


_DOMAIN_BOOSTS: dict[str, frozenset[str]] = {
    "outfit_check": frozenset({"proportion", "fit", "color_application", "footwear", "fabric"}),
    "style_exploration": frozenset(
        {
            "aesthetic_framework",
            "cultural_pattern",
            "cultural_reference",
            "trend_lifecycle",
            "brand_positioning",
        }
    ),
    "shopping": frozenset({"brand_positioning", "fabric", "trend_lifecycle"}),
    "general": frozenset(),
}

_CONFIDENCE_WEIGHTS: dict[str, float] = {
    "high": 1.5,
    "medium": 1.0,
    "low": 0.5,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_keywords(transcript: str) -> set[str]:
    """Tokenize the user's transcript using the same rules the store applied
    to entries — guarantees identical token shape for set intersection."""
    return _tokenize(transcript)


def _normalize(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    return s or None


def _user_taste_directions(taste_identity: Any) -> set[str]:
    """Extract user taste direction tokens from the taste_identity context.
    Returns an empty set when missing or malformed."""
    if not isinstance(taste_identity, dict):
        return set()
    anchor = taste_identity.get("synthesized_anchor")
    out: set[str] = set()
    if isinstance(anchor, str) and anchor.strip():
        # Cheap: keep stopwords out so substring matching against
        # cond.taste_direction is meaningful.
        out |= {tok for tok in _tokenize(anchor)}
    user_phrasing = taste_identity.get("user_phrasing")
    if isinstance(user_phrasing, list):
        for phrase in user_phrasing:
            if isinstance(phrase, str):
                out |= _tokenize(phrase)
    return out


def _taste_overlaps(cond_taste: list[str], user_directions: set[str]) -> bool:
    """True if any direction in cond_taste has a substring/token match against
    any user direction token."""
    for direction in cond_taste:
        if not isinstance(direction, str):
            continue
        dir_tokens = {tok for tok in _tokenize(direction) if tok not in _STOPWORDS}
        if dir_tokens & user_directions:
            return True
        # also try a substring match on the joined direction phrase
        joined = " ".join(user_directions)
        if direction.lower() in joined:
            return True
    return False


def _estimate_tokens(entry: dict[str, Any], modality: str) -> int:
    """Token estimate for the rendered output, delegated to the formatter so
    real entry size drives the budget. Text-mode entries with long guidance
    can exceed the fixed-constant approximation by 2x+ on real-corpus content,
    so we render once per selected entry (~5 entries per call, ~1ms total)."""
    return estimate_rendered_tokens(entry, modality)
