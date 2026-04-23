"""Post-processing response rewriter.

Phase A cycle 5 closed the prompt-tuning avenue for hedging discipline on
conversational wardrobe items. The coaching LLM (gpt-4o-mini / Gemini) kept
reaching for natural outfit-building grammar ("your wide-leg cargos", "those
brown oxford shoes") when constructing suggested outfits from items that only
appeared in the Conversational (past mentions) source, not the Closet
(confirmed) source.

This module provides a lightweight pass that runs AFTER the coaching LLM
returns, rewrites those assertive references to hedged phrasing, and returns
the cleaned response. The rewrite is:

  "your <item>"   →   "that <item> you mentioned"
  "those <item>"  →   "those <item> you mentioned"

…only when <item> appeared ONLY in the conversational source of Tier 1
wardrobe knowledge. Items that also appear in the closet source are left
alone (assertive phrasing is correct there — the user owns them, Eura has
visual confirmation).

Already-hedged references ("I think you mentioned the navy blazer") are
detected and skipped so we don't double-hedge.

No side effects, no LLM calls, no DB calls. Pure string work.
"""

from __future__ import annotations

import re


# Context window around a match: if "you mentioned" / "you talked about" /
# "if you have" / "didn't you say" appears within this many characters of
# the "your X" match, treat the reference as already hedged and skip.
_HEDGE_PROXIMITY_CHARS = 40

_HEDGE_NEAR_PATTERNS = [
    re.compile(r"\byou\s+mentioned\b", re.I),
    re.compile(r"\byou\s+talked\s+about\b", re.I),
    re.compile(r"\bif\s+you\s+have\b", re.I),
    re.compile(r"\bdidn'?t\s+you\s+say\b", re.I),
    re.compile(r"\bi\s+think\s+you\b", re.I),
]


def _wardrobe_source_index(wardrobe) -> tuple[set[str], set[str]]:
    """Split wardrobe entries into (closet_items, conversational_items) as
    lowercase-normalized sets. Tolerates legacy list[str] (treats as unknown,
    which is neither closet nor conversational — returns empty sets)."""
    closet: set[str] = set()
    convo: set[str] = set()
    if not wardrobe or not isinstance(wardrobe, list):
        return closet, convo
    for entry in wardrobe:
        if not isinstance(entry, dict):
            continue
        text = (entry.get("text") or "").strip().lower()
        source = entry.get("source") or ""
        if not text:
            continue
        if source == "closet":
            closet.add(text)
        elif source == "conversational":
            convo.add(text)
    return closet, convo


def _nearby_hedge(response: str, match_start: int, match_end: int) -> bool:
    """Return True if a hedging phrase appears within _HEDGE_PROXIMITY_CHARS
    of the matched span. Prevents double-hedging when the coaching LLM
    already produced a hedged reference."""
    window_start = max(0, match_start - _HEDGE_PROXIMITY_CHARS)
    window_end = min(len(response), match_end + _HEDGE_PROXIMITY_CHARS)
    window = response[window_start:window_end]
    return any(p.search(window) for p in _HEDGE_NEAR_PATTERNS)


def rewrite_assertive_conversational(response: str, wardrobe) -> str:
    """Rewrite assertive phrasing on conversational-only wardrobe items.

    Args:
        response: Eura's final response text (post-LLM, post-combine).
        wardrobe: Tier 1 wardrobe_knowledge — list of {"text": ..., "source": ...}.

    Returns:
        Response text with "your <X>" / "those <X>" patterns rewritten to
        hedged phrasing when X is a conversational-only item. Unchanged
        otherwise.

    Pure function; no side effects. Safe to call on every coaching turn.
    """
    if not response or not isinstance(response, str):
        return response
    closet_items, convo_items = _wardrobe_source_index(wardrobe)
    # Items that are conversational-only — NOT in the closet. These are the
    # ones that need hedging when spoken assertively.
    convo_only = convo_items - closet_items
    if not convo_only:
        return response

    # Sort longest-first so that multi-word items ("wide-leg cargos") match
    # before their single-word components ("cargos") — otherwise the single
    # word would match inside the multi-word item and produce nested
    # rewrites.
    items_sorted = sorted(convo_only, key=len, reverse=True)

    # Phase 1: collect every rewrite candidate across all items, scored
    # against the ORIGINAL response so proximity checks aren't perturbed
    # by rewrites made earlier in the same pass. Each candidate is a
    # (start, end, replacement) tuple.
    candidates: list[tuple[int, int, str]] = []
    for item in items_sorted:
        escaped = re.escape(item)
        for determiner, replacement_prefix in (
            ("your", "that"),
            ("those", "those"),
        ):
            pattern = re.compile(
                rf"\b{determiner}\s+{escaped}\b",
                re.IGNORECASE,
            )
            for m in pattern.finditer(response):
                if _nearby_hedge(response, m.start(), m.end()):
                    continue  # already hedged in the ORIGINAL, leave it
                replacement = f"{replacement_prefix} {item} you mentioned"
                if m.start() == 0 or (
                    m.start() >= 2 and response[m.start() - 2 : m.start()] in (". ", "! ", "? ")
                ):
                    replacement = replacement[0].upper() + replacement[1:]
                candidates.append((m.start(), m.end(), replacement))

    if not candidates:
        return response

    # De-overlap: if two candidates overlap (e.g., nested item matches),
    # keep the longest original span. Sort then greedily filter.
    candidates.sort(key=lambda c: (c[0], -(c[1] - c[0])))
    kept: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, repl in candidates:
        if start < last_end:
            continue
        kept.append((start, end, repl))
        last_end = end

    # Phase 2: apply rewrites from end to start so earlier offsets don't
    # shift.
    for start, end, repl in reversed(kept):
        response = response[:start] + repl + response[end:]
    return response
