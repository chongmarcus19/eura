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

No LLM/DB calls. The rewrite is pure string work; it also runs a detection-only
capability-leak check (A3 camera-reach / A6 commerce dead-end) that LOGS but never
rewrites — its only side effect is a log line.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)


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
    # A3/A6 detection-only backstop: log (never rewrite) camera-reach and
    # commerce dead-end framings so the regression pass can measure the leak rate.
    detect_capability_leaks(response)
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
            ("my", "that"),
            ("these", "those"),
        ):
            pattern = re.compile(
                rf"\b{determiner}\s+{escaped}\b",
                re.IGNORECASE,
            )
            for m in pattern.finditer(response):
                if _nearby_hedge(response, m.start(), m.end()):
                    continue  # already hedged in the ORIGINAL, leave it
                replacement = f"{replacement_prefix} {item} you mentioned"
                if m.start() == 0 or (m.start() >= 2 and response[m.start() - 2 : m.start()] in (". ", "! ", "? ")):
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


# --------------------------------------------------------------------------- #
# A3 / A6 capability-leak detector (detection-only backstop)                   #
# --------------------------------------------------------------------------- #
# Prompt-only bans leak (the "your X" ban above is the precedent), so A3
# (camera-reach) and A6 (commerce dead-end) get a deterministic detector that
# LOGS — never rewrites. Clause-level rewriting is error-prone (unlike the
# noun-phrase swap above); enforcement is gated on the measured leak rate. The
# match objects are the offending phrase only — both bans are the same leak
# class: offering a capability voice cannot fulfill (camera + Phase-4 commerce).

_CAMERA_REACH_PATTERNS = [
    # Eura reaching for the camera ("show me what you wore", "take a photo from the side").
    # "let me see" is deliberately NOT here — it collides with the legitimate camera-on
    # acknowledgment ("Oh okay, let me see...") that the prompt keeps, and with thinking-aloud.
    re.compile(r"\bshow me\b", re.I),
    re.compile(r"\b(take|snap|send)\s+(me\s+)?(a|an|another|the)?\s*(photo|pic|picture|selfie|shot)\b", re.I),
]

_COMMERCE_DEADEND_PATTERNS = [
    # Async-fetch PROMISE — offering to retrieve/return items (dead-ends on "yes").
    re.compile(r"\bi'?ll\s+(find|pull|grab|send|track down|look for)\s+(you\b|some\b|a few\b|a couple\b)", re.I),
    re.compile(
        r"\b(let me|i can|i could)\s+(find|pull|grab|track down|look for)\s+(you\b|some\b|a few\b|a couple\b)", re.I
    ),
    # Offer-QUESTION whose "yes" needs the unbuilt fetch ("want me to find some?").
    re.compile(r"\bwant me to\s+(find|pull|look for|grab|track down)\s+(some|you|a few|a couple|it|one)\b", re.I),
    re.compile(r"\bshould i\s+(find|pull|look for|grab)\s+(some|you|a few|a couple)\b", re.I),
]


def detect_capability_leaks(response: str) -> list[dict]:
    """Flag camera-reach (A3) and commerce dead-end (A6) framings in Eura's
    output. Returns a list of {"category", "match"} and logs them so the
    A-regression pass can measure the leak rate. Detection only — never rewrites.
    Pure read; never raises into the caller."""
    if not response or not isinstance(response, str):
        return []
    leaks: list[dict] = []
    try:
        for category, patterns in (
            ("camera_reach", _CAMERA_REACH_PATTERNS),
            ("commerce_deadend", _COMMERCE_DEADEND_PATTERNS),
        ):
            for pat in patterns:
                for m in pat.finditer(response):
                    leaks.append({"category": category, "match": m.group(0)})
        if leaks:
            logger.warning("[CAPABILITY_LEAK] %s", leaks)
    except Exception:
        return leaks
    return leaks


# ---------------------------------------------------------------------------
# A4 — density overage detection (detection-only, mirrors the capability-leak
# detector above). Round 2 (tool-measured) found substantive turns — knowledge /
# prescription / probe — running 63-80w against a ≤40w knowledge / ≤30w coaching
# target, while relational turns held at 9-21w. We MEASURE the overage here rather
# than enforce a cap, because both enforcement levers fail the "don't mangle voice"
# bar (verified empirically against the Round-2 transcripts):
#   - an intent-aware token ceiling truncates the RICH knowledge turns mid-generation
#     (Rocky / brown-navy hit max_tokens at 47-57w, still over cap) — the moderate
#     turns self-limit cleanly but the rich ones get cut, and the cut is unreliable;
#   - a deterministic rephrase risks amputating the A1 probe or the decisive close,
#     which are frequently the last sentence.
# So this logs the overage as production telemetry to size the problem (the MCP test
# harness measures density straight off the returned response; nothing consumes this
# log yet — it's for real-usage visibility). Enforcement waits on a safe rephrase —
# same instrument-before-optimize posture as the capability-leak detector. Relational
# / weather / camera-narration
# intents are intentionally absent (different length budgets); capping them would
# starve the turns that already pass.
_SUBSTANTIVE_INTENTS = frozenset(
    {
        "fashion_question",
        "suggest_improvements",
        "find_complementary",
        "celebrity_style",
        "venue_dress_code",
        "accessory_question",
        "scent_question",
        "grooming_question",
        "check_compatibility",
    }
)
# The lenient (knowledge) line. Coaching/prescription target is tighter (≤30w); 40
# flags only clear overages so the metric stays signal-heavy rather than noisy.
# 2026-06-03: since the A4 brevity directive (eura_persona) intentionally allows the
# FIRST substantive voice turn ~65w (room for named specifics), this detector now
# logs [DENSITY_OVERAGE] on those by-design turns. That's expected telemetry, not a
# regression — read overage trends as "post-brevity floor," not "cap unmet."
_SUBSTANTIVE_WORD_CAP = 40


def detect_density_overage(response: str, intent: str | None) -> dict | None:
    """Flag a substantive (knowledge/prescription/probe) turn that runs past the
    word cap. Detection-only — returns the overage dict and logs it, never mutates
    the response. Relational intents (chat / greeting / emotional / clarification),
    weather, and camera-narration are exempt: Round 2 had relational turns at 9-21w
    already, and capping them would starve the turns that pass. Returns None when
    in-cap, non-substantive, or empty. Pure read; never raises into the caller."""
    if not response or not isinstance(response, str) or intent not in _SUBSTANTIVE_INTENTS:
        return None
    try:
        words = len(response.split())
        if words <= _SUBSTANTIVE_WORD_CAP:
            return None
        overage = {
            "intent": intent,
            "words": words,
            "cap": _SUBSTANTIVE_WORD_CAP,
            "over_by": words - _SUBSTANTIVE_WORD_CAP,
        }
        logger.warning("[DENSITY_OVERAGE] %s", overage)
        return overage
    except Exception:
        return None
