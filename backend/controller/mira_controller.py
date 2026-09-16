"""
Mira Controller - Main orchestration layer.
Handles user interactions, intent classification, workflow execution, and response formatting.
"""

import asyncio
import json
import logging
import re

import sys
import time
from datetime import datetime
from pathlib import Path

import async_timeout

from utils.perf import PerfTimer, perf_logger

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

# Import memory model
from api.models import UserMemoryModel
from controller.clarification import ClarificationMixin
from controller.handlers.chat_handlers import (
    _ADJ_VIBE_RE,
    ChatHandlersMixin,
    _is_explicit_deictic_shop_request,
    _parse_shop_budget,
)
from controller.handlers.closet_handlers import ClosetHandlersMixin
from controller.handlers.generation_handlers import GenerationHandlersMixin
from controller.handlers.outfit_creation_handlers import OutfitCreationHandlersMixin
from controller.handlers.rating_handlers import FORK_READ_FAILED_LINE, RatingHandlersMixin
from controller.handlers.scheduling_handlers import SchedulingHandlersMixin
from controller.handlers.selection_handlers import SelectionHandlersMixin
from controller.image_processing import ImageProcessingMixin
from controller.intent_classifier import classify_chat_type, classify_intents

# 2026-05-27: Fix 2 — combiner severed from the request loop. Import kept so
# the module stays in the dependency graph for potential future use; ruff
# F401 silenced explicitly rather than removed (per task constraint: "Don't
# delete response_combiner.py — just sever the call path").
from controller.response_combiner import combine_responses  # noqa: F401
from controller.cd_flags import CD5_BRAND_TOKEN_GUARD, CD5_OCCASION_SCOPED_STATE, cd_on
from controller.s_flags import (
    S1_LOCK_CONTRACT,
    S4_PREFERENCE_SCOPE,
    S2_OCCASION_LEDGER,
    S5_CORRECTION_ECHO,
    S3_ONE_ASK,
    S6_SIGHTED_CLAIMS,
    S7_TIMEOUT_CARRY,
    s_on,
)
from controller import constraint_ledger as _ledger
from controller.coaching_keywords import (
    low_info_streak as _low_info_streak,
    asked_to_look_without_marker,
    cut_camera_invite,
    strip_camera_invocation,
    anatomy_corrections as _anatomy_corrections,
    named_categories as _named_categories,
    unanswered_topics as _unanswered_topics,
)
from controller.response_rewriter import (
    _SUBSTANTIVE_INTENTS,
    begin_rewrite_capture,
    reset_rewrite_capture,
    defuse_premature_closure,
    detect_density_overage,
    detect_invented_third_party,
    detect_mirroring,
    detect_owned_purchase_claims,
    detect_personal_attribute_claims,
    detect_repeated_ack,
    detect_unassembled_endorsement,
    detect_unqualified_superlative,
    detect_self_repetition,
    reduce_em_dash_density,
    rewrite_assertive_conversational,
    suppress_repeat_farewell,
    suppress_extra_questions,
    suppress_redundant_scoped_question,
    suppress_repeat_question,
    suppress_restatement,
    scrub_phrase_tics,
    trim_incomplete_tail,
)
from controller.coaching_keywords import (
    asks_for_recap,
    declines_camera,
    answer_must_survive as _answer_must_survive,
    has_accessory_rejection,
    has_occasion_context as _has_occasion_context,
    imperative_camera_invite as _imperative_camera_invite,
    is_closure_signal,
    is_lock_signal,
    states_purchase_restraint,
)
from controller.coaching_keywords import has_currency_qualification as _has_currency_qualification
from controller.coaching_keywords import has_durability_promise as _has_durability_promise
from controller.coaching_keywords import is_filler_turn as _is_filler_turn
from controller.coaching_keywords import is_post_purchase_doubt as _is_post_purchase_doubt
from controller.coaching_keywords import is_purchase_question as _is_purchase_question
from controller.coaching_keywords import has_perishable_claim as _has_perishable_claim
from controller.coaching_keywords import is_currency_query as _is_currency_query
from controller import garment_facts as _garment_facts
from controller import item_state as _items
from controller import occasion_state as _occasions
from controller import response_rewriter as _rw
from controller.item_extractor import extract_items as _extract_items
from controller.item_extractor import merge as _merge_extracted
from prompts.eura_coaching_system import (
    _occasion_has_floor,
    _occasion_is_sensitive,
    below_floor_items,
)
from controller.response_formatter import format_error_response
from controller.fsm_session import EuraState, FSMSession
from controller.intent_to_state import INTENT_STATE_MAP
from controller.session_state import SessionState

# Import mixins
from controller.taste_context import TasteContextMixin

# Import LLM services
from services.llm import OpenAIClient

# Import database
from services.mart.garment_vocab import COLOR_MODIFIERS, MATERIAL_MODIFIERS
from services.storage import ClosetDatabase

# Tavily live-search enrichment (optional, fallback-safe — no-ops when unconfigured).
from services.fashion.web_enrichment import (
    BRAND_ENRICHMENT_DEADLINE_SEC,
    ENRICHMENT_DEADLINE_SEC,
    await_web_enrichment,
    detect_enrichment_trigger,
    fire_web_enrichment,
)

logger = logging.getLogger(__name__)


def _mod_of(controller) -> str:
    """The controller's modality, defaulting to the stricter reading.

    `modality` is set in `__init__`, and several suites construct a controller without running it.
    Defaulting to "voice" means an unknown door keeps every meaning guard armed — losing a rewrite
    is cheaper than shipping a turn that dropped a price on the door where it cannot be seen.
    """
    return getattr(controller, "modality", "voice") or "voice"


#: T4 — per-stage milliseconds for the LAST `_build_coaching_context` call, in
#: cumulative ms from its entry. Same present-vs-zero and same process-global caveat
#: as `LAST_REWRITE_CAPTURE` / `LAST_EXTRACTION`: correct for one turn at a time,
#: cross-contaminated between CONCURRENT sessions in one process. Sequential runs —
#: every pack, every profile-injection pass — are unaffected, and this is a
#: measurement channel rather than a behaviour one.
LAST_CONTEXT_TIMINGS: dict[str, float] = {}


def _safe_confidence(identity) -> float:
    """Coerce a taste_identity dict's `confidence` to float; any failure
    returns 0.0 (equivalent to "below all thresholds"). Used on the DB-read
    path where JSON values may have drifted from schema (manual ops patch,
    unrelated migration bug, tests seeding garbage). Never raises so callers
    can keep confidence comparisons inline without try/except ceremony.

    Mirrors the helper in prompts/eura_coaching_system.py — duplicated
    deliberately to keep the controller independent of the prompts layer.
    """
    if not isinstance(identity, dict):
        return 0.0
    try:
        return float(identity.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return 0.0


# Per-handler execution timeouts (seconds).
# Prevents a single hung handler from consuming the full 90s global timeout.
_HANDLER_TIMEOUTS = {
    "rate_outfit": 20,
    "analyze_outfit": 20,
    "find_complementary": 20,
    "check_compatibility": 15,
    "suggest_improvements": 15,
    "fashion_question": 10,
    "create_outfit": 10,
    "general_chat": 10,
    "small_talk": 10,
    "accessory_question": 10,
    "scent_question": 10,
    "grooming_question": 10,
    # Research intents — include external API + narration latency
    "celebrity_style": 20,
    "venue_dress_code": 20,
    "weather_check": 20,
    # Live product search (SerpAPI fetch + engine filters + narration)
    "shop_for_item": 25,
}  # Default for unlisted handlers (e.g. _handle_unclear_request): 15s

# Ceiling on the item-extraction leg of the intent gather (seconds). It rides along
# with classification precisely because it is normally the FASTER of the two and so
# costs the turn nothing — but nothing enforced that, and on 2026-08-27 a retrying
# OpenAI call stretched it to 21s and took a voice turn hostage. Set well clear of
# the healthy band (~0.55-2.95s observed) so it fires only on a genuine stall.
_EXTRACT_TIMEOUT_SEC = 4.0

# ---------------------------------------------------------------------------
# Social mode (Phase 3)
# ---------------------------------------------------------------------------
# How many turns commerce stays quiet after a social bid or a declined offer. TWO, not one,
# because one was measurably not enough: prod 2026-08-31 went "I love you" -> shorts -> "No." ->
# shorts again -> "No, I want to talk to you a little." A one-turn cooldown would have been spent
# on the first "No." and she would have pitched again on the very turn he spelled it out.
_SOCIAL_COOLDOWN_TURNS = 2

# Intents that ARE the social bid. Both, not `small_talk` alone: in the real transcript the bare
# "No." classified `general_chat` and only the spelled-out "No, I want to talk to you a little"
# reached `small_talk`. Gating on small_talk would have missed the turn that mattered most.
_SOCIAL_INTENTS = frozenset({"small_talk", "general_chat"})

# A refusal of a live offer, as opposed to a change of subject. Deliberately a short closed list
# of BARE refusals — "no thanks", "not right now", "I'm good" — matched on the whole utterance
# rather than as substrings. "No, I want to talk to you a little" is a refusal too, but it also
# reaches `small_talk`, so `_SOCIAL_INTENTS` already covers it and this list does not have to
# guess. Anything longer is a sentence with content in it, and content is not a refusal:
# "no, find me something cheaper" must never read as one.
_OFFER_DECLINE_PHRASES = frozenset(
    {
        "no",
        "nope",
        "nah",
        "no thanks",
        "no thank you",
        "not right now",
        "not now",
        "maybe later",
        "not really",
        "i'm good",
        "im good",
        "that's ok",
        "thats ok",
        "that's okay",
        "thats okay",
    }
)


def _is_offer_decline(user_input: str) -> bool:
    """Did the user turn down the offer that was on the table? Whole-utterance match only."""
    from utils.utterance import normalize

    return normalize(user_input) in _OFFER_DECLINE_PHRASES


# THE INTENT ALONE IS NOT A RELIABLE TRIGGER, measured rather than assumed. "I love you" classified
# `general_chat` in the 2026-08-31 prod session and `fashion_question` on a live replay of the same
# words — the classifier reads it differently depending on how much history is in front of it. A
# stance that only fires on a social INTENT therefore fires about half the time, which for this
# rule is the same as not shipping it.
#
# So the utterance gets a say too. Kept to EXPLICIT relational bids, phrased as anchored patterns
# rather than substrings: this list exists to catch someone stepping out of the task, not to detect
# mood. Anything softer belongs to the classifier, and anything about how the user is FEELING is a
# different product question that this is not quietly answering.
_SOCIAL_BID_RE = re.compile(
    r"""(?x)
    ^(?:
        (?:i\s+)?love\s+you\b
      | (?:i\s+)?(?:just\s+)?(?:want|wanna|need)\s+to\s+(?:just\s+)?talk\b
      | (?:can|could)\s+we\s+(?:just\s+)?talk\b
      | let'?s\s+(?:just\s+)?talk\b
      | how\s+are\s+you\b
      | you'?re\s+(?:so\s+)?(?:funny|great|the\s+best|awesome|sweet)\b
    )
    |
    \b(?:
        (?:want|wanna|need)\s+to\s+(?:just\s+)?talk\s+to\s+you
      | (?:just\s+)?talk\s+to\s+you\s+(?:a\s+little|for\s+a\s+(?:bit|sec))
    )\b
    """,
)


def _is_social_bid(user_input: str) -> bool:
    """Did the user step out of the task to talk to Eura rather than use her?"""
    from utils.utterance import normalize

    return bool(_SOCIAL_BID_RE.search(normalize(user_input)))


# 2026-05-27: Fix 2 — intents that justify staying in ConversationFlow.RATING.
# When the classified intent isn't one of these and the flow is RATING, the
# user has moved on; the flow is reset to IDLE so a stuck rating context (often
# from a VAD-truncated, misclassified turn) stops biasing later classifications.
_RATING_FLOW_INTENTS = frozenset({"rate_outfit", "analyze_outfit", "suggest_improvements", "coaching_read"})


#: A2 (Phase F) — the intents whose answer DEPENDS on having seen the frame. `check_compatibility`
#: is in here and is not in `_RATING_FLOW_INTENTS`, which is exactly how the first version of the
#: read-in-flight route missed its own target: `photo_flat_garment` T1 -- "does this go with the
#: jeans I wore yesterday" -- classifies as `check_compatibility` and never reaches the rating
#: handler the route was written into.
def _note_clarification_hijack() -> None:
    """J7 defect 2 — count the unconditional clarification sever, before it is changed.

    intent_classifier short-circuits on a pending_clarification BEFORE any model call, so the
    intent leg reads classify_ms=0 -- that is the fingerprint board #163 identified. This sever
    then throws the answer into `_handle_unclear_request` unconditionally. It was written for the
    Phase-0 generation bridge but it also catches `rating_venue` and `rating_occasion`, which is
    what makes clarification.py's rating branches unreachable.

    Board #163's fix 2 is to scope the sever to the generation fields. Not done yet, deliberately:
    the harness prewarms and cannot reproduce this, so the counter is the only way the fix could
    be shown to have worked. Never raises.
    """
    try:
        from controller.handlers.rating_handlers import note_fork_race

        note_fork_race("clarification_hijack")
    except Exception:  # noqa: BLE001 — an instrument must never cost the turn
        pass


def history_said_from(conversation_history: list) -> list[str]:
    """SOURCE 3 — what HE said earlier this session. The reader half of a two-module contract.

    J6c. This read `m.get("role") == "user"` / `m.get("content")` for the whole of Phase I.
    `session_state.add_to_history` writes `{"user", "mira", "timestamp", "intents"}` -- no `role`,
    no `content` -- so it returned [] on EVERY live turn while `her_recent`, built four lines below
    its call site off `m.get("mira")`, was correct the whole time.

    THE BLAST RADIUS WAS FOUR PHASE I ARMS, NOT ONE. C1's basket gate is cross-turn by
    construction (the total is stated on T1, the overspend asserted on T4), so `_stated_total`
    returned None and the arm returned before it ever looked at the products -- the reported
    "does not fire live, fires when the observation is reconstructed by hand". The same empty list
    also fed C2's `_buy_verdict_gap_impl`, G2's invention source 3, the attribute arm and O1's
    blind-floor arm.

    EXTRACTED AND NAMED rather than fixed in place, because the reason it survived is that it was
    unreachable: it sat inside `_build_coaching_context`, and every C1/C2/G2 test in the suite
    hand-stamps `set_turn_memory(history_said=...)` instead. A named function is a function the
    join can be tested at -- see tests/test_j6c_history_said.py.
    """
    out: list[str] = []
    for m in conversation_history or []:
        if not isinstance(m, dict):
            continue  # a malformed row costs its own row and nothing else
        said = m.get("user")
        if said:
            out.append(str(said))
    return out


_READ_DEPENDENT_INTENTS = _RATING_FLOW_INTENTS | frozenset({"check_compatibility"})

#: A1/A3 (Phase G, wave 1) — THE INTENTS WHOSE HANDLERS ALREADY SPEAK THE CAMERA-STATE LINE.
#:
#: `_rate_or_analyze_outfit` calls `camera_state_repair` inside `_narrate_rating_coaching`, with
#: more context than the dispatch seam has — a stashed rating, a fork verdict, the occasion gate.
#: Running the check again before dispatch would pre-empt that richer path with a poorer one, so
#: these three are exempt and everything else is covered.
#:
#: `suggest_improvements` IS DELIBERATELY NOT IN THIS SET even though it is in
#: `_RATING_FLOW_INTENTS`. Its handler is `selection_handlers._handle_improvement_suggestions`,
#: which reaches only `_followup_scope_repair`; the file says so itself at its own line 174 —
#: "this door is not gated at all". The four Phase F stale-frame comparison turns all classify as
#: `suggest_improvements`, so exempting it on the strength of the set it belongs to would leave
#: A2's own instances uncovered. Membership in a set is not evidence that a caller runs.
_CAMERA_STATE_HANDLED_BY_HANDLER = frozenset({"rate_outfit", "analyze_outfit", "coaching_read"})

#: W1 SEAM 4 — intents whose handler owns the camera-state clarification INSTEAD of the dispatch
#: seam. Separate from the set above because that one exempts the READ intents and this one exempts
#: an explicit sourcing request; they are different rules and folding them would hide which member
#: belongs to which. (Shipped unconditionally in Round 2 — no flag; see test_w1_w7_camera_commerce.)
_CAM_PRECEDENCE_EXEMPT = frozenset({"shop_for_item"})

# 2026-05-27: Fix 2 — multi-intent → single-intent routing priority. When the
# classifier returns multiple intents (e.g. ['small_talk', 'fashion_question']),
# we prefer the fashion-relevant one as primary and run ONE handler. The
# combiner path is dead (3 LLM calls, 7-8s latency for zero quality gain).
# Emotion-then-action coaching tone covers the small-talk facet of the turn
# without a dedicated handler. Order in this set is irrelevant — first-match
# wins via classifier order.
_FASHION_PRIORITY_INTENTS = frozenset(
    {
        "fashion_question",
        "create_outfit",
        "celebrity_style",
        "accessory_question",
        "brand_preference",
        "suggest_improvements",
        "coaching_read",
        "rate_outfit",
        "analyze_outfit",
        "find_complementary",
        "scent_question",
        "grooming_question",
        "check_compatibility",
        "venue_dress_code",
        "weather_check",
    }
)


def _resolve_primary_intent(intents: list[dict], *, frame_stale: bool) -> tuple[list[dict], str | None]:
    """Pick the primary intent of a multi-intent turn. Returns (reordered intents, reason or None).

    FASHION PRIORITY (2026-05-27, Fix 2): a fashion intent outranks a co-classified conversational
    one, so the FSM, flow recovery and the handler loop all read the primary at index 0.

    AN EXPLICIT SHOP REQUEST WITH NO FRAME STAYS A SHOP REQUEST (Round 2, P4 seam 6). Prod
    2026-09-10, text: a request for nicer, more upscale shirts classified
    ['shop_for_item', 'suggest_improvements']; fashion priority promoted suggest_improvements,
    which with no frame reroutes to fashion_question — no search — and she asked a question
    instead of shopping. `suggest_improvements` needs a look to improve; without one, the request
    is the search. So when no frame is held, `shop_for_item` wins from any position.
    """
    if not intents or len(intents) <= 1:
        return intents, None
    if frame_stale:
        shop = next((i for i in intents if i.get("intent") == "shop_for_item"), None)
        if shop is not None:
            if shop is intents[0]:
                return intents, None
            return [shop] + [i for i in intents if i is not shop], "shop_without_frame"
    fashion_first = [i for i in intents if i.get("intent") in _FASHION_PRIORITY_INTENTS]
    if fashion_first and fashion_first[0] is not intents[0]:
        primary = fashion_first[0]
        return [primary] + [i for i in intents if i is not primary], "fashion_priority"
    return intents, None


# Pass 5C routing fix — FSM coaching states in which a casual (general_chat /
# small_talk) turn should be kept in the coaching handler so the injected 5C
# accessory/camera beat can fire (general_chat caps at 50 tokens / "one sentence"
# and suppresses it). See the remap in process_user_request.
_COACHING_STATES = frozenset(
    {
        EuraState.COACHING_CLOTHING,
        EuraState.COACHING_ACCESSORIES,
        EuraState.COACHING_GROOMING,
    }
)
# Compound greeting/goodbye/thanks signals that classify_chat_type misses (it only
# matches short exact phrases) — e.g. "thanks, see you later". A turn matching
# these stays a clean close and is NOT pulled into the coaching handler.
_CLOSE_THANKS_SIGNALS = (
    "thank",
    "appreciate it",
    "bye",
    "see you",
    "see ya",
    "talk later",
    "talk soon",
    "gotta go",
    "gotta run",
    "catch you later",
    "take care",
    "good night",
    "goodnight",
)


def _is_clean_close(user_input: str) -> bool:
    """True when the turn is a greeting/goodbye/thanks — it should keep its clean
    close and NOT be remapped into the coaching handler by the 5C routing fix."""
    if classify_chat_type(user_input) in ("greeting", "goodbye", "thanks"):
        return True
    low = (user_input or "").lower()
    return any(sig in low for sig in _CLOSE_THANKS_SIGNALS)


def _should_keep_in_coaching(intent: str, fsm_state, user_input: str) -> bool:
    """Pass 5C routing fix decision: a casual turn (general_chat/small_talk) while the
    FSM is in a coaching state should be kept in the coaching handler (remapped to
    fashion_question) so the injected 5C beats aren't suppressed by general_chat's
    50-token budget — UNLESS it's a clean close (greeting/goodbye/thanks)."""
    return (
        intent in ("general_chat", "small_talk") and fsm_state in _COACHING_STATES and not _is_clean_close(user_input)
    )


# Board R4 P2 — promote a coaching-classified ATTRIBUTE-SWAP follow-up back into a shop
# search. After a shop turn (self.state.last_shop_query set), an utterance like "do they have
# that in leather?" / "any of those in navy?" swaps a material/color/vibe on the PRIOR item but,
# lacking an explicit search verb, classifies as coaching (suggest_improvements / fashion_question
# / check_compatibility). It then never reaches the shop handler where _maybe_adjust_prior_query
# rebuilds the query from last_shop_query. This guard flips ONLY these routable non-shop intents
# to shop_for_item. `coaching_read` is deliberately excluded — it is a persona-client label, not
# in the handler dispatch map, so it never routes as a primary intent.
_SHOP_PROMOTE_ELIGIBLE = frozenset({"suggest_improvements", "fashion_question", "check_compatibility"})
_PHOTO_SHOP_PROMOTE_ELIGIBLE = frozenset({"suggest_improvements", "find_complementary", "fashion_question"})


def _should_promote_photo_shop(primary_intent: str, user_input: str, held_read: str) -> bool:
    """Promote an explicit visual-reference shopping ask only when the photo has a grounded read."""
    return (
        primary_intent in _PHOTO_SHOP_PROMOTE_ELIGIBLE
        and bool(held_read)
        and _is_explicit_deictic_shop_request(user_input)
    )


# The swap attribute (material/color) must appear inside an ADJUSTMENT FRAME so an opinion turn
# ("is leather worth it?") or a facts turn ("do they have good reviews?") does NOT promote — the
# attribute is bound to the framing in each pattern, never matched bare. Vibe/aesthetic shifts
# ("something more streetwear", "make it warmer") are handled by the "more X" pattern + the
# vibe-lead-in fallback below. Reuses garment_vocab's modifier sets and chat_handlers' _ADJ_VIBE_RE.
_ADJ_ATTR = "|".join(sorted(MATERIAL_MODIFIERS | COLOR_MODIFIERS, key=len, reverse=True))
_ADJ_PROMOTE_RES = (
    re.compile(rf"\b(?:in|with)\s+(?:{_ADJ_ATTR})\b", re.IGNORECASE),
    re.compile(rf"\b(?:{_ADJ_ATTR})\s+(?:one|ones|version|option|options|pair)\b", re.IGNORECASE),
    re.compile(rf"\b(?:what|how)\s+about\s+(?:a\s+|an\s+|in\s+|some\s+)?(?:{_ADJ_ATTR})\b", re.IGNORECASE),
    re.compile(rf"\bbut\s+(?:in\s+)?(?:{_ADJ_ATTR})\b", re.IGNORECASE),
    re.compile(rf"\bgot\s+any\s+(?:in\s+)?(?:{_ADJ_ATTR})\b", re.IGNORECASE),
    re.compile(rf"\bany\s+(?:of\s+(?:those|them)\s+)?(?:in\s+)?(?:{_ADJ_ATTR})\b", re.IGNORECASE),
    re.compile(
        r"\b(?:something|anything|make it|want it|want something|go|get)\s+"
        r"(?:a bit\s+|a little\s+)?more\s+[a-z][a-z\-]+\b",
        re.IGNORECASE,
    ),
)
_ADJ_VIBE_LEADIN_RE = re.compile(r"\b(?:something|make it|want it|a bit|a little)\b", re.IGNORECASE)


def _is_shop_adjustment(user_input: str) -> bool:
    """Board R4 P2. True when `user_input` adjusts a PRIOR shop result by swapping an attribute
    (material/color/vibe/aesthetic) rather than asking an opinion or naming a fresh, unrelated
    intent. Gates the shop-promotion guard: 'do they have that in leather?' -> True, but
    'is leather worth it?' / 'do they have good reviews?' -> False. A garment noun is intentionally
    NOT a disqualifier (the board's own example is 'do they have anything like that in leather? I
    kinda want a leather bomber') — the attribute-in-frame patterns already separate a swap from a
    bare desire like 'I kinda want a leather jacket'."""
    text = (user_input or "").lower()
    if any(rx.search(text) for rx in _ADJ_PROMOTE_RES):
        return True
    return bool(_ADJ_VIBE_LEADIN_RE.search(text) and _ADJ_VIBE_RE.search(text))


def _history_has_substantive_intent(history) -> bool:
    """True if any turn in `history` carried a substantive (knowledge/coaching)
    intent — the A4 brevity-tier signal. Pure function so it's unit-testable
    without a live controller. `history` entries are the conversation_history
    dicts ({"intents": [...], ...}); tolerates None / missing keys.

    Note: conversation_history is capped at the last ~5 turns (add_to_history),
    so the lookback is windowed — a substantive turn that rolled off the window
    reads as absent, and the next substantive turn would get the roomy (first)
    cap. That's a graceful degradation (occasionally roomy instead of tight),
    not a correctness break.
    """
    return any(any(i in _SUBSTANTIVE_INTENTS for i in (ex.get("intents") or [])) for ex in (history or []))


class _SkipHeardExtraction(Exception):
    """A8 — the heard-item extractor must not run on this turn.

    A sentinel rather than a nested `if`, because the extractor sits inside a try/except that
    already catches ImportError for the same block. Restructuring that block to hold a
    conditional would put the skip and the import guard on different indentation levels and
    make it easy for the next edit to reorder them. Raised and caught three lines apart.
    """


def _owns_for_gate(controller) -> list:
    """What the internal closet says he HAS, for the ownership arm. Never raises.

    Returns [] on any doubt, and the arm treats [] as "no state, no claim" — a cold run has a
    genuinely empty closet model and firing there would flag every warm-up turn on every cold
    pack for a different defect with a different fix.
    """
    try:
        from controller import item_state as _items

        return list(_items.state_summary(controller._item_states()).get("owns") or [])
    except Exception:  # noqa: BLE001 — a gate must never cost the turn
        return []


class MiraController(
    TasteContextMixin,
    ImageProcessingMixin,
    ClarificationMixin,
    OutfitCreationHandlersMixin,
    GenerationHandlersMixin,
    RatingHandlersMixin,
    ClosetHandlersMixin,
    ChatHandlersMixin,
    SchedulingHandlersMixin,
    SelectionHandlersMixin,
):
    """
    Main controller for Mira conversational AI stylist.

    Orchestrates:
    - Intent classification (understand user requests)
    - Workflow execution (call appropriate methods)
    - Response formatting (convert data to conversation)
    - Session state management (remember context)

    Usage:
        controller = MiraController(user_id="user-123")
        response = await controller.process_user_request("Create a casual outfit")
        print(response)  # "I'd suggest a grey hoodie with black pants..."
    """

    def __init__(self, user_id: str, session_id: str | None = None, modality: str = "text"):
        """
        Initialize controller for a user session.

        Args:
            user_id: UUID of the user
            session_id: Optional session ID (generated if not provided)
            modality: "text" (API) or "voice" (LiveKit agent)
        """
        self.user_id = user_id
        self.modality = modality
        # Only pass session_id if explicitly provided
        if session_id:
            self.state = SessionState(user_id=user_id, session_id=session_id)
        else:
            self.state = SessionState(user_id=user_id)

        # Initialize CV services (lazy loading for performance)
        self.clipseg = None
        self.clothing_segmentor = None  # Will be FashnSegmentor or SegFormerB2Segmentor
        self.fallback_segmentor = None  # For validation-based fallback
        self._bg_removal_session = None  # rembg session for non-worn items (u2net)
        self._bg_removal_fallback_session = None  # rembg fallback (isnet-general-use)
        self.fashionclip_model = None
        self.fashionclip_processor = None

        # Initialize database and LLM clients
        self.db = ClosetDatabase()
        self.llm_client = OpenAIClient()
        # Coaching / persona voice runs through the router (defaults to Gemini
        # 2.5 Flash per validation; env MODEL_ROUTE_PERSONA_RESPONSE /
        # MODEL_ROUTE_COACHING_READ overrides at runtime). Lazy so sessions
        # that never hit a persona handler don't pay the client-init cost.
        self._persona_llm: object | None = None
        self._coaching_read_llm: object | None = None

        # Taste context cache (avoids repeated DB reads within a session)
        self._taste_context_cache: str | None = None
        self._taste_context_loaded_at: datetime | None = None
        self._extraction_turn_counter: int = 0
        self._user_profile_cache: dict | None = None

        # User memory (persistent cross-session)
        self._memory_model = UserMemoryModel(db=self.db)

        # FSM session (initialized lazily via init_fsm())
        self.fsm: FSMSession | None = None

        # Tier 1 memory cache (populated in Phase 3)
        self._tier1_memory: dict | None = None
        # Is this the user's first EVER session? Resolved once per session by
        # _resolve_first_session and read by _build_coaching_context every turn after.
        # None = not resolved yet (never on a real turn — process_user_request resolves
        # before anything reads it — but the test doubles reach the context builder
        # directly, so the read defaults rather than raises).
        self._first_session: bool | None = None
        # Distilled-session count, cached alongside it. None means "returning user,
        # never counted" — the Tier 1 short-circuit answers is-first-session without
        # a COUNT, and inventing a number there would be worse than admitting we
        # don't have one.
        self._distilled_session_count: int | None = None
        # Strong references + explicit outcomes for session prewarming. The old
        # fire-and-forget tasks could be duplicated by /voice/prepare and an empty
        # Tier 1 fallback was indistinguishable from a genuinely new user.
        self._session_prewarm_tasks: dict[str, asyncio.Task] = {}
        self._session_prewarm_status: dict[str, str] = {
            "tier1": "pending",
            "profile": "pending",
            "taste": "pending",
            "first_session": "pending",
        }
        # Tier 2 recalls — populated per-turn when the user references a past
        # session. Reset every turn. Empty list means no recall this turn.
        self._tier2_recalls: list = []
        # Vision result cache — keyed on frame MD5, 30s TTL. Prevents
        # re-running the 5-7s gpt-4o vision call when multiple turns ask
        # about the same frame (e.g. "how does this look" → "what would you
        # change?" → "what about the shoes?"). The main cache path is via
        # state.last_rating (populated by the parallel architecture's
        # background scoring). This is a secondary cache that covers edge
        # cases where last_rating gets cleared or a different handler path
        # runs. Shape: {frame_md5: (timestamp, score_result_dict)}
        self._vision_cache: dict[str, tuple[float, dict]] = {}
        # Tier 2 attempted flag — tracks whether retrieval FIRED this turn
        # (even if it returned no results). Lets the coaching prompt
        # distinguish "didn't try" from "tried and empty" — critical for
        # preventing the LLM from fabricating past sessions.
        self._tier2_attempted: bool = False
        # Pending background tasks (fire-and-forget log writes, entry
        # extraction, taste extraction) that need to COMPLETE before
        # distillation reads from raw_session_logs. Without this, distillation
        # runs on a partial transcript — the final turns haven't been logged
        # yet, so their signals (preferences, items, rejections) never reach
        # the distilled summary.
        self._pending_bg_tasks: list = []
        # HOW A FINISHED BACKGROUND SEARCH REACHES THE PHONE. Injected by whoever owns a live
        # handset — `api/routes/hume._get_or_create_controller` in prod, a fake in tests, and
        # nothing at all on the text door or in the harness, where None means "no phone, narrate
        # on the next turn exactly as before". See controller/shop_transport.
        #
        # The controller is cached per USER and outlives any individual websocket (Hume mints a
        # fresh chatId on every reconnect), so the closure must resolve the live session when it
        # is CALLED, never capture one at injection.
        self._shop_deliver = None
        #: Injected by api/routes/hume.py, exactly like _shop_deliver above. None everywhere
        #: else (sims, the text door), which ack_transport reads as "no phone to speak into"
        #: rather than as a failure.
        self._ack_deliver = None
        #: The reference-card strip's own way onto the phone, injected by the same door and on
        #: the same terms as the two above. Used ONLY by the voice path: on text the cards ride
        #: home in the HTTP response, so there is nothing to push and this stays None.
        self._card_deliver = None
        #: Atomic coordinated-look board sender, injected by the Hume sidecar.
        self._look_board_deliver = None
        #: THE VOICE TURN'S DEFERRED CARD LOOKUP. Set by `_maybe_reference_cards` when it
        #: declines to resolve inline (voice only) and consumed once by
        #: `_schedule_reference_cards` after the rewrite chain settles. Carries the user's text
        #: because the resolver needs it to decide novelty; the response text it pairs with is
        #: deliberately NOT carried, because the deferred run uses the FINAL words rather than
        #: the model's raw ones. See `_schedule_reference_cards`.
        self._deferred_card_input: dict | None = None
        # Strong refs to an in-flight session end scheduled by the non-blocking
        # entry point. asyncio holds only a WEAK ref to a bare create_task
        # result, so without this the GC can cancel the session end mid-flight
        # and the session is never distilled (the same failure hume.py guards
        # against with its own _session_end_tasks set). Tasks self-remove.
        self._session_end_tasks: set = set()
        # Board #20 — async-decoupled shop. Holds one in-flight (or completed) product
        # search fired by _handle_shop_for_item so a LATER turn can narrate the results
        # without the voice turn blocking on SerpAPI. Shape:
        # {"query","budget_max","taste_identity","task": asyncio.Task,
        #  "products": list|None, "error": bool, "fired_at": monotonic}. Survives across
        # turns (the controller is cached per user) and is cleared on narration / reset.
        self._pending_shop: dict | None = None

        session_preview = self.state.session_id[:8] if self.state.session_id else "unknown"
        logger.info(f"Initialized MiraController for user {user_id[:8]}... session {session_preview}...")

    # ============================================
    # PUBLIC API - Main Entry Points
    # ============================================

    @property
    def camera_active(self) -> bool:
        """Single source of truth for Voice Mode vs Camera Mode.
        Reads from FSMSession. Returns False (Voice Mode) when FSM not initialized."""
        return self.fsm.camera_active if self.fsm else False

    def init_fsm(self) -> FSMSession:
        """Lazily creates FSMSession. Called by transport layer at session start.

        Also pre-warms Tier 1 memory in the background so the first coaching
        turn of the session doesn't pay the 1.3s DB query cost. By the time
        the user speaks, Tier 1 is already in memory.
        """
        if self.fsm is None:
            self.fsm = FSMSession(user_id=self.user_id)
            # Pre-warm Tier 1 memory + user profile in background — saves
            # ~2.3s combined on the first coaching turn of the session. The
            # DB queries run during app startup / camera positioning; by the
            # time the user speaks, both caches are warm.
            # Guarded because init_fsm can be called from sync test contexts
            # where no event loop is running.
            try:
                loop = asyncio.get_running_loop()
                self._session_prewarm_tasks["tier1"] = loop.create_task(self._ensure_tier1_loaded())
                self._session_prewarm_tasks["profile"] = loop.create_task(self._ensure_user_profile_cached())
                # Taste context joins the prewarm (2026-08-25). It is the third
                # session-cached read on the first coaching turn and the only one that
                # was not warmed here. A bonus, not a correctness dependency — its eight
                # call sites in chat_handlers now thread on a cold miss, so a prewarm
                # that has not landed yet costs a thread hop rather than a loop stall.
                self._session_prewarm_tasks["taste"] = loop.create_task(self._ensure_taste_context_cached())
            except RuntimeError:
                pass  # No running event loop — lazy load paths handle it
        return self.fsm

    async def await_session_prewarm(self) -> dict[str, str]:
        """Await the exact live cache loaders and return explicit stage outcomes.

        Empty profile/memory values are valid. Only the loaders' completion state
        decides adoption; content presence must never stand in for success.
        """
        tasks = dict(self._session_prewarm_tasks)
        if not tasks:
            tasks = {
                "tier1": asyncio.create_task(self._ensure_tier1_loaded()),
                "profile": asyncio.create_task(self._ensure_user_profile_cached()),
                "taste": asyncio.create_task(self._ensure_taste_context_cached()),
            }
            self._session_prewarm_tasks.update(tasks)
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        for stage, result in zip(tasks, results):
            if isinstance(result, BaseException):
                self._session_prewarm_status[stage] = "error"
            elif self._session_prewarm_status.get(stage) == "pending":
                self._session_prewarm_status[stage] = "success"

        if all(self._session_prewarm_status.get(stage) == "success" for stage in ("tier1", "profile", "taste")):
            try:
                await self._resolve_first_session()
                if self._session_prewarm_status.get("first_session") == "pending":
                    self._session_prewarm_status["first_session"] = "success"
            except Exception:  # pragma: no cover - _resolve currently degrades internally
                self._session_prewarm_status["first_session"] = "error"
        else:
            self._session_prewarm_status["first_session"] = "blocked"
        return dict(self._session_prewarm_status)

    @property
    def persona_llm(self):
        """Lazily-built PersonaClient for 'persona_response' (chat/smalltalk/
        fashion knowledge).

        Fallback policy: when the route's provider is openai-compatible
        (openai/mistral/google), init failure falls back to self.llm_client
        so handlers don't crash on a recoverable misconfig. When the route
        is anthropic, init failure RAISES — silent demotion to OpenAI would
        erase the model-specific behaviors (S09d honesty, opener discipline,
        prompt caching) that the route was switched to anthropic for."""
        if self._persona_llm is None:
            self._persona_llm = self._build_persona_client("persona_response")
        return self._persona_llm

    @property
    def coaching_read_llm(self):
        """Lazily-built PersonaClient for 'coaching_read' (outfit narration).
        Same fallback policy as persona_llm — anthropic route fails fast,
        openai-compat falls back to self.llm_client."""
        if self._coaching_read_llm is None:
            self._coaching_read_llm = self._build_persona_client("coaching_read")
        return self._coaching_read_llm

    def _build_persona_client(self, task: str):
        """Instantiate PersonaClient for `task`, with provider-specific
        fallback policy. Raises on anthropic init failure (silent demotion
        to OpenAI hides Haiku-specific behavior wins). For openai-compatible
        providers, logs and falls back to self.llm_client."""
        from services.llm.model_router import get_route
        from services.llm.persona_client import PersonaClient

        provider = get_route(task)["provider"]
        try:
            return PersonaClient(task)
        except Exception as e:
            if provider == "anthropic":
                logger.error(
                    f"PersonaClient[{task}] init failed on anthropic route: {e}. "
                    f"Failing fast — silent fallback to OpenAI would erase the "
                    f"model-specific behaviors this route depends on."
                )
                raise
            logger.warning(f"PersonaClient[{task}] init failed, falling back to OpenAIClient: {e}")
            return self.llm_client

    def set_camera(self, active: bool):
        """Updates camera state on FSM (the single source of truth).
        Voice Mode = False (default). Camera Mode = True.
        Auto-initializes FSM if not yet created."""
        self.init_fsm()
        self.fsm.set_camera(active)

    def get_fsm_state(self) -> str | None:
        """Returns current FSM state name for transport layer to query."""
        return self.fsm.state.value if self.fsm else None

    # ------------------------------------------------------------------
    # SESSION END — ONE PATH.
    #
    # A session used to end two ways through two different bodies of code: an
    # explicit/live end, and a transport / 15-min-inactivity end. Nobody
    # designed that; it accumulated. #107 is what the drift cost — the
    # taste-identity dispatch existed on only one of the two, so for every real
    # user identity was never written and read "frozen".
    #
    # There is now ONE boundary and ONE body of code. `_run_session_end` IS the
    # session end. The two public entry points below differ in exactly one
    # respect — whether they await it — and in nothing else.
    #
    # Do not add a third entry point that inlines any stage, and do not model
    # "which kind of end this was" (board #125): the point of this shape is
    # that the question stops existing. Mart drops are NOT session boundaries;
    # they are contextual events within a session.
    # ------------------------------------------------------------------

    def _claim_session_end(self) -> bool:
        """Claim the session boundary. Returns True for the first claimant only.

        The FSM's terminal ENDED state IS the latch, and it is set here —
        synchronously, before any stage runs — so a second end arriving while
        `_run_session_end` is still in flight is a no-op instead of a second
        full run. ENDED has no outgoing transitions, so nothing revives a
        claimed session.

        Returns False when there is no FSM at all, which is what makes both
        entry points safe to call on a controller that never started a session.
        """
        if not self.fsm or self.fsm.state == EuraState.ENDED:
            return False
        self.fsm.transition(EuraState.ENDED)
        return True

    async def _run_session_end(self) -> None:
        """THE session-end path. Every ended session runs exactly this, in
        exactly this order:

          1. drop an in-flight shop search — board #20, don't orphan it.
          2. drain pending background tasks — the raw_session_logs writes for
             the final turns must land BEFORE distillation reads them. Without
             the drain those turns are absent from the transcript and their
             signals (preference facts, life context, rejections) silently go
             missing from the summary.
          2b. stamp `session_activity.ended_at` — a refinement, not a dependency,
             and it must follow the drain: those tasks bump `last_turn_at`, so
             stamping earlier yields ended_at < last_turn_at.
          3. forced taste sweep over the final turn — a taste stated on a turn
             the extraction cadence debounced would otherwise be lost. Uses the
             SAME extraction path as an in-session turn, with force=True.
          4. distillation — writes this session's distilled_sessions row.
          5. taste-identity dispatch — formation (sessions 1-3) or cadence
             review (every 5th).

        Stage 5 MUST follow stage 4, and that ordering is the reason these are
        sequenced here rather than left to fire concurrently: the dispatch
        counts distilled_sessions to decide formation-vs-review, so it has to
        see THIS session's row. `distill_session_async` awaits a
        `with db.get_connection()` write, which auto-commits before the
        coroutine returns — so by the time stage 5 queries, the row is
        committed and visible.

        If stage 4 fails there is no new row, the count is stale, and stage 5
        simply doesn't land on a window boundary. It is still dispatched rather
        than skipped — unchanged from the live path — because a failed
        distillation is indistinguishable to the dispatch from a session that
        had nothing to distil.

        Every stage is individually non-fatal, so an early stage cannot starve a
        later one — a raise in the drop or the drain must not cost the session
        its distillation and its identity dispatch, which is #107's failure mode
        arriving through a different door. Only CancelledError propagates.
        Callers must already have claimed the boundary via `_claim_session_end`.
        """
        # 1. Board #20 — don't orphan an in-flight search.
        try:
            self._drop_pending_shop()
        except Exception as e:
            logger.warning(f"Session-end shop drop failed (non-fatal): {e}")

        # 2. Swap-then-drain, so a task appended while we're gathering belongs
        # to the next list rather than being lost to a clear after the fact.
        # CancelledError deliberately propagates (it is BaseException): if the
        # caller's timeout fired, abandoning the path is the correct response.
        try:
            pending = self._pending_bg_tasks
            self._pending_bg_tasks = []
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        except Exception as e:
            logger.warning(f"Session-end background drain failed (non-fatal): {e}")

        # 2b. Stamp the clean close on `session_activity`.
        #
        # AFTER THE DRAIN, NOT BEFORE IT, and the ordering is the whole point. The drain
        # above finishes the in-flight `_log_raw_session_turn` tasks, and each of those
        # bumps `last_turn_at`. Stamping first therefore produced rows where
        # `ended_at < last_turn_at` — which reads as a negative tail and makes
        # `ended_at - started_at` quietly short. A NULL `ended_at` is documented and
        # expected; a present-but-wrong one is the kind of number nobody re-checks.
        #
        # Still ahead of every EXPENSIVE stage (the taste sweep, distillation and the
        # identity dispatch all make model calls), so a caller timeout on those cannot
        # cost the stamp. And it stays a REFINEMENT either way: the row was written from
        # the turn path, so losing this leaves `last_turn_at` bounding the session.
        # Non-fatal like every stage here.
        try:
            from services.observability import session_activity

            # FLUSH FIRST, THEN STAMP. The per-turn upsert snapshots the counters when its
            # task runs, which is BEFORE this turn's `finally` adds its latency — so the
            # final turn's tally would otherwise never reach the row. This is the flush
            # that closes that gap, and it is also why `total_latency_ms` can be trusted
            # to cover every turn rather than every turn but the last.
            await asyncio.to_thread(
                session_activity.upsert_turn,
                self.db,
                session_id=self.state.session_id,
                user_id=self.user_id,
                modality=self.modality,
                turn_count=self.state.turns_elapsed,
                quality=dict(self.state.quality_counters),
            )
            await asyncio.to_thread(session_activity.mark_ended, self.db, self.state.session_id)
        except Exception as e:
            logger.warning(f"Session-end activity stamp failed (non-fatal): {e}")

        # Read the consultation capture (Phase A §2.6) before anything can tear
        # in-session state down; stage 5 needs it. None if the consultation gate
        # didn't fire this session.
        consultation_response = None
        if self.fsm and isinstance(self.fsm.in_session_state, dict):
            consultation_response = self.fsm.in_session_state.get("consultation_response")

        # 3. Forced taste sweep. Idempotent-safe — upsert_taste_extraction
        # deep-merges with list dedup, so re-capturing an already-written
        # signal adds no duplicate entries.
        try:
            history = self.state.conversation_history
            if history:
                last = history[-1]
                await self._extract_signals_and_memories(
                    last.get("user", ""), last.get("mira", ""), last.get("intents", []), force=True
                )
        except Exception as e:
            logger.warning(f"Session-end taste sweep failed (non-fatal): {e}")

        # 3b. DURABLE DIVESTMENT (board #9, approved by Marcus). A garment he said
        # he gave away stops being loaded next session. Runs HERE — session end, not
        # mid-turn — because a divestment stated and then corrected two turns later
        # must not already have been written. Best-effort like everything else in
        # this sweep; a memory write must never be why a session fails to close.
        try:
            from services.memory.divestment import apply_divestments

            _states = self._item_states()
            if _states:
                apply_divestments(self.db, self.user_id, _states)
        except Exception as e:
            logger.warning(f"Session-end divestment sweep failed (non-fatal): {e}")

        # T1 — THE DURABLE PREDICATION AXES. Runs AFTER divestment on purpose: a garment
        # he gave away is archived first, so a fit concern is not written onto a row that
        # is on its way out. Same best-effort contract — a memory write must never be why
        # a session fails to close.
        try:
            from services.memory.predication import apply_predications

            _states = self._item_states()
            if _states:
                apply_predications(self.db, self.user_id, _states)
        except Exception as e:
            logger.warning(f"Session-end predication sweep failed (non-fatal): {e}")

        # 4. Distillation.
        try:
            from services.memory.distillation_service import distill_session_async

            # THE REJECTION MUST OUTLIVE THE SESSION. `shop_negative_terms` is in-memory and dies
            # here, and so does `last_shop_products` — so a user who rejects technical-fabric
            # hoodies today and again next week teaches Eura nothing either time. `soft_rejections`
            # is the existing durable channel (it folds into `taste_signals` as negatives inside
            # the distiller), so hand this session's corrections over on the way out rather than
            # inventing a second store for them.
            _rejected = list(getattr(self.state, "shop_negative_terms", []) or []) + [
                t for t in (getattr(self.state, "shop_negative_attributes", []) or [])
            ]
            await distill_session_async(
                self.state.session_id,
                self.user_id,
                session_rejections=_rejected,
            )
        except Exception as e:
            logger.warning(f"Session-end distillation failed (non-fatal): {e}")

        # 5. Taste identity — formation or cadence review. Never raises.
        await self._dispatch_taste_identity_after_distill(self.user_id, consultation_response)

    def on_session_end(self) -> None:
        """Non-blocking session end, for callers that must not wait: the
        transport layer (WebSocket disconnect, Hume EVI session end, explicit
        hangup) and the 15-min inactivity timeout in `process_user_request`.

        Schedules `_run_session_end` and returns. The FSM is already ENDED when
        this returns; the writes land shortly after.

        Safe to call even if the FSM was never initialized. Idempotent.
        """
        if not self._claim_session_end():
            return
        coro = self._run_session_end()
        try:
            task = asyncio.create_task(coro)
        except RuntimeError:
            # No running event loop — a caller outside the app's async context.
            # Nothing can be scheduled and the boundary is already claimed, so
            # log loudly rather than raise into a transport teardown. Close the
            # coroutine we never got to schedule, so it doesn't surface later as
            # a bare "coroutine was never awaited" warning far from here.
            coro.close()
            logger.error("Session end could not be scheduled (no running event loop) — session not distilled")
            return
        self._session_end_tasks.add(task)
        task.add_done_callback(self._session_end_tasks.discard)

    async def on_session_end_async(self) -> None:
        """Awaited session end, for callers that need the session on disk before
        they continue: the live Hume path (`_finalize_session_end`), the sim
        MCP's end_session, the journey harness, tests.

        Runs the same `_run_session_end` as `on_session_end` — waiting for it is
        the only difference. Idempotent.
        """
        if not self._claim_session_end():
            return
        await self._run_session_end()

    def set_frame(self, frame_bytes: bytes, provenance: str = "camera"):
        """
        Set the current camera frame for analysis.
        Called by voice agent when processing video frames.

        Also fires pre-emptive vision scoring if camera is active and no
        recent scoring exists for this frame. The user hasn't spoken yet —
        by the time they do, the scoring result may already be stashed on
        state.last_rating, making Turn 1 a narration-only response (~1s).

        Args:
            frame_bytes: JPEG/PNG encoded image bytes
            provenance: "camera" (tapped through the invocation sheet) or "attachment" (text door).
                Recorded on state for observability (board #497); it does NOT gate lifetime — a
                captured frame is that outfit until replaced or the session ends, either way.
        """
        self.state.set_frame(frame_bytes, provenance=provenance)
        if self.camera_active:
            self._pre_score_frame()

    def _pre_score_frame(self):
        """Fire background outfit scoring speculatively — before user speaks.

        Triple-debounced to prevent per-frame scoring spam:
        1. _has_fresh_deep_read() — frame already scored (hash match)
        2. _pre_score_running — task already in flight
        3. 30s time cooldown — at most one speculative call per 30s window
           (reviewer R1: consecutive frames have different bytes even on a
           static camera, so hash-based debounce alone is insufficient)
        """
        import time as _time

        if not self.camera_active or not self.state.current_frame:
            return
        # Can't call _has_fresh_deep_read here — it's on the rating mixin.
        # Check last_rating + frame hash directly.
        if self.state.last_rating and self.state.last_rating.get("frame_data"):
            import hashlib

            stashed_hash = hashlib.md5(self.state.last_rating["frame_data"]).hexdigest()
            current_hash = hashlib.md5(self.state.current_frame).hexdigest()
            if stashed_hash == current_hash:
                return
        if getattr(self, "_pre_score_running", False):
            return
        if _time.monotonic() - getattr(self, "_last_pre_score_time", 0) < 30:
            return

        self._pre_score_running = True
        occasion = (self.fsm.occasion if self.fsm else None) or "casual"

        async def _run():
            try:
                from methods.rating import score_outfit_from_photo
                from utils.image_utils import compress_image

                frame = self.state.current_frame
                if not frame:
                    return
                compressed = compress_image(frame, quality=85, max_size=(1024, 1024))
                await self._ensure_user_profile_cached()
                user_profile = self._get_cached_user_profile()
                result = await score_outfit_from_photo(
                    image_data=compressed,
                    occasion=occasion,
                    season=self.state.context.get("calendar_season", "current"),
                    weather=self.state.context.get("weather", "mild"),
                    user_profile=user_profile,
                )
                self.state.last_rating = {
                    **result,
                    "frame_data": frame,
                    "_scored_occasion": occasion,
                }
                # Write to vision cache too
                import hashlib

                fh = hashlib.md5(frame).hexdigest()
                if hasattr(self, "_vision_cache"):
                    self._vision_cache[fh] = (_time.monotonic(), result)
                logger.info(f"Pre-emptive scoring complete: score={result.get('score')}, occasion={occasion}")
            except Exception as e:
                logger.debug(f"Pre-emptive scoring failed (non-fatal): {e}")
            finally:
                self._pre_score_running = False
                self._last_pre_score_time = _time.monotonic()

        try:
            asyncio.create_task(_run())
        except RuntimeError:
            pass  # No event loop (sync context)

    def _sight_context(self, cv_context) -> dict:
        """The three prompt keys that assert WHAT SHE SAW, or empties when she may not claim.

        Board #78. `may_claim_outfit` is the same predicate `_maybe_reference_cards` already
        uses to refuse a card on a look that forbids claims; this puts it in front of the
        prompt block that says "What you see (CV output)". A list handed to the model under
        that heading is sight, whatever its provenance -- and on the black frame its provenance
        was the closet.

        UNKNOWN STATES STILL SEE, matching `may_claim_outfit`'s own permissive default: an
        unreasoned state must not silently mute a working feature, and the states that refuse
        here are the four explicit failures (no image, invalid model output, low quality,
        stage disagreement).

        Never raises: a broken gate must cost the annotation, never the turn.
        """
        items = (cv_context or {}).get("items", []) or []
        try:
            from controller.look_state import may_claim_outfit

            st = getattr(self.state, "look_state", None)
            if items and st is not None and not may_claim_outfit(st):
                logger.info("[SIGHT] cv_output withheld | reason=look_state=%s", st)
                return {"cv_output": [], "closet_matched": [], "cold_identified": False}
        except Exception:  # noqa: BLE001 — a gate must never cost the turn
            logger.debug("[SIGHT] claim gate failed; leaving cv_output as-is", exc_info=True)
        return {
            "cv_output": items,
            "closet_matched": (cv_context or {}).get("closet_matches", []),
            "cold_identified": (cv_context or {}).get("cold_identified", False),
        }

    def _subject_is_third_party(self) -> bool:
        """Is the photo in play of someone OTHER than the person talking to her?

        A8 (Phase E). Read off the held verdict's `perception.subjects.provenance`, which the
        perception stage sets. Both wardrobe doors consult it -- the seen-item ingest in
        `closet_ingest` and the heard-item extractor below -- so a garment on a stranger cannot
        enter the wardrobe model by either route.

        UNKNOWN IS NOT THIRD PARTY. The default is permissive on purpose and it matches the
        ruling: a tripod shot of the user and a candid of a stranger look identical to the
        model, and refusing on an unknown would quietly stop the closet learning from ordinary
        photos. Only an explicit `third_party` refuses.

        Never raises.
        """
        try:
            verdict = getattr(self.state, "get_verdict", lambda: None)()
            per = verdict.get("perception") if isinstance(verdict, dict) else None
            subjects = per.get("subjects") if isinstance(per, dict) else None
            if not isinstance(subjects, dict):
                return False
            return str(subjects.get("provenance") or "").lower() == "third_party"
        except Exception:  # noqa: BLE001 — a provenance read must not cost the turn
            return False

    def _evidence_is_pending(self) -> bool:
        """A photo has landed and no read for THAT photo has come back yet.

        A2 (Phase E). This exists to tell two absences apart, because `look_state` is None for
        both and they want opposite treatment:

          no camera turn happened      every text turn. J7 must still cut here -- an imperative
                                       invite appended to an ordinary reply is an ORDER, which
                                       is J7's actual target.
          the read has not landed      a frame is in hand and the reasoner has not answered for
                                       it. She cannot claim anything about the look, so an ask
                                       is the ONLY way forward and cutting it leaves her
                                       reporting an inability and stopping.

        `look_state` has exactly one writer, `_record_look_state`, on the reasoner path. Every
        turn that never reaches the reasoner leaves it None, so `_ls is None` on its own cannot
        separate these -- and treating None as a repair, which is the obvious fix, RETIRES J7 on
        every text turn with the suite green.

        Keyed on the frame rather than on a second reading of the sentence, and requires the
        hashes to DISAGREE rather than merely to be absent: a verdict already stamped for this
        frame means the read landed, so nothing is pending. Never raises -- a broken predicate
        here must not decide a cut by accident.
        """
        try:
            state = getattr(self, "state", None)
            if state is None or not getattr(state, "current_frame", None):
                return False
            verdict_hash = getattr(state, "get_verdict_frame_hash", lambda: None)()
            frame_hash = self._frame_hash() if hasattr(self, "_frame_hash") else None
            return not (verdict_hash and frame_hash and verdict_hash == frame_hash)
        except Exception:  # noqa: BLE001 — an unknown answer must not silently cut the ask
            logger.debug("[CAMERA] evidence-pending check failed", exc_info=True)
            return False

    def _take_camera_marker(self, text: str) -> str:
        """Pull Eura's [LOOK] marker out of a reply and record the decision on state.

        EVERY exit from process_user_request that can carry LLM-written text must go through here.
        The marker must never survive into what the user hears — a missed strip has her literally
        saying "bracket LOOK" out loud — and the flag it sets is what the transport turns into an
        open-the-camera signal, so a missed strip ALSO means she asks to see and no camera opens.

        (The unclear-intent path is the one that catches people out: it looks like a canned redirect,
        but it falls through to _handle_general_chat, which is a real LLM call on the coaching prompt
        — and it returns early, before the main strip.)
        """
        cleaned, invoked = strip_camera_invocation(text)
        worded = (not invoked) and asked_to_look_without_marker(cleaned, invoked)
        if not (invoked or worded):
            return cleaned

        # J7 (2026-08-25) — AN INVITE THAT SHIPS HAS TO BE ONE HE CAN DECLINE.
        # `_CAMERA_OFFER_5C2` already names "let me see it" and "show me how it's
        # sitting" as the wrong shape, and c9c0c5f6 and 38f37553 produced them anyway.
        # Prompt-only bans leak; this is the deterministic half. Cut rather than
        # rewritten — turning an order into a question changes what she decided to do,
        # not how she said it. The timing gate (locked / closed / declined / spent) is
        # below and is unchanged.
        _imperative = _imperative_camera_invite(cleaned)
        if _imperative:
            # D4 (board #53) — J7's CUT AND MARCUS'S REPAIR COPY WERE IN DIRECT CONFLICT, and
            # this is where the board #8 line lost its second half.
            #
            # J7 cuts an imperative invite because an invite that ships has to be one he can
            # decline. Its target is an ORDER appended to an ordinary turn. But W1's ruled repair
            # IS an imperative invite — "Can't see it yet — show me again. [LOOK]" — and cutting
            # it leaves "Can't see it yet.", a report of failure with no way forward.
            #
            # THE INTERACTION IS WHY NOBODY SAW IT. The em dash protected the clause: J7 only
            # matches a standalone sentence, and `reduce_em_dash_density` upstream turns
            # "yet — show me again" into "yet. Show me again." — a legitimate edit that hands
            # this cutter a target it could not otherwise reach. Two correct mechanisms, and the
            # amputation lives in the seam between them, which is exactly why the ruling put the
            # invariant at chain level rather than inside either one.
            # NARROWED TO THE REPAIR TURN, because a blanket guard here KILLS J7. Every
            # invite J7 targets is an ask by construction, so protecting all of them would
            # mean it never cuts anything again — I wrote that version first and it silently
            # retired a shipped rule.
            #
            # The distinction is what the remainder is left saying. On a repair turn the ask
            # is the ONLY way forward: cut it and she reports an inability and stops. On an
            # ordinary turn she has already given a read and the invite is an ORDER appended
            # to it, which is J7's actual target and still gets cut.
            #
            # Keyed on W1's own state rather than on a second reading of the sentence.
            from controller.look_state import may_claim_outfit as _may_claim

            # A2 (Phase E) — THE GUARD WAS DARK ON THE LEAST-EVIDENCED TURNS.
            #
            # `_ls is not None and ...` means an absent look state took the ELSE branch and J7
            # cut unguarded. photo_junk shipped the same raw string two ways in one run because
            # of it: T1 had a look state and T2 did not.
            #
            # The obvious repair -- treat None as a repair -- retires J7 everywhere, because
            # `look_state` is None on every turn that never reaches the reasoner, which is every
            # text turn. Named before shipping, per the standing rule, and not shipped. What
            # ships distinguishes "no camera turn happened" from "the read has not landed": see
            # `_evidence_is_pending`. The least-evidenced turn is now the most-protected one,
            # and an imperative invite on an ordinary text turn is still cut.
            _ls = getattr(self.state, "look_state", None)
            _is_repair = (_ls is not None and not _may_claim(_ls)) or (_ls is None and self._evidence_is_pending())
            _cut = cut_camera_invite(cleaned)
            _kept = _rw.protect_the_ask(cleaned, _cut, "cut_camera_invite") if _is_repair else _cut
            # A5 — this is a chain edit like any other, so it carries the meaning invariant too.
            # It sits OUTSIDE the stage loop and was the one `protect_the_ask` call the wiring
            # pass missed; a test now asserts the two are paired everywhere rather than counted
            # in the stage loop alone.
            _kept = _rw.preserve_meaning(cleaned, _kept, "cut_camera_invite", _mod_of(self))
            if _kept == _cut:
                cleaned = _cut
                logger.info("[CAMERA] imperative invite cut: %r", _imperative)
                _rw.LAST_REWRITE_CAPTURE.setdefault("imperative_camera_invites", []).append(_imperative)

        # A10 — MAX ONE INVITE PER SESSION, AND NONE AFTER A DECLINE. Both were
        # acceptance criteria and neither was enforced anywhere: suppression was
        # prompt-only, and a live pass produced two invites with the second
        # following a plain-English refusal.
        #
        # The marker is stripped AND the asking sentence is cut, because a marker
        # removed on its own leaves "Want to show me how it's sitting?" as text with
        # no camera behind it — the "ask into a void" the miss-logger below warns of.
        #
        # J4 (2026-08-24) — A WORDED INVITE SPENDS THE BUDGET TOO. This is the whole
        # of run b8609282's three invites (T5, T7, T8, the last as the closing line).
        # The cap was keyed on `camera_invited_this_session`, which was set ONLY when
        # a `[LOOK]` marker was emitted. An invite phrased in words with no marker
        # took the `elif` below, got logged as a CAMERA_MISS, and consumed nothing —
        # so it neither opened a camera nor stopped the next ask. A budget that only
        # counts the well-formed half of the behaviour is not a cap.
        declined = bool(getattr(self.state, "camera_declined", False))
        spent = bool(getattr(self.state, "camera_invited_this_session", False))
        # J4 — TWO MORE MOMENTS WHERE AN INVITE IS WRONG EVEN ON THE FIRST ASK.
        # Run 65a5d0de T7 invited immediately after "Locked."; b8609282 T8 closed the
        # session on one. Neither is a repeat, so the one-per-session cap could not
        # see either. Both are about TIMING: there is nothing left to look at once the
        # outfit is settled, and an invite as the last thing she says is a question
        # the user has already walked away from.
        # GUARDED, and not defensively-for-the-sake-of-it. `_take_camera_marker` runs
        # on EVERY text-bearing exit, including canned and early-return paths where
        # `fsm` is not set up — and an AttributeError here is converted by the caller
        # into a generic api_error, i.e. the user hears "I'm having a temporary
        # hiccup" and the cause is four frames from anything that looks like a camera.
        # That is trap #2 from the previous round, in a new location; adding the two
        # reads without these guards reproduced it in test_camera_invocation.
        try:
            locked = bool(self._active_occasion_locked())
        except Exception:
            locked = False
        try:
            closed = bool((getattr(self.fsm, "in_session_state", None) or {}).get("closed_at_turn"))
        except Exception:
            closed = False
        if declined or spent or locked or closed:
            cleaned = cut_camera_invite(cleaned)
            logger.info(
                "[CAMERA] invite suppressed | declined=%s already_invited=%s locked=%s closed=%s",
                declined,
                spent,
                locked,
                closed,
            )
            self.state.record_camera_event("invite_suppressed")
            # SPEND IT ANYWAY when the ask survived. `cut_camera_invite` deliberately
            # returns the text unchanged when the invite IS the whole turn — silence
            # is worse than a suppressed-but-spoken invite, the same rule the repeat
            # question and restatement passes follow. But a spoken invite is a spoken
            # invite: if it went out, it has to count, or a whole-turn ask becomes an
            # infinite budget.
            if not invoked:
                self.state.camera_invited_this_session = True
            return cleaned

        self.state.camera_invited_this_session = True
        if invoked:
            self.state.camera_invoked = True
            self.state.record_camera_event("invoked")
            logger.info("[CAMERA] Eura invoked the camera this turn")
        else:
            # She asked to see and no camera will open — an ask into a void. Logged, NOT
            # rescued: opening the camera off a regex here would mask the miss rate we
            # are trying to drive down. It still spends the budget (see J4 above).
            logger.warning("[CAMERA_MISS] asked to look but emitted no marker: %s", cleaned[:120])
        return cleaned

    def _note_canned_turn(self, where: str, exc: Exception | None) -> None:
        """R1 — record that THIS turn shipped a canned apology rather than an answer.

        NOTHING DISTINGUISHED ONE FROM A REAL TURN. All eight `format_error_response("api_error")`
        sites return `{"response": str, "data": None}` -- the same shape a good coaching turn
        returns -- and `turn_record.note(controller_error=...)` was written only in `hume.py`, on
        the two arms where the exception escapes to the CLM. The six controller-side sites return
        NORMALLY, so they left no trace in the turn record at all and a 13% error rate was
        invisible to every instrument that reads it.

        `where` names the site rather than the exception class, because two sites can raise the
        same class for unrelated reasons and the question the log has to answer is which path
        shipped the apology.

        Never raises: telemetry does not get to cost a turn that has already failed once.
        """
        try:
            from services.observability import turn_record

            # W0.3 -- THE STRING NAMES THE SITE; THESE NAME THE CAUSE.
            #
            # `controller_error` answers "which path shipped the apology", which is what R1 needed
            # and is not what the turn-1 concentration needs: 8 of 142 runs shipped the hiccup and
            # 5 were on turn 1, and the round could not say why for ANY of them, so cold-pool and
            # prompt-cache-miss stayed hypotheses nobody could test. Split into fields rather than
            # appended to the string so the harness can group by them without parsing prose.
            #
            # EVERY VALUE IS ALREADY IN SCOPE OR ALREADY CAPTURED. Nothing here starts a timer or
            # makes a call -- this runs on a turn that has already failed, and the one rule is that
            # telemetry must not cost it a second time.
            # THE MODEL LEG IS ALREADY ON THE RECORD -- `record_llm_call` writes `payload.llm`
            # with latency_ms, cache_read, cache_write and input_tok. Read it rather than
            # re-capturing: a second copy is a second thing to drift, and `LAST_CALL_CAPTURE`
            # does NOT carry latency_ms or input_tok, so sourcing them there would have shipped
            # two fields that are null on every turn — which reads as "no model call" and means
            # "never measured". That distinction is the whole point of this workstream.
            _rec = turn_record.current()
            _llm = (getattr(_rec, "payload", None) or {}).get("llm") if _rec is not None else None
            _fields = dict(
                # R1's original field, unchanged in shape and meaning: which path shipped the
                # apology. The structured fields below are additions, not a replacement — the
                # DB queries that read this string keep working.
                controller_error=(f"{where}: {type(exc).__name__}: {exc}"[:500] if exc is not None else where),
                controller_error_site=where,
                controller_error_type=(type(exc).__name__ if exc is not None else None),
                controller_error_intent=(where.split(":", 1)[1] if ":" in where else None),
                # DID THE MODEL LEG RUN AT ALL. The single most useful split the turn-1 probe has
                # to make, and it is invisible today: a canned turn with no `llm` on the record
                # failed BEFORE the model (context assembly, classification, an import), and one
                # with `llm` present failed after it. Cold-pool and prompt-cache-miss are only
                # testable once those two populations are separable.
                controller_error_reached_model=bool(_llm),
                controller_error_model_ms=(_llm or {}).get("latency_ms"),
                controller_error_cache_read=(_llm or {}).get("cache_read"),
                controller_error_cache_write=(_llm or {}).get("cache_write"),
                controller_error_finish=(_llm or {}).get("finish_reason"),
            )
            # Set FIRST, before the turn-record note: the rewrite chain reads these on this same
            # turn, and it must not depend on telemetry succeeding (Round 2, P10).
            self._last_canned_turn = dict(_fields)
            self._fixed_line_this_turn = True
            turn_record.note(**_fields)
            # AND ON THE INSTANCE, BECAUSE THE TURN RECORD IS NOT OPEN ON EVERY PATH.
            #
            # `begin_turn` is called in exactly two places — `hume.py` (prod voice) and
            # `visual_qa_service`. The MCP door opens none, and the MCP door is what the ENTIRE
            # coaching sweep runs on. So `turn_record.note` has been a silent no-op for every
            # harness cell since R1: the instrument was written, wired to a sink the harness does
            # not have, and read as "no errors recorded" ever since. Measured directly — a forced
            # handler exception through `send_message` reaches `_note_canned_turn` with
            # `turn_record.current()` returning None.
            #
            # The instance field does not depend on the observability stack being armed, so
            # attribution now survives on both doors. Prod keeps the turn-record note; it works
            # there and it is what the DB queries read. (Assigned above, before the note.)
            # AND ON THE SESSION, for the aggregate. `_last_canned_turn` answers "why did
            # THIS turn ship an apology"; `canned_turns` answers "how often does this user
            # get one", which is the reliability question and needs a denominator that
            # outlives the turn. Flushed to `session_activity` by the per-turn upsert.
            self.state.note_quality("canned_turns")
        except Exception:  # pragma: no cover — telemetry never gates coaching
            pass

    async def process_user_request(
        self, user_input: str, return_full_result: bool = False, cv_context: dict | None = None
    ) -> str:
        """
        Main entry point for all text-based user requests.
        Handles single or multiple intents in one request.

        Args:
            user_input: What the user said (from voice STT, text chat, etc.)
            return_full_result: If True, returns dict with 'response' and 'data' keys
            cv_context: Optional CV pipeline result (from transport layer when camera active)

        Returns:
            Text response for TTS or display (or full dict if return_full_result=True)

        Examples:
            >>> await controller.process_user_request("Create a casual outfit")
            "I'd suggest a grey hoodie with black pants..."

            >>> await controller.process_user_request("Rate this and add to closet")
            "I'd give this a 7/10! And I've saved it to your closet."
        """

        logger.info(f"Processing request: {user_input[:100]}")

        # D1 — BLANK THE REWRITE CAPTURE HERE, not at `begin_rewrite_capture` below.
        #
        # Three paths return from this function BEFORE the rewrite chain: the outcome
        # acknowledgement, the severed clarification response, and the unclear-intent redirect.
        # `begin_rewrite_capture` cannot cover them — it runs at the end of the turn, and it
        # sets captured=True on its second line, so it can only ever describe a turn that DID
        # reach the chain. Nothing set the flag back, so those three turns reported the PREVIOUS
        # turn's resp_raw and stages, which reads in a transcript as the model emitting a
        # verbatim duplicate. It was not repetition; it was a stale read, and the symptom was
        # final-turn-specific because ack, closure and unclear turns cluster at the end.
        reset_rewrite_capture()
        # W0.3 — CLEARED HERE FOR EXACTLY THE REASON ABOVE. The controller is POOLED per
        # (user_id, modality), so an attribution left on the instance would ride onto every later
        # turn and book a good answer as a failed one — the stale-read failure `reset_rewrite_capture`
        # exists for, one field over. Blank at the top of the turn, written only if the turn cans.
        self._last_canned_turn = {}
        # Round 2 (P10) — THIS TURN'S REPLY IS A FIXED LINE (a canned apology or the timeout
        # line), so the cross-turn repeat-question cut must not touch it: prod 2026-09-10, the
        # second timeout in a session lost "Want to try again?" because the first had "asked" it,
        # and the user was left with an apology and nothing to do. Turn-scoped, blanked here.
        self._fixed_line_this_turn = False

        # A2 (Phase F, W1.2) — HAND THE COACHING GATE THIS TURN'S READ.
        #
        # `photo_long_session` T7: vision succeeded at 10188ms naming four garments,
        # `verdict_active` was True, and she said "Let's hear it." The read was in hand and the
        # reply asked him to supply it. The gate that catches this lives in `PersonaClient`
        # beside A1's -- it regenerates rather than editing -- and it needs the artifact to ask
        # its question, because the whole rule is a comparison against what OBSERVATION named.
        #
        # SET ON THE MODULE RATHER THAN THREADED THROUGH EVERY HANDLER SIGNATURE. The
        # alternative is a new parameter on `analyze_with_text_async` and on every call site
        # that reaches it; this matches how `LAST_CALL_CAPTURE` already carries per-turn state
        # into the same module. Cleared in the `finally` at the end of the turn so a stale read
        # can never gate the next one -- the failure that made `reset_rewrite_capture` necessary
        # three lines above.
        try:
            from services.llm.persona_client import set_turn_observation

            set_turn_observation(
                self.state.get_verdict() if hasattr(self.state, "get_verdict") else None,
                user_input,
                probes=int(getattr(self.state, "consecutive_doubt_probes", 0) or 0),
                # B1's SPOKEN half needs the closet to check the claim against (CD board #119).
                # Same reason the verdict is set here rather than threaded through every handler
                # signature: the gate lives in `PersonaClient` and this is the one seam every
                # turn crosses.
                owns=_owns_for_gate(self),
            )
        except Exception:  # noqa: BLE001 — a gate must never cost the turn
            logger.debug("A2: turn observation unavailable", exc_info=True)

        # Per-turn, never sticky: "did Eura ask to look on THIS turn". Cleared here so a previous
        # turn's invocation can't re-open the camera on a turn she said nothing about it.
        self.state.camera_invoked = False

        # Did her LAST ask actually produce a camera? A boolean can't answer that — it's a temporal
        # question — so we ask the trail. This is the check that would have caught the routing bug on
        # day one: she invoked, the message went to a socketless session, the screen stayed black,
        # and camera_invoked=True sat there looking perfectly healthy.
        if self.state.last_invoke_landed() is False:
            logger.warning(
                "[CAMERA_UNLANDED] Eura asked to look and no camera ever appeared — trail=%s",
                [e.get("kind") for e in self.state.camera_events[-6:]],
            )

        # 2026-05-26: [PIPELINE] per-turn metrics. Populated across stages (intent
        # here; knowledge_entries/enrichment_injected by the coaching-prompt
        # callees via the dict threaded through _build_coaching_context) and
        # emitted as the stage=summary line in the finally block. Reset each turn.
        self._pipeline_metrics = {
            "intent": None,
            "knowledge_entries": None,
            "knowledge_entry_ids": [],
            "brands_detected": [],
            "enrichment_available": False,
            "enrichment_injected": False,
        }
        # Clear the coaching client's last-call latency so the summary reports
        # THIS turn's call, not a stale value carried from a previous turn.
        for _c in (self._persona_llm, self._coaching_read_llm):
            if _c is not None:
                _c.last_call_ms = None

        # A6 (Phase E) — ADVANCE THE TARGET SUBJECT ON EVERY TURN, WHATEVER IT ROUTES TO.
        #
        # F9 has not moved in two rounds and this is the mechanism. `last_garment_subject` had
        # exactly one writer, inside `compose_follow_up_rule`, whose only callers are the two
        # follow-up injections in `selection_handlers` -- so the subject was never advanced on
        # any turn that routed elsewhere: every rate_outfit, analyze_outfit, fashion_question
        # and shop_for_item turn. `photo_then_topic_change` T2 asks how a BLAZER should fit and
        # classifies as a fashion_question, so it never reached the writer; T3 asks "and what
        # about sleeve length", inherits an empty string, and she answers about SHIRT sleeves.
        #
        # STILL ONE WRITER, moved up rather than copied: the composer calls the same function.
        # It is idempotent, which is what makes calling it twice on one turn safe -- see
        # `advance_target_subject`.
        #
        # Here rather than inside the classifier because the subject is a property of the
        # CONVERSATION, not of the intent, and putting it after routing is what created the
        # hole. Wrapped: continuity must never cost a turn.
        try:
            from prompts.reasoner_advisor import advance_target_subject

            advance_target_subject(user_input, self.state)
        except Exception:  # noqa: BLE001 — continuity must never cost the turn
            logger.debug("[TARGET] subject advance skipped", exc_info=True)

        # Check for duplicate request (within 5 seconds). This runs BEFORE
        # the consultation capture/gate so that network retransmits of the
        # same turn don't (a) get captured as the consultation response,
        # locking out the user's real answer; or (b) re-fire the gate.
        if self.state.is_duplicate_request(user_input, window_seconds=5):
            logger.info("Duplicate request detected, using cached response")
            last_interaction = self.state.get_last_interaction()
            if last_interaction:
                return last_interaction["mira"]

        # Phase A §2.6 — first-session consultation gate + capture. Runs on
        # non-duplicate turns only; a retransmitted "hi" must not claim the
        # capture slot ahead of the user's real three-word reply.
        self._capture_consultation_response_if_pending(user_input)
        # Resolve first BECAUSE the gate below early-returns once it has fired: on turn
        # 2 onward it never reaches the probe, so leaving the memo to the gate would
        # leave the coaching prompt blind for every turn after the first — the exact
        # gap this is here to close. Memoized, so this is one DB read per session.
        await self._resolve_first_session()
        await self._maybe_offer_consultation()

        # Check for session timeout (15 min inactivity)
        if self.state.is_session_expired(timeout_minutes=15):
            logger.info("Session expired, clearing temporary state")
            self.state.clear_temporary_state()
            # Don't clear conversation history - keep context.
            # End the session through the one session-end path — it claims the
            # boundary (ENDED) itself and is a no-op if already claimed. This
            # entry point is non-blocking, so the turn continues immediately
            # while the drain/distil/identity stages run behind it.
            self.on_session_end()

        # Update activity timestamp
        self.state.touch()

        # Budget capture (board #8): parse a stated budget from EVERY turn — not just shop
        # turns — and persist it session-scoped, so a budget mentioned on a coaching turn
        # ("I can spend 100 to 150, what jacket?") still caps a later "find me some". The
        # shop handler reads self.state.shop_budget_max; the WRITE lives here. None on a
        # non-budget utterance leaves any earlier value intact. One regex, no I/O. Placed
        # after the expiry-clear above so it isn't wiped, and before intent routing.
        _parsed_budget = _parse_shop_budget(user_input)
        if _parsed_budget is not None:
            self.state.shop_budget_max = _parsed_budget

        # Check for outcome signal BEFORE flow timeout
        # (flow timeout resets current_flow to IDLE, which would lose context)
        if self.state.awaiting_outcome:
            self.state.awaiting_outcome_turns += 1

            if self.state.awaiting_outcome_turns > 3:
                # Window expired — clear silently
                self.state.awaiting_outcome = False
                self.state.awaiting_outcome_outfit_id = None
            else:
                outcome = self._check_outcome_signal(user_input)
                if outcome:
                    self.state.awaiting_outcome = False
                    self.state.last_outcome = outcome  # Track for taste observation triggers (1.22)
                    if self.state.awaiting_outcome_outfit_id:
                        await self._log_voice_outcome(
                            self.state.awaiting_outcome_outfit_id, outcome, user_input=user_input
                        )
                    response = self._format_outcome_acknowledgement(outcome)
                    self.state.add_to_history(user_input, response, ["outcome_signal"])
                    if return_full_result:
                        return {"response": response, "data": {"outcome": outcome}}
                    return response

        # Check for flow timeout (5 min) - reset to IDLE if expired
        flow_was_expired = False
        expired_flow = None
        if self.state.is_flow_expired(timeout_minutes=5):
            expired_flow = self.state.current_flow
            logger.info(f"Flow {expired_flow.value} expired, resetting to IDLE")
            self.state.clear_flow()
            flow_was_expired = True
            # Reset FSM to IDLE when conversation flow expires
            if self.fsm and self.fsm.state != EuraState.ENDED:
                self.fsm.transition(EuraState.IDLE)

        _req_perf_start = time.monotonic()
        try:
            async with async_timeout.timeout(90):
                # 0. Tier 2 episodic recall — if the turn references a past
                # session ("that interview outfit", "last time"), fire a
                # pgvector lookup in parallel so retrieved memories are
                # available by the time the handler needs them. The helper
                # sets self._tier2_recalls for the current turn.
                self._tier2_recalls = []
                self._tier2_attempted = False
                tier2_task = asyncio.create_task(self._retrieve_tier2_if_triggered(user_input))

                # Tavily live-search enrichment — fire in parallel with intent
                # classification so article snippets are ready by the time the
                # coaching prompt is built. Self-gates (no-op when unconfigured /
                # not an entity query) and never raises. Awaited in
                # _build_coaching_context; cancelled on early-return paths that
                # never build a coaching prompt (see _drop_enrichment_task).
                self._sourced_context = None
                self._enrichment_fired_at = time.monotonic()
                # 2026-05-27: Fix 10 — detect upfront so we know the entity type
                # before firing; lets us pick the right budget at await time
                # (brand → 6s, trend/celebrity → 4s). detect is pure-regex/fast,
                # so the double-run vs. inside fire_web_enrichment is negligible.
                _trig = detect_enrichment_trigger(user_input)
                self._enrichment_type = _trig[0] if _trig else None
                if _trig and _trig[0] == "brand" and len(_trig) > 1:
                    self._pipeline_metrics["brands_detected"] = [str(_trig[1])]
                self._enrichment_task = asyncio.create_task(fire_web_enrichment(user_input))

                # 1. Classify intents (pass flow context for better understanding)
                _t_intent = time.monotonic()  # 2026-05-26: [PIPELINE] Stage 3 timing
                with PerfTimer("intent_classification", user_id=self.user_id):
                    # Build a flat in-session snapshot for the classifier that
                    # includes fsm.occasion (stored on the FSM top-level, not
                    # inside in_session_state) as session_occasion so routing
                    # rules can reference it uniformly.
                    iss_snapshot = None
                    if self.fsm:
                        iss_snapshot = dict(self.fsm.in_session_state)
                        if self.fsm.occasion:
                            iss_snapshot["session_occasion"] = self.fsm.occasion

                    # Board commerce R2 P4 (bridge-aware classifier): expose the
                    # pending-shop state so the regex fast-path can route a bridge
                    # follow-up ("what did you find?") to a narration-compatible
                    # intent instead of letting the LLM pick shop_for_item, which
                    # would fire a NEW search and cancel the live one (latest-wins).
                    if getattr(self, "_pending_shop", None) is not None:
                        if iss_snapshot is None:
                            iss_snapshot = {}
                        iss_snapshot["shop_search_pending"] = True

                    # Board Problem 6 (proactive-offer confirm): expose the pending-offer state
                    # (set on self.state by _maybe_arm_shop_offer) so the classifier fast-path can
                    # force a bare "yeah" to general_chat — where the interception fires the search —
                    # even when an active SEARCH flow or fashion context would otherwise send it to
                    # the LLM as fashion_question.
                    if getattr(self.state, "shop_pending_item", None) and getattr(
                        self.state, "shop_pending_offered", False
                    ):
                        if iss_snapshot is None:
                            iss_snapshot = {}
                        iss_snapshot["shop_pending_item"] = self.state.shop_pending_item
                        iss_snapshot["shop_pending_offered"] = True

                    # Board Problem 7 (purchase facilitation): expose that products were just shown
                    # so the classifier fast-path can force a purchase-intent utterance ("how do I
                    # buy it", "where can I get that") to general_chat instead of firing a NEW
                    # search — the shop_for_item regex would otherwise re-search a product the user
                    # already has on screen. Gated on the stash so a bare "how do I buy a jacket"
                    # with nothing shown stays a normal shop request.
                    if getattr(self.state, "last_shop_products", None):
                        if iss_snapshot is None:
                            iss_snapshot = {}
                        iss_snapshot["products_shown"] = True

                    # Board id 8 P5 (answering the question she just asked): the shop handler
                    # deflected last turn with "what are you hunting for?", so a short reply is
                    # the ANSWER — not a coaching turn, which is what the LLM makes of a bare
                    # "Just tops". CONSUMED HERE, not by the handler: one turn is the whole life
                    # of this flag, and reading it without clearing it would let a stale question
                    # capture an unrelated utterance three turns later.
                    if getattr(self.state, "shop_awaiting_item", False):
                        if iss_snapshot is None:
                            iss_snapshot = {}
                        iss_snapshot["shop_awaiting_item"] = True
                        self.state.shop_awaiting_item = False

                    if getattr(self.state, "pending_create_outfit_request", None):
                        if iss_snapshot is None:
                            iss_snapshot = {}
                        iss_snapshot["create_outfit_pending"] = True

                    # A6 — ITEM EXTRACTION RIDES WITH INTENT CLASSIFICATION.
                    #
                    # Both read only the user's utterance, so they are independent and
                    # the wall-clock cost is the SLOWER of the two, not the sum:
                    # classification ~1,060ms, extraction ~685ms. The extraction is
                    # free in wall-clock terms, which is the only reason it can sit on
                    # the hot path at all — and it has to sit there, because five
                    # gates read item state on THIS turn (floor_tradeoff firing on the
                    # acceptance, below_floor arming the endorsement detector,
                    # occasion_locked, the purchase gate, the recap). A turn late means
                    # she endorses the cargos and corrects herself afterwards.
                    #
                    # `return_exceptions=True`: a failed extraction must never take the
                    # turn down with it. `None` from the extractor means "fall back",
                    # and `_observe_user_item_state` runs the deterministic path.
                    # THE TURN NUMBER IS A COUNTER, NOT A LIST LENGTH. `add_to_history`
                    # trims `conversation_history` to the last 5, so this read 1, 2, 3, 4,
                    # 5, 5, 5, 5 ... and every consumer downstream of it silently stopped
                    # advancing on the fifth turn. `_log_raw_session_turn` hit this first
                    # (:3710) and shipped the same fix; the state ledger carries turn
                    # indices and some packs run to eight, so the remaining four sites are
                    # corrected here rather than one at a time as each defect surfaces.
                    #
                    # `+ 1` because `turns_elapsed` increments inside `add_to_history`, at
                    # the END of the turn (`session_state.py:1010`). Every stamp site runs
                    # before that call, including on all four early-return paths, which
                    # return before reaching any of them. So during turn N this reads N-1.
                    #
                    # READ WITH `getattr`, AND THAT IS NOT DEFENSIVE PROGRAMMING FOR ITS OWN
                    # SAKE. `len(self.state.conversation_history or [])` could not raise; a bare
                    # `self.state.turns_elapsed` can, on any state object that does not carry the
                    # field. Both `_observe_*_item_state` swallow exceptions by design ("the item
                    # pass must never cost the turn"), so an AttributeError there does not surface
                    # -- it SILENTLY DISABLES ITEM-STATE OBSERVATION ENTIRELY, and `fsm.occasion`
                    # simply stays None. Caught by `test_item_state_wiring`, whose test double
                    # carries only the two fields those methods used to touch, and it is the same
                    # failure family this round exists to fix: something read what it should not
                    # and a live mechanism went quiet with nothing raised.
                    #
                    # DO NOT ADD A SECOND COUNTER. See the note at `session_state.py:370`
                    # from the last person who did before finding `turns_elapsed`.
                    _turn_no = getattr(self.state, "turns_elapsed", 0) + 1

                    # TIME THE TWO LEGS SEPARATELY. The PerfTimer above wraps the whole
                    # gather, so `intent_ms` has ALWAYS included extraction — which is
                    # why the 2026-08-25 audit's 2.6-3.6s outliers first read as "slow
                    # classifier" when they were an event loop frozen underneath it, and
                    # why a greeting's 847ms looked like classification of the word
                    # "hey". One number over two independent calls cannot be read.
                    # Wrapped here rather than inside the callees so the gather still
                    # owns the concurrency and neither leg learns it is being measured.
                    _leg_ms: dict[str, float] = {}

                    async def _timed(name, coro):
                        _t = time.monotonic()
                        try:
                            return await coro
                        finally:
                            _leg_ms[name] = (time.monotonic() - _t) * 1000

                    intents, _extracted = await asyncio.gather(
                        _timed(
                            "intent",
                            classify_intents(
                                user_input=user_input,
                                conversation_history=self.state.conversation_history,
                                pending_clarification=self.state.pending_clarification,
                                current_flow=self.state.current_flow.value,  # NEW: Pass flow state
                                fsm_state=self.fsm.state.value if self.fsm else None,
                                camera_active=self.camera_active,
                                in_session_state=iss_snapshot,
                                # W1 — a frame landed THIS turn. Distinct from `camera_active`,
                                # which is a mode; this is the evidence the deictic seams key on.
                                frame_seen=bool(getattr(self.state, "frame_seen_this_turn", False)),
                            ),
                        ),
                        _timed(
                            "extract",
                            # BOUNDED. "Free in wall-clock" holds only while extraction is the
                            # faster leg; it has no floor of its own. On 2026-08-27 an OpenAI
                            # retry made this leg 20,970ms on a two-word voice turn ("Ja.") whose
                            # classification had already finished in 446ms — the gather waits for
                            # the slower leg, so the user sat in silence for 21 seconds. The cap
                            # is well above every healthy observed value (~550-2,950ms) so a normal
                            # turn never notices it. On timeout asyncio.wait_for cancels the call
                            # and the TimeoutError lands in the return_exceptions=True gather,
                            # which is already read as None -> _observe_user_item_state runs the
                            # deterministic path. Item state degrades; the turn still ships.
                            asyncio.wait_for(
                                _extract_items(
                                    user_input,
                                    turn=_turn_no,
                                    occasion=(self.fsm.occasion if self.fsm else None),
                                ),
                                timeout=_EXTRACT_TIMEOUT_SEC,
                            ),
                        ),
                        return_exceptions=True,
                    )
                    if isinstance(intents, BaseException):
                        raise intents
                    if isinstance(_extracted, BaseException):
                        # Never fatal — item state falls back to the deterministic
                        # _observe_user_item_state path below. Logged loudly for the
                        # timeout case because that one cost the turn real seconds.
                        logger.warning(
                            f"[PIPELINE] stage=extract | status="
                            f"{'timeout' if isinstance(_extracted, asyncio.TimeoutError) else 'error'} | "
                            f"session={self.state.session_id} | after_ms={_leg_ms.get('extract', 0):.0f} | "
                            f"detail={_extracted!r}"
                        )
                    self._extracted_items = None if isinstance(_extracted, BaseException) else _extracted

                # 2026-05-27: Fix 2 — multi-intent → single-intent resolve.
                # When the classifier returns multiple intents (e.g.
                # ['small_talk', 'fashion_question']), prefer the fashion-
                # relevant one and reorder so it sits at intents[0]. This makes
                # the FSM transition, flow-recovery, handler loop, and pipeline
                # log all see the primary at index 0 — no downstream changes
                # required. The full `intents` list stays intact so taste/memory
                # extraction and the [PIPELINE] log still see count=N.
                if intents and len(intents) > 1:
                    _original_intents = [i["intent"] for i in intents]
                    intents, _reason = _resolve_primary_intent(intents, frame_stale=self.state.is_frame_stale())
                    if _reason:
                        logger.info(
                            f"[PIPELINE] stage=multi_intent_resolve | session={self.state.session_id} | "
                            f"original={_original_intents} | selected={intents[0]['intent']} | "
                            f"reason={_reason}"
                        )

                # Pass 5C routing fix — a casual turn (general_chat / small_talk)
                # while the FSM is already in a coaching state otherwise routes to
                # _handle_general_chat (max_tokens=50, "one sentence, acknowledge"),
                # which SUPPRESSES the injected 5C accessory/camera beat even though
                # it's in the system prompt, and drops the FSM to IDLE below. Remap
                # to fashion_question → the coaching handler (max_tokens=250, room
                # for the beat) AND keeps the coaching state (fashion_question is in
                # INTENT_STATE_MAP, so the transition below won't IDLE). Skip clean
                # closes (greeting/goodbye/thanks) so "thanks, see you" stays clean.
                # Board Problem 6: a shop-offer confirm was force-routed to general_chat so the
                # bare-confirm interception fires the search — it must NOT be remapped back to
                # fashion_question here (that would re-break the loop). The FSM is in a coaching
                # state after a gap offer, so without this guard the remap would always fire.
                _is_offer_confirm = bool(intents and intents[0].get("params", {}).get("shop_offer_confirm"))
                # Board Problem 7: a purchase-intent turn was force-routed to general_chat so it
                # DOESN'T fire a new search and the commerce_purchase section drives the reply. It
                # must not be remapped back to fashion_question here — after a shop turn the FSM is
                # in a coaching state, so without this exemption the remap would always fire and
                # pull the turn into the coaching handler instead.
                _is_purchase = bool(intents and intents[0].get("params", {}).get("product_purchase_intent"))
                # CD6 — THE THIRD FORCE-ROUTED PARAM, and the wave is what found it. CD6 routes a
                # closure to general_chat at the fast path and it WORKED: `regex_fast_path ->
                # general_chat` on T5 of all three on-arm `interrupts` runs. Then this remap put
                # it straight back to fashion_question, into the coaching handler, which is what
                # re-opens the jacket question -- so the treatment arm scored identically to the
                # control on the routing half.
                #
                # `_is_clean_close` was supposed to spare it and cannot: it is a thanks/goodbye
                # vocabulary, and measured here it reads "thanks, appreciate it" True but
                # "ok good. that works" and "that's both of them" FALSE. That is the Pass 2.3 gap
                # one level down -- the same endorsement shape W6 widened `_CLOSURE_RE` for.
                #
                # Exempted exactly like the two above, which are force-routed to general_chat for
                # their own reasons and carry their own param for this. A turn the classifier has
                # positively identified as a close must not be pulled back into coaching.
                _is_closure = bool(intents and intents[0].get("params", {}).get("closure_signal"))
                if (
                    self.fsm
                    and intents
                    and not _is_offer_confirm
                    and not _is_purchase
                    and not _is_closure
                    and _should_keep_in_coaching(intents[0]["intent"], self.fsm.state, user_input)
                ):
                    logger.info(
                        f"[PIPELINE] stage=coaching_route_keep | session={self.state.session_id} | "
                        f"from={intents[0]['intent']} | to=fashion_question | fsm={self.fsm.state.value}"
                    )
                    intents[0]["intent"] = "fashion_question"

                # A3 — HAS THE USER FINISHED? Recorded once, on the first closure
                # signal, and read for the rest of the session. Two things consume it:
                # the coaching prompt's `conversation_closed` section (no new pieces, no
                # questions, one short send-off) and defuse_premature_closure, which
                # must stop defusing a farewell the user has earned. Without the second
                # she is structurally unable to say goodbye — the closure-pack run of
                # 2026-08-22 answered five consecutive closes with "That's the base."
                #
                # A regex, not a model call. The closure turn should be the fastest in
                # the session (I6), and it under-fires by design: a missed close leaves
                # today's behaviour, a wrong one cuts a live conversation short.
                # A11 — an accessory refusal is STICKY for the session. has_accessory_term
                # reads it as coverage, which is true but decays: it lives in the 5-turn
                # recent-conversation window, so the ask returns once the refusal scrolls
                # out. "No watch, no jewellery" should settle it permanently.
                # A10 — A SPOKEN CAMERA REFUSAL IS STICKY. `camera_declined` was set in
                # exactly one place before this: a UI event the phone reports. Nothing
                # read the user's words, so "nah im not turning the camera on" left the
                # flag False and she invited again two turns later.
                if declines_camera(user_input) and not getattr(self.state, "camera_declined", False):
                    self.state.camera_declined = True
                    try:
                        self.state.record_camera_event("declined")
                    except Exception:
                        pass
                    logger.info(f"[CAMERA] spoken decline | session={self.state.session_id}")

                # E3 — A STATED RESTRAINT OUTLIVES THE QUESTION THAT IGNORES IT. Sticky
                # for the session, like the accessory refusal: "I don't like replacing
                # stuff that still works" is a standing disposition, and a
                # shopping-SHAPED question two turns later does not repeal it.
                if (
                    self.fsm is not None
                    and states_purchase_restraint(user_input)
                    and not self.fsm.in_session_state.get("purchase_restraint")
                ):
                    self.fsm.in_session_state["purchase_restraint"] = True
                    logger.info(f"[PIPELINE] stage=purchase_restraint | session={self.state.session_id}")

                if self.fsm is not None and has_accessory_rejection(user_input):
                    if not self.fsm.in_session_state.get("accessory_rejected"):
                        self.fsm.in_session_state["accessory_rejected"] = True
                        logger.info(f"[PIPELINE] stage=accessory_rejected | session={self.state.session_id}")

                if self.fsm is not None and is_closure_signal(user_input):
                    iss = self.fsm.in_session_state
                    if not iss.get("closed_at_turn"):
                        iss["closed_at_turn"] = getattr(self.state, "turns_elapsed", 0) + 1  # see `_turn_no`
                        logger.info(
                            f"[PIPELINE] stage=closure_detected | session={self.state.session_id} | "
                            f"turn={iss['closed_at_turn']}"
                        )

                # E2 — A LOCK IS NOT A CLOSE, AND IT STOPS NEW CONTENT ALL THE SAME
                # (calibration round, 2026-08-25).
                #
                # Measured on `endgame_combined`, three turns after the transport repair
                # made it visible:
                #
                #   T3  USER: ...can we lock that in as the final version?
                #       EURA: Locked. Navy chinos, white knit, brown Chelsea boots.
                #   T4  USER: yeah
                #       EURA: A watch or a simple chain would finish it nicely. That
                #             neckline's a bit bare for a wine bar. You wear either?
                #
                # She locked it and then reopened it with an accessory, a rationale and
                # a question. `0bb140be` verbatim in kind.
                #
                # SEPARATE FROM `closed_at_turn` BECAUSE THEY MEAN DIFFERENT THINGS. A
                # close ends the conversation and earns a farewell; a lock settles the
                # OUTFIT while the conversation may still be alive — he can lock the fit
                # and then ask about grooming, and `conversation_closed` would wrongly
                # send him away. What a lock forbids is NEW CONTENT on the outfit: no
                # garments, no accessories, no purchases, no camera invites. Recap or
                # answer what he asks.
                #
                # STICKY, like the close. Once settled it stays settled unless he
                # reopens it himself, and he reopens it by asking for something.
                if self.fsm is not None and is_lock_signal(user_input):
                    iss = self.fsm.in_session_state
                    if not iss.get("locked_at_turn"):
                        iss["locked_at_turn"] = getattr(self.state, "turns_elapsed", 0) + 1  # see `_turn_no`
                        # S1 -- SNAPSHOT WHAT IS LOCKED, AS SHE SAID IT. `ItemState` cannot do
                        # this: `_phrase_key` is colour:subtype:family with material dropped ON
                        # PURPOSE, so "brown suede loafers" and "brown leather loafers" key
                        # identically -- the exact pair the defect turns on. The ledger keeps
                        # the phrase; the key is kept only so the garment can be found again.
                        if s_on(S1_LOCK_CONTRACT):
                            try:
                                _led = _ledger.load(iss)
                                # `eura_proposed_last_turn` is already the garments she put on
                                # the table, extracted by the same pass that stamps ItemState --
                                # so a lock records what SHE proposed rather than a second
                                # reading of her sentence. One extractor, not two.
                                _proposed = iss.get("eura_proposed_last_turn") or []
                                _phrases = [
                                    (str(ph), _items._phrase_key(str(ph))) for ph in _proposed if str(ph).strip()
                                ]
                                if _phrases:
                                    _ledger.lock(
                                        _led,
                                        _phrases,
                                        self.fsm.occasion,
                                        getattr(self.state, "turns_elapsed", 0) + 1,
                                    )
                                    _ledger.save(iss, _led)
                            except Exception:  # a ledger write must never cost the turn
                                pass
                        logger.info(
                            f"[PIPELINE] stage=lock_detected | session={self.state.session_id} | "
                            f"turn={iss['locked_at_turn']}"
                        )

                # A6 — FOLD THIS UTTERANCE INTO PER-ITEM STATE, before the prompt is
                # built, so the answer she gives this turn is the one her state supports.
                # Ownership, acceptance and purchase need are three axes; conflating them
                # is what put "grab the polo" in a turn about a polo he owns.
                #
                # A7 — and the same pass advances the occasion registry: a steer ("let's
                # do the dinner first") re-focuses, and a lock-in marks THAT occasion
                # locked rather than the session.
                self._observe_user_item_state(
                    user_input,
                    classified_occasion=(intents[0].get("params") or {}).get("occasion") if intents else None,
                )

                # Board R4 P2 — promote an attribute-swap follow-up back to a shop search. Runs
                # AFTER coaching_route_keep so it can also rescue a turn that block just remapped to
                # fashion_question (fashion_question is in _SHOP_PROMOTE_ELIGIBLE). Fires only when a
                # prior shop query exists AND the utterance carries a genuine swap frame — so
                # "do they have that in leather?" enters the shop handler (where
                # _maybe_adjust_prior_query rebuilds from last_shop_query) while "is leather worth
                # it?" stays coaching. Exempt the offer-confirm / purchase turns already special-cased.
                if (
                    intents
                    and not _is_offer_confirm
                    and not _is_purchase
                    and intents[0]["intent"] in _SHOP_PROMOTE_ELIGIBLE
                    and getattr(self.state, "last_shop_query", None)
                    and _is_shop_adjustment(user_input)
                ):
                    logger.info(
                        f"[PIPELINE] stage=adjustment_promote | session={self.state.session_id} | "
                        f"from={intents[0]['intent']} | to=shop_for_item | prior={self.state.last_shop_query!r}"
                    )
                    intents[0]["intent"] = "shop_for_item"

                # A photo-based shopping request can legitimately classify as two intents:
                # `suggest_improvements` (because it references the user's outfit) and
                # `find_complementary` (because it asks for related pieces). Explicit search
                # language is the deciding action. Promote only when the current photo has a
                # matching held read, so an ungrounded "find this vibe" still asks for context.
                if intents and _should_promote_photo_shop(
                    intents[0]["intent"],
                    user_input,
                    self._query_from_held_read(),
                ):
                    logger.info(
                        f"[PIPELINE] stage=photo_shop_promote | session={self.state.session_id} | "
                        f"from={intents[0]['intent']} | to=shop_for_item"
                    )
                    intents[0]["intent"] = "shop_for_item"

                # Board Problem 6 — one-turn TTL for a proactive offer. If an offer was live
                # coming into this turn (snapshot) but the user did NOT confirm it this turn, clear
                # it now so a later unrelated "yeah" can't fire a stale search. A fresh offer armed
                # by THIS turn's handler isn't pending at snapshot time, so it survives; the confirm
                # path is exempt so _handle_general_chat can still read + consume the pending item.
                if (
                    isinstance(iss_snapshot, dict)
                    and iss_snapshot.get("shop_pending_offered")
                    and not _is_offer_confirm
                ):
                    self.state.shop_pending_item = None
                    self.state.shop_pending_offered = False
                    # SOCIAL MODE — a live offer that was answered with a plain "no" is the user
                    # saying stop, and it is the one moment this branch can tell a refusal from a
                    # change of subject: the offer WAS on the table and they did not take it.
                    #
                    # Prod 2026-08-31: "I love you" -> "Love you too, now let's find you some
                    # shorts"; "No." -> shorts again; it took a third turn to land. The
                    # proactive-offer mandate renders on every coaching turn and nothing anywhere
                    # suppressed it.
                    if _is_offer_decline(user_input):
                        self.state.social_cooldown_turns = _SOCIAL_COOLDOWN_TURNS
                        logger.info(
                            f"[PIPELINE] stage=social_mode | session={self.state.session_id} | "
                            f"reason=offer_declined | turns={_SOCIAL_COOLDOWN_TURNS}"
                        )

                # 2026-05-26: [PIPELINE] Stage 3 — classified intent + latency.
                # The fast-path vs LLM method is logged inside classify_intents
                # (stage=intent_classify). This line adds session/user/latency.
                #
                # 2026-08-25: latency_ms is the GATHER — the wall-clock the turn waited,
                # i.e. the slower leg. classify_ms and extract_ms split it. Keep reading
                # latency_ms for "what did this stage cost the user"; read the other two
                # when that number moves and you need to know which call moved it.
                self._pipeline_metrics["intent"] = intents[0]["intent"] if intents else "unclear"
                # The primary intent's params ride along so `_knowledge_intent` can see the
                # classifier's shop intercepts (`shop_offer_confirm`, `bridge_followup`) at
                # prompt-assembly time — by then `intents` is long out of scope, and re-deriving
                # the intercept from the utterance would be a second, drifting implementation.
                self._pipeline_metrics["params"] = (intents[0].get("params") or {}) if intents else {}
                self._pipeline_metrics["intent_total_ms"] = round((time.monotonic() - _t_intent) * 1000, 1)
                self._pipeline_metrics["classify_ms"] = round(_leg_ms.get("intent", 0.0), 1)
                self._pipeline_metrics["extract_ms"] = round(_leg_ms.get("extract", 0.0), 1)

                # SOCIAL MODE — the other trigger. A social turn arms the cooldown; every other
                # turn spends one off it. Placed here rather than in a handler because the stance
                # is a property of the CONVERSATION, not of whichever handler happens to run —
                # the same reason `advance_target_subject` was moved out of routing.
                _social_reason = ""
                if _is_social_bid(user_input):
                    _social_reason = "social_bid"
                elif self._pipeline_metrics["intent"] in _SOCIAL_INTENTS:
                    _social_reason = "social_intent"
                if _social_reason:
                    if self.state.social_cooldown_turns < _SOCIAL_COOLDOWN_TURNS:
                        logger.info(
                            f"[PIPELINE] stage=social_mode | session={self.state.session_id} | "
                            f"reason={_social_reason} | intent={self._pipeline_metrics['intent']} | "
                            f"turns={_SOCIAL_COOLDOWN_TURNS}"
                        )
                    self.state.social_cooldown_turns = _SOCIAL_COOLDOWN_TURNS
                elif self.state.social_cooldown_turns > 0:
                    self.state.social_cooldown_turns -= 1

                _fmt_leg = lambda k: f"{_leg_ms[k]:.0f}" if k in _leg_ms else "na"  # noqa: E731
                logger.info(
                    f"[PIPELINE] stage=intent | session={self.state.session_id} | user={self.user_id} | "
                    f"intent={self._pipeline_metrics['intent']} | count={len(intents) if intents else 0} | "
                    f"latency_ms={(time.monotonic() - _t_intent) * 1000:.0f} | "
                    f"classify_ms={_fmt_leg('intent')} | extract_ms={_fmt_leg('extract')}"
                )

                # 2026-05-27: Fix 2 — flow recovery. A VAD-truncated utterance can be
                # misclassified into a rating-family intent, setting flow=RATING; with
                # no exit path the classifier stays biased toward outfit/closet actions
                # for the rest of the session. Reset to IDLE as soon as a non-rating
                # intent arrives while flow is RATING.
                _primary_intent = intents[0]["intent"] if intents else "unclear"
                # THINKING ACK — fired HERE, and the position is the whole feature.
                #
                # A coaching turn is ~5.2s median and ~94% of it is model time, so there is no
                # engineering fix left (streaming is blocked both ways; see ack_transport). This
                # covers the wait instead of shortening it. Firing at classification puts a sound
                # on the phone at ~1s against an answer at ~5s; firing anywhere after the coaching
                # call would arrive with the answer and cover nothing.
                #
                # Fire-and-forget and HELD in _pending_bg_tasks — asyncio keeps only a weak
                # reference to a bare create_task, which this file already learned. The gate
                # (substantive intent, not the session's first turn) lives in ack_transport;
                # nothing about it is decided here.
                from controller.ack_transport import fire_ack  # function-local, like shop_transport

                _ack_task = fire_ack(
                    getattr(self, "_ack_deliver", None),
                    _primary_intent,
                    prior_substantive_turn=_history_has_substantive_intent(
                        getattr(self.state, "conversation_history", None)
                    ),
                    log_tag=self.state.session_id,
                )
                if _ack_task is not None:
                    self._pending_bg_tasks.append(_ack_task)
                if self.state.current_flow.value == "rating" and _primary_intent not in _RATING_FLOW_INTENTS:
                    self.state.clear_flow()
                    logger.info(
                        f"[PIPELINE] stage=flow_transition | session={self.state.session_id} | "
                        f"from=rating | to=idle | trigger={_primary_intent}"
                    )

                # FSM state transition based on primary intent
                if self.fsm and intents and intents[0]["intent"] not in ("clarification_response", "unclear"):
                    target_state = INTENT_STATE_MAP.get(intents[0]["intent"])
                    if target_state:
                        self.fsm.transition(target_state)
                    elif self.fsm.state not in (EuraState.IDLE, EuraState.ENDED):
                        # Unmapped intent (general_chat, add_to_closet, etc.) while in
                        # a coaching state — return to IDLE so the prompt doesn't report
                        # a stale state like BUILDING_OUTFIT during casual conversation.
                        self.fsm.transition(EuraState.IDLE)

                # === THE CAMERA-STATE LINE, WHERE ROUTING BEGINS (Phase G, wave 1) ===
                #
                # MOVED HERE FROM `_execute_handler`, AND THE MOVE IS THE FIX. I put it at
                # dispatch because that is where the handler map is, and the wave said the
                # handler map is not where every turn goes: `unclear` returns at the branch
                # BELOW THIS ONE, before dispatch is ever reached, and so does
                # `clarification_response`.
                #
                # MEASURED, on `photo_two_question_compare` across the wave. The scope telemetry
                # printed THREE lines in a FIVE-turn run — T2, T3, T4 — and T1 and T5 are both
                # `unclear`. T1 IS THE TURN THE STATE WAS BUILT FOR, and `ONE_OF_TWO` fired in
                # ZERO of 33 runs because of it. `8ffabed3` T2, "can you not see it", is also
                # `unclear`, so this path carries A1 instances too.
                #
                # That is the THIRD time this round I have put code in a path the target turn does
                # not take, and the second time inside the fix for the first. The defect was never
                # "the handlers do not call the repair" — it is that THE PHOTO IS INVISIBLE TO
                # ROUTING, so the check belongs where routing begins, not one layer inside it.
                #
                # ORDERED BEFORE the unclear branch and AFTER nothing, so every route is covered.
                _camera_line = await self._camera_state_line(intents, user_input)
                if _camera_line:
                    self._drop_enrichment_task()
                    _camera_line = self._take_camera_marker(_camera_line)
                    self.state.add_to_history(user_input, _camera_line, ["camera_state"])
                    if return_full_result:
                        return {"response": _camera_line, "data": None}
                    return _camera_line

                # Phase 0: clarification_response was the bridge into outfit generation,
                # which is no longer routed. A stale `pending_clarification` on a
                # session that pre-dated the deploy could otherwise reach
                # `_handle_outfit_generation` and produce an outfit. Fall through
                # to unclear so the user gets the fashion-aware redirect instead.
                if intents and intents[0]["intent"] == "clarification_response":
                    logger.warning(
                        "Phase 0: clarification_response severed — falling through to unclear "
                        "(stale pending_clarification on session)"
                    )
                    _note_clarification_hijack()  # J7 defect 2 — see its docstring
                    self.state.pending_clarification = None
                    self._drop_enrichment_task()  # never awaited on this early-return path
                    response = await self._handle_unclear_request({}, user_input, {})
                    # Log under "unclear" — the user-visible behavior is now an
                    # unclear/redirect response, and downstream signal extraction
                    # should not treat this as a clarification flow.
                    response["response"] = self._take_camera_marker(response["response"])
                    self.state.add_to_history(user_input, response["response"], ["unclear"])
                    if return_full_result:
                        return response
                    return response["response"]

                # Handle unclear requests
                if not intents or intents[0]["intent"] == "unclear":
                    self._drop_enrichment_task()  # never awaited on this early-return path
                    response = await self._handle_unclear_request({}, user_input, {})
                    response["response"] = self._take_camera_marker(response["response"])
                    self.state.add_to_history(user_input, response["response"], ["unclear"])
                    return response["response"]

                # 2. Execute handlers in priority order
                # Store cv_context for _build_coaching_context to pick up
                self._current_cv_context = cv_context
                responses = []
                execution_context = {
                    "camera_active": self.camera_active,
                    "fsm_state": self.fsm.state.value if self.fsm else "idle",
                    "cv_context": cv_context,
                }  # Pass data between handlers

                # Wait for the Tier 2 recall (fired at step 0) so coaching
                # context can surface retrieved memories to the handlers.
                # Bounded timeout — we'd rather produce a response without
                # the memory than block the whole turn on a slow DB query.
                try:
                    self._tier2_recalls = await asyncio.wait_for(tier2_task, timeout=2.0)
                except (asyncio.TimeoutError, Exception) as e:
                    logger.warning(f"Tier 2 retrieval dropped: {e}")
                    self._tier2_recalls = []

                # Board #20 Phase 2: if a backgrounded shop search is ready AND this turn's
                # intent is narration-compatible, narrate the products instead of running
                # the normal handler (the user is awaiting what they asked for). Returns
                # None to fall through to the normal handler (in-flight / deferred intent /
                # stale). Runs AFTER classification, so intent/latency stay populated.
                _primary_intent = intents[0]["intent"] if intents else None
                _shop_narration = await self._narrate_pending_shop(user_input, _primary_intent)
                if _shop_narration is not None:
                    responses.append(_shop_narration)

                # 2026-05-27: Fix 2 — single-handler routing. Multi-intent
                # combiner is dead (3 LLM calls / 7-8s for zero quality gain).
                # `intents` is already reordered above with the fashion-priority
                # primary at index 0; iterate `intents[:1]` so only the primary
                # runs. FSM transition + flow recovery already use intents[0]
                # and stay correct without changes.
                # === A READ IS IN FLIGHT: BRIDGE BEFORE DISPATCH (Phase F, W3.4) ===
                #
                # PLACED HERE AND NOT IN A HANDLER, AND THAT IS THE CORRECTION. I first put this
                # in `_rate_or_analyze_outfit`, fired it, and it never ran: `photo_flat_garment`
                # T1 classifies as `check_compatibility`, so it never reaches that handler at
                # all. Third time this round I have put code in a path the target turn does not
                # take -- the fork pack twice, and this. A read-in-flight turn is defined by the
                # FRAME, not by which intent the classifier picked, so the guard belongs where
                # every turn passes.
                #
                # The state: a frame is in hand and no read for THAT frame has come back
                # (`_evidence_is_pending`, written in Phase E for exactly this). She cannot say
                # anything true about the look yet, and three runs of `photo_flat_garment` show
                # what she does instead -- asks him what he is holding, while the read that
                # would have told her lands ~10s later.
                #
                # SCOPED TO THE INTENTS THAT DEPEND ON SEEING IT. A shop turn or a knowledge
                # question does not need the read and must not be bridged; bridging everything
                # would put a holding line in front of turns that were already answerable.
                #
                # TEXT IS EXCLUDED: it waits for the fork by design (#488) and reports the
                # failure when it does not come back.
                # HE ANSWERED THE QUESTION THE REPAIR ASKED, SO THE BRIDGE HAS NO STANDING.
                # `9af7b3d3` and `a8bc6027` both took "it's a navy blazer and grey trousers" and
                # answered "One sec, looking at this now" -- THIS bridge, promising a read that had
                # already failed at 57ms and was never coming. Seven instances across the wave.
                # Board #49: user_supplied outranks. A complete textual fallback is the fallback
                # working, and bridging over it is the one move that wastes it.
                from controller.coaching_keywords import supplied_the_outfit

                # THE FIRST NATURAL QUESTION AFTER A PHOTO SHARE IS ONE COMPLETE TURN. The normal
                # live-camera contract below can return a holding line, but a captured/library photo
                # has already been explicitly handed over. Join the prewarm that frame arrival
                # started and let the regular handler answer about that exact image now.
                #
                # `_await_text_verdict` is transport-independent despite its historical name: it
                # joins `_reasoner_run_task`, records a failed read as look state, and returns only
                # when a verdict for THIS frame is available. Reusing it here keeps the two photo
                # doors on one definition of "finished looking" instead of promoting the faster,
                # speculative prod score into a second source of truth.
                _fresh_photo_question = (
                    self.modality != "text"
                    and intents
                    and intents[0].get("intent") in _READ_DEPENDENT_INTENTS
                    and self._evidence_is_pending()
                    and self.state.frame_seen_this_turn
                )
                if _fresh_photo_question:
                    logger.info("[PHOTO_HANDOFF] fresh voice photo — waiting for the definitive read on this turn")
                    _photo_read_ready = await self._await_text_verdict(
                        None,
                        user_input,
                        self.state.context.get("weather", "mild"),
                    )
                    if not _photo_read_ready:
                        # The third FORK_READ_FAILED_LINE site, and the third that never
                        # reported itself. He handed over a photo and got an apology; that
                        # is a canned turn whatever door it came through.
                        self._note_canned_turn("fork:voice_photo", None)
                        responses.append({"response": FORK_READ_FAILED_LINE, "data": None})
                        intents = []

                _pending_read = (
                    self.modality != "text"
                    and intents
                    and intents[0].get("intent") in _READ_DEPENDENT_INTENTS
                    and self._evidence_is_pending()
                    and not supplied_the_outfit(user_input)
                )
                if _pending_read:
                    logger.info(
                        "[A2] read in flight on intent=%s — bridging rather than answering blind",
                        intents[0].get("intent"),
                    )
                    _occ, _user_gave_occ = self._resolve_occasion({}, default="")
                    _bridge = await self._camera_partial_read_warm(
                        user_input, _occ if _user_gave_occ else "", analysis_mode=False
                    )
                    responses.append(_bridge)
                    intents = []

                for intent_data in intents[:1] if _shop_narration is None else []:
                    try:
                        with PerfTimer("handler_execution", user_id=self.user_id, intent=intent_data["intent"]):
                            result = await self._execute_handler(
                                intent=intent_data["intent"],
                                params=intent_data.get("params", {}),
                                user_input=user_input,
                                context=execution_context,
                            )

                        responses.append(result)
                        execution_context[intent_data["intent"]] = result
                        # Update FSM in-session state from handler results + intent params
                        self._update_fsm_from_handler_result(
                            intent_data["intent"], result, intent_data.get("params", {})
                        )

                    except Exception as e:
                        # R1 — `exc_info` ADDED. This is the site that produces the documented
                        # F-021 class and it logged the message and the intent and no frame, so
                        # the one canned string a user actually hears could not be traced from
                        # prod logs at all. Every other emission site in the handlers already
                        # logs with a traceback; this one, the most common, did not.
                        logger.error(
                            f"Handler failed for {intent_data['intent']}: {type(e).__name__}: {e}",
                            exc_info=True,
                        )
                        self._note_canned_turn(f"handler:{intent_data['intent']}", e)
                        error_response = {"response": format_error_response("api_error"), "data": None}
                        responses.append(error_response)

                # 3. Single-handler routing — combiner call path severed.
                # The response_combiner module is kept on disk (potential future
                # use) but `combine_responses` is no longer reachable from this
                # code path. `responses` always has len == 1 after Fix 2.
                # R1 — THE SILENT BRANCH. `responses` is empty when an intent list was cleared and
                # nothing appended, and this shipped a canned apology with NO log line of any kind:
                # invisible in prod, invisible in the turn record, and shaped exactly like a real
                # answer at the API boundary. It is the only one of the eight emission sites that
                # left no trace at all.
                if not responses:
                    logger.error(
                        "No handler produced a response — shipping api_error. "
                        f"intents={[i.get('intent') for i in (intents or [])]}"
                    )
                    self._note_canned_turn("empty_responses", None)
                final_response = responses[0]["response"] if responses else format_error_response("api_error")

                # D4 -- COUNT THE PROBES. Written here rather than in the gate because the gate
                # sees one turn and this is a property of the sequence: `d171d8f3` probed on T2,
                # T4 and T6 with a coaching turn in between each, which is exactly what the
                # existing repeat-ask cut cannot see. Reset on any turn that calls something, so
                # "consecutive" means what it says.
                #
                # AFTER the gate, not before: this counts what actually SHIPS, so a turn the gate
                # already re-rolled into a verdict correctly resets the count instead of arming
                # the next turn against a line the user never heard.
                # COUNTED OVER DOUBT TURNS, NOT OVER ALL TURNS, and the local fire is what
                # taught this. My first version incremented on any bare probe and reset on any
                # other turn -- so on `doubt_dense_fit` it never fired: he says he is unsure (T4,
                # probe), then ASKS ABOUT THE SHIRT (T5, a verdict, counter reset), then says he
                # is unsure again (T6, probe, counted as the first). Two bare probes on two doubt
                # turns and the arm stayed dark, which is the same blind spot the repeat-ask cut
                # has and the reason this item exists.
                #
                # A turn where he changes the subject is not evidence she answered his doubt. So
                # the counter only moves on turns where he expresses doubt, and is untouched
                # otherwise -- "consecutive" means consecutive DOUBT turns.
                try:
                    from controller.coaching_keywords import expresses_doubt, is_a_bare_probe

                    if expresses_doubt(user_input):
                        self.state.consecutive_doubt_probes = (
                            int(getattr(self.state, "consecutive_doubt_probes", 0) or 0) + 1
                            if is_a_bare_probe(final_response)
                            else 0
                        )
                except Exception:  # noqa: BLE001 — a counter must never cost the turn
                    logger.debug("D4: probe count unavailable", exc_info=True)

                # 3b. Post-processing: rewrite assertive phrasing on
                # conversational-only wardrobe items ("your navy blazer" →
                # "that navy blazer you mentioned"). Phase A validation cycle
                # showed the coaching LLM reliably violates the source-tier
                # hedging rule when building outfits from conversational
                # items, even after prompt iteration. The rewriter is a
                # pure-function safety net — O(items × response_length) per
                # turn, no LLM or DB calls. Only rewrites items that are
                # conversational-only in the Tier 1 wardrobe. Closet items
                # (visually confirmed) are left alone.
                # 3b-0. Open the rewrite capture for this turn. Every stage below records
                # into it (before / after / patterns fired / whether the validity floor
                # rejected the result), and eura_mcp.diagnostics reads it into the harness
                # transcript. Opening it HERE rather than lazily in the first stage is what
                # makes a turn that never reached the rewriter read as captured=False
                # instead of silently replaying the previous turn's stages.
                _user_closed = bool(self.fsm is not None and (self.fsm.in_session_state or {}).get("closed_at_turn"))
                _outfit_locked = bool(self.fsm is not None and (self.fsm.in_session_state or {}).get("locked_at_turn"))

                begin_rewrite_capture(final_response)

                # WHICH DOOR IS THIS TURN GOING OUT OF. Resolved once, here, and threaded into
                # every `preserve_meaning` below — the guard's brand and price costs are stated as
                # "he cannot SEE it", which is only true of a listener. On the text door the
                # client is rendering product cards with the brand and the price on them, and
                # reverting a rewrite to protect them costs the rewrite and buys nothing (prod
                # 2026-09-01 logged exactly that, on a turn with five cards on screen).
                #
                # A LOCAL rather than `self.modality` inline: several tests drive the chain on a
                # controller built without `__init__`, and one long expression per call site made
                # the formatter split all ten calls across lines, which broke the source-level
                # ordering invariant in test_ask_invariant.
                _mod = _mod_of(self)

                # 3b-0b. THE TRUNCATION GUARD — first, because every stage below assumes
                # it is reading finished sentences. The workwear run shipped "...tell me
                # what is missing or worn out and we" to a user: the 150-token ceiling cut
                # the clause, `_guard` attributed the malformation to the model (correctly)
                # and then shipped it, and nothing in the chain trimmed it. Deletes a
                # severed trailing fragment back to the last complete sentence; never
                # empties a turn. See trim_incomplete_tail.
                _before = final_response
                final_response = trim_incomplete_tail(final_response)
                final_response = _rw.protect_the_ask(_before, final_response, "trim_incomplete_tail")
                final_response = _rw.preserve_meaning(_before, final_response, "trim_incomplete_tail", _mod)
                final_response = _rw.preserve_consistency(_before, final_response, "trim_incomplete_tail", user_input)
                final_response = _rw.preserve_no_self_collision(_before, final_response, "trim_incomplete_tail")
                _rw.note_stage("trim_incomplete_tail", _before, final_response)

                _before = final_response
                final_response = rewrite_assertive_conversational(
                    final_response,
                    (self._tier1_memory or {}).get("wardrobe_knowledge", []),
                )
                final_response = _rw.protect_the_ask(_before, final_response, "rewrite_assertive_conversational")
                final_response = _rw.preserve_meaning(_before, final_response, "rewrite_assertive_conversational", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "rewrite_assertive_conversational", user_input
                )
                final_response = _rw.preserve_no_self_collision(
                    _before, final_response, "rewrite_assertive_conversational"
                )
                _rw.note_stage("rewrite_assertive_conversational", _before, final_response)

                # 3b-ii. Pass 5A — deterministic phrase-tic scrub. Prompt-level bans
                # don't hold on Haiku (4 A/B iterations); excise the "without trying"
                # family / "that's the move", swap "intentional"->"put-together", and
                # log (never cut) predicate tics. Pure function; never raises.
                _before = final_response
                final_response = scrub_phrase_tics(final_response)
                final_response = _rw.protect_the_ask(_before, final_response, "scrub_phrase_tics")
                final_response = _rw.preserve_meaning(_before, final_response, "scrub_phrase_tics", _mod)
                final_response = _rw.preserve_consistency(_before, final_response, "scrub_phrase_tics", user_input)
                final_response = _rw.preserve_no_self_collision(_before, final_response, "scrub_phrase_tics")
                _rw.note_stage("scrub_phrase_tics", _before, final_response)

                # 3b-ii-a. W5 — SPOKEN SELF-CORRECTIONS ("..., wait, no.", "Wait, those are
                # yours"). Two live instances, both passing every gate, and both read as a
                # malfunction on TTS: there is no prosody to mark the correction, so the listener
                # hears her contradict herself with no way to tell which half stands.
                #
                # ORDERED HERE, IMMEDIATELY AFTER THE TIC SCRUB AND BEFORE THE EM-DASH PASS, on
                # purpose. It is the same kind of operation (excise a span, repair the
                # punctuation) so it shares that stage's neighbourhood; and it must run BEFORE
                # `reduce_em_dash_density`, because that stage converts a dash into a sentence
                # boundary and "Hang on, no — the denim" would then be two sentences with the
                # marker stranded as its own clause.
                #
                # DEFAULT ON, kill switch EURA_SELF_INTERRUPTION_SCRUB=0. The one flag in this
                # round that ships armed: a default-off fix for a TTS defect on the night
                # TestFlight ships is a fix nobody gets.
                _before = final_response
                final_response = _rw.scrub_self_interruption(final_response)
                final_response = _rw.protect_the_ask(_before, final_response, "scrub_self_interruption")
                final_response = _rw.preserve_meaning(_before, final_response, "scrub_self_interruption", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "scrub_self_interruption", user_input
                )
                final_response = _rw.preserve_no_self_collision(_before, final_response, "scrub_self_interruption")
                _rw.note_stage("scrub_self_interruption", _before, final_response)

                # 3b-ii-b. Pass 15.2 (Phase 1) — em-dash density detect+log. Runs after
                # scrub so it measures the final text. Phase 2 em-dash→period replacement
                # creates sentence boundaries — it must run BEFORE defuse_premature_closure
                # so premature-closure detection sees the final sentence structure. Phase 1
                # only logs, so ordering is harmless today; the position is set for Phase 2.
                _before = final_response
                final_response = reduce_em_dash_density(final_response)
                final_response = _rw.protect_the_ask(_before, final_response, "reduce_em_dash_density")
                final_response = _rw.preserve_meaning(_before, final_response, "reduce_em_dash_density", _mod)
                final_response = _rw.preserve_consistency(_before, final_response, "reduce_em_dash_density", user_input)
                final_response = _rw.preserve_no_self_collision(_before, final_response, "reduce_em_dash_density")
                _rw.note_stage("reduce_em_dash_density", _before, final_response)

                # 3b-iii. Pass 5C.3 — defuse premature closure. Post-gen enforcement
                # of the 5A.2-tail rule: when Eura says "you're set" before accessories
                # or a camera look are covered, swap to "that's the base" so the
                # 5C.1/5C.2 injections can drive the next turn. Gated inside the
                # function on prior Eura turns + camera state. Pure; never raises.
                _before = final_response
                final_response = defuse_premature_closure(
                    final_response,
                    [h.get("mira", "") for h in (self.state.conversation_history or [])],
                    camera_active=self.camera_active,
                    user_closed=_user_closed,
                    # V2 — a lock earns a goodbye exactly as a close does. Without this
                    # the stage swapped "Have fun tonight." for "That's the base." on six
                    # of six locked runs, manufacturing the very defect V2 names.
                    outfit_locked=_outfit_locked,
                )
                final_response = _rw.protect_the_ask(_before, final_response, "defuse_premature_closure")
                final_response = _rw.preserve_meaning(_before, final_response, "defuse_premature_closure", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "defuse_premature_closure", user_input
                )
                final_response = _rw.preserve_no_self_collision(_before, final_response, "defuse_premature_closure")
                _rw.note_stage("defuse_premature_closure", _before, final_response)

                # Round 2 (W10) — a floor room with an ARGUABLE garment in play (dark jeans at a
                # funeral) may not be called exactly right. Disarmed unless both hold, so a
                # compliant floor outfit keeps its praise. See repair_floor_superlative.
                _before = final_response
                final_response = _rw.repair_floor_superlative(
                    final_response,
                    code_dependent=self._floor_arguable_in_play(),
                    prior_eura_turns=[h.get("mira", "") for h in (self.state.conversation_history or [])],
                )
                final_response = _rw.protect_the_ask(_before, final_response, "repair_floor_superlative")
                final_response = _rw.preserve_meaning(_before, final_response, "repair_floor_superlative", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "repair_floor_superlative", user_input
                )
                final_response = _rw.preserve_no_self_collision(_before, final_response, "repair_floor_superlative")
                _rw.note_stage("repair_floor_superlative", _before, final_response)

                # A3 — one send-off per conversation. The prompt asks for it; this makes
                # it hold. She closed at T4 and sent him off again at T6 and T7 in the
                # 2026-08-22 closure run, near-identically enough that the verbatim
                # repetition check could not see it either.
                _before = final_response
                final_response = suppress_repeat_farewell(
                    final_response,
                    [h.get("mira", "") for h in (self.state.conversation_history or [])],
                    user_closed=_user_closed,
                )
                final_response = _rw.protect_the_ask(_before, final_response, "suppress_repeat_farewell")
                final_response = _rw.preserve_meaning(_before, final_response, "suppress_repeat_farewell", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "suppress_repeat_farewell", user_input
                )
                final_response = _rw.preserve_no_self_collision(_before, final_response, "suppress_repeat_farewell")
                _rw.note_stage("suppress_repeat_farewell", _before, final_response)

                # J5 — the same send-off, verbatim, as the WHOLE of a later turn. The stage above
                # cannot reach these: it needs `user_closed`, which was False on every one of
                # them, and it caps rotation at 24 characters, which "Take care of yourself
                # Saturday." (31, ten instances, all bereavement) exceeds. Measured over 632 runs:
                # 49 whole-response verbatim repeats, and the send-offs are 20 of them.
                _before = final_response
                final_response = _rw.suppress_repeat_sendoff(
                    final_response,
                    [h.get("mira", "") for h in (self.state.conversation_history or [])],
                )
                final_response = _rw.protect_the_ask(_before, final_response, "suppress_repeat_sendoff")
                final_response = _rw.preserve_meaning(_before, final_response, "suppress_repeat_sendoff", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "suppress_repeat_sendoff", user_input
                )
                final_response = _rw.preserve_no_self_collision(_before, final_response, "suppress_repeat_sendoff")
                _rw.note_stage("suppress_repeat_sendoff", _before, final_response)

                # CD3 / #197 item 3 -- the same send-off MOVE, sentence-level and variant-tolerant.
                # J5 above cannot reach either measured shape: it needs the WHOLE response to be
                # byte-identical to a whole prior turn, so `lock_repeated`'s "That's it. Have fun
                # tonight." was never a candidate, and `bereavement`'s "Take care Saturday." is a
                # variant of "Take care of yourself Saturday." rather than a repeat of it.
                #
                # Runs AFTER J5 so the two are independently bisectable, and takes `user_closed`
                # because #197 splits on it: while he is still talking a repeated send-off is
                # DROPPED, and once he has closed it is ROTATED within the register.
                _before = final_response
                final_response = _rw.suppress_repeat_sendoff_cd3(
                    final_response,
                    [h.get("mira", "") for h in (self.state.conversation_history or [])],
                    user_closed=_user_closed,
                    occasion=(self.fsm.occasion if self.fsm else None),
                )
                final_response = _rw.protect_the_ask(_before, final_response, "suppress_repeat_sendoff_cd3")
                final_response = _rw.preserve_meaning(_before, final_response, "suppress_repeat_sendoff_cd3", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "suppress_repeat_sendoff_cd3", user_input
                )
                final_response = _rw.preserve_no_self_collision(_before, final_response, "suppress_repeat_sendoff_cd3")
                _rw.note_stage("suppress_repeat_sendoff_cd3", _before, final_response)

                # A12/6c — the same question, twice. The prompt's BACKOFF RULE ("one
                # ask, one rephrase max") did not hold it: the rejection pack asks
                # "What shoes are you working with?" on T3 and again on T4. This is
                # the deterministic pass rating_handlers.py:290-307 concluded was the
                # only thing that would, after three prose attempts at the same shape.
                # Round 2 (P10) — a FIXED LINE (canned apology / timeout line) keeps its recovery
                # question even when an earlier fixed line already asked it. Turn-scoped flag.
                if not getattr(self, "_fixed_line_this_turn", False):
                    _before = final_response
                    final_response = suppress_repeat_question(
                        final_response,
                        [h.get("mira", "") for h in (self.state.conversation_history or [])],
                    )
                    final_response = _rw.protect_the_ask(_before, final_response, "suppress_repeat_question")
                    # CD5 — THE SECOND GUARD THAT WAS REVERTING THIS STAGE. Cutting a repeated ask
                    # loses `closing_question` by definition, so `preserve_meaning` put it straight
                    # back on every turn where the repeat WAS the turn's only question -- which is
                    # every turn in `multi_occasion` that asks for the dress code again. The
                    # precedent is already in this file: `suppress_redundant_scoped_question` passes
                    # `allow_loss=("closing_question", "brand")` at line 2581 for exactly this, and
                    # `preserve_meaning`'s own docstring names it as the reason `allow_loss` exists.
                    # A waived loss is still LOGGED, so a waiver firing where it should not is
                    # visible rather than invisible.
                    final_response = _rw.preserve_meaning(
                        _before,
                        final_response,
                        "suppress_repeat_question",
                        _mod,
                        allow_loss=(("closing_question",) if cd_on(CD5_BRAND_TOKEN_GUARD) else ()),
                    )
                    final_response = _rw.preserve_consistency(
                        _before, final_response, "suppress_repeat_question", user_input
                    )
                    final_response = _rw.preserve_no_self_collision(_before, final_response, "suppress_repeat_question")
                    _rw.note_stage("suppress_repeat_question", _before, final_response)

                # GOAL 4 (2026-08-26) — ONE QUESTION PER TURN. The pass above is cross-turn
                # de-duplication and is blind to a turn that asks three fresh questions; there
                # was no per-turn counter anywhere. Runs AFTER it, so a turn whose first
                # question is a repeat has that one cut and the second promoted, rather than
                # keeping the repeat and cutting the fresh one.
                _before = final_response
                final_response = suppress_extra_questions(final_response)
                final_response = _rw.protect_the_ask(_before, final_response, "suppress_extra_questions")
                final_response = _rw.preserve_meaning(_before, final_response, "suppress_extra_questions", _mod)
                final_response = _rw.preserve_consistency(
                    _before, final_response, "suppress_extra_questions", user_input
                )
                final_response = _rw.preserve_no_self_collision(_before, final_response, "suppress_extra_questions")
                _rw.note_stage("suppress_extra_questions", _before, final_response)

                # A12 — the outfit she already gave, recited back on a turn he did not
                # ask for it. Gated on the RECAP ASK rather than on the words: the same
                # sentence is correct on a lock-in, which is what A5 exists to produce.
                _before = final_response
                final_response = suppress_restatement(
                    final_response,
                    [h.get("mira", "") for h in (self.state.conversation_history or [])],
                    recap_requested=asks_for_recap(user_input),
                    # T4 — the user asked something this turn whose answer names the
                    # outfit. Classified from HIS words, not from hers, and computed
                    # here rather than inside the pass so one classification serves
                    # every consumer that needs it.
                    direct_answer=_answer_must_survive(user_input),
                    # P0-1 — a NEW occasion is a new question, and its answer is
                    # allowed to be the same clothes. Without this the item list is
                    # cut as a "restatement" and the turn ships a dangling "that
                    # combo does it", clean on every gate.
                    occasion_changed=self._occasion_changed_this_turn,
                )
                final_response = _rw.protect_the_ask(_before, final_response, "suppress_restatement")
                final_response = _rw.preserve_meaning(_before, final_response, "suppress_restatement", _mod)
                final_response = _rw.preserve_consistency(_before, final_response, "suppress_restatement", user_input)
                final_response = _rw.preserve_no_self_collision(_before, final_response, "suppress_restatement")
                _rw.note_stage("suppress_restatement", _before, final_response)

                # RULING A (board #133) — SCOPING BUYS THE RIGHT TO ANSWER, NOT A SECOND
                # CHANCE TO ASK. Three measured prompt passes closed the unscoped-verdict
                # half (0 of 9, from 6 of 6) and left the trailing ask flat at 2 of 9, with
                # the failing line near-verbatim the NOT example that banned it. RUNS LAST OF
                # THE QUESTION STAGES, AFTER THE WHOLE REWRITE CHAIN (family 23), so the
                # question it judges is the one that would have shipped.
                #
                # `preserve_meaning` is passed `allow_loss=("closing_question",)` here and
                # NOWHERE ELSE: that field refuses any stage that drops a turn's final "?",
                # which is precisely this stage's job, so without the waiver it would revert
                # every fire and ship as a no-op. `protect_the_ask` is NOT relaxed — the
                # camera invite is ONE_OF_TWO's approved repair — and the stage declines to
                # cut an ask on its own account as well.
                _before = final_response
                final_response = suppress_redundant_scoped_question(
                    final_response,
                    frames_read=getattr(self.state, "camera_frames_seen", None),
                    # Read off the FSM, i.e. off the state that records HE TOLD HER, rather
                    # than off her own sentence.
                    occasion_known=bool(getattr(self.fsm, "occasion", None)),
                )
                final_response = _rw.protect_the_ask(_before, final_response, "suppress_redundant_scoped_question")
                final_response = _rw.preserve_meaning(
                    _before,
                    final_response,
                    "suppress_redundant_scoped_question",
                    # `brand` JOINED THE WAIVER IN THE REBASE, and it is an artifact rather than a
                    # licence. `_brands_in`'s fallback scans capitalised tokens -- deliberately, so
                    # that an em-dash rewrite re-partitioning "the Fashion Nova Tyson Hoodie"
                    # cannot read as a lost brand -- and this stage's entire job is to delete a
                    # sentence that STARTS with a capitalised word ("What's the dress code on the
                    # invite?"). Without it every fire is reverted for losing the brand "What".
                    # Confined to this stage rather than narrowing the scan, because the scan is
                    # load-bearing for a defect that shipped on every branded turn.
                    allow_loss=("closing_question", "brand"),
                )
                final_response = _rw.preserve_consistency(
                    _before, final_response, "suppress_redundant_scoped_question", user_input
                )
                final_response = _rw.preserve_no_self_collision(
                    _before, final_response, "suppress_redundant_scoped_question"
                )
                _rw.note_stage("suppress_redundant_scoped_question", _before, final_response)

                # 3c. A4 density measurement (detection-only). Substantive turns
                # (knowledge/prescription/probe) ran 63-80w in Round 2 against a ≤40w
                # target while relational turns held. Log the overage to size it in
                # production; we don't truncate (an intent-aware token ceiling cuts the
                # rich knowledge turns mid-sentence — verified) or rephrase (risks
                # amputating the probe/close). Enforcement waits on a safe rephrase.
                # 3b-iv. Camera invocation — Eura asked to LOOK. See _take_camera_marker.
                final_response = self._take_camera_marker(final_response)

                # A5 — THE LAST-RESORT FLOOR. If the chain emptied the turn, the voice
                # path hands Hume an empty utterance and the user hears silence, which
                # is worse than anything the chain was removing.
                #
                # The recap is the right floor because it is the one sentence we can
                # always say truthfully: it is made of things HE told us, so it cannot
                # invent a garment, and on the turns where a turn empties (a close, a
                # confirm) it is close to the right answer anyway. Falls through to the
                # generic acknowledgment only when there is nothing settled to recap.
                if not (final_response or "").strip():
                    recap = _items.render_recap(self._item_states(), self.fsm.occasion if self.fsm else None)
                    # F2 — A FLOOR THAT MUST SPEAK SHOULD ASK, NOT APPROVE.
                    #
                    # The generic half of this floor was "You're good." — an unconditional
                    # endorsement, shipped on a turn that emptied. On a turn whose look FAILED
                    # that is the governing defect wearing the error boundary's clothes: a
                    # verdict about an outfit nothing read, produced by the one code path that
                    # exists because everything else has already gone wrong.
                    #
                    # The recap stays first and unchanged: it is made of things HE told us, so
                    # it cannot invent a garment. Only the generic fallback changes, and it
                    # changes to a question, which is the one thing that is true on every turn
                    # that reaches here — we do not know what to say.
                    if recap:
                        final_response = recap
                    else:
                        from controller.look_state import may_claim_outfit as _may_claim
                        from controller.look_state import repair_line as _repair_line

                        _ls = getattr(self.state, "look_state", None)
                        # On a failed look the repair line is the RIGHT floor: it says what
                        # went wrong and carries [LOOK], so the ask is actionable rather than
                        # a generic "say it again" she cannot act on either.
                        final_response = (
                            _repair_line(_ls) if _ls is not None and not _may_claim(_ls) else ""
                            # NO EM DASH. This literal is appended AFTER the rewrite chain has run, so
                            # `reduce_em_dash_density` can never reach it — the one place in the turn
                            # where the ban has to be honoured by hand.
                        ) or "I didn't catch that. Say it again?"
                    logger.warning(
                        f"[PIPELINE] stage=empty_after_rewrite | session={self.state.session_id} | "
                        f"floor={'recap' if recap else 'ask'}"
                    )

                from services.mart.reference_card import reconcile_cards

                # F5 — RE-CHECK THE CARDS AGAINST WHAT SHIPPED. The gates that chose them ran
                # inside the handler, on the model's raw output; every stage above this line
                # could have deleted or re-punctuated the sentence they keyed on. A card for a
                # garment the user never hears named is run 3's puffer card.
                for _resp in responses or []:
                    _d = _resp.get("data")
                    if isinstance(_d, dict) and _d.get("reference_cards"):
                        _kept = reconcile_cards(_d["reference_cards"], final_response)
                        if len(_kept) != len(_d["reference_cards"]):
                            logger.info(
                                "[CARD] dropped %d card(s) whose garment did not survive the rewrite",
                                len(_d["reference_cards"]) - len(_kept),
                            )
                        _d["reference_cards"] = _kept

                # THE VOICE TURN'S CARDS, RESOLVED NOW THAT THE WORDS ARE FINAL. On voice
                # `_maybe_reference_cards` returned [] and left a marker instead of spending two
                # seconds of the response path on database lookups; this is where that debt is
                # paid, behind the answer rather than in front of it. A no-op on text and on any
                # turn with no marker, which is every turn that did not want cards.
                self._schedule_reference_cards(final_response, responses)

                detect_density_overage(final_response, _primary_intent)

                # A12 — did she just say a sentence this conversation already used?
                # Detection only; see the note on detect_self_repetition for why a blind
                # substitution here would be the fourth failed attempt at this problem.
                # A14 — claims about his body or coloring that no state supports. Silent
                # when a color analysis exists; then the claim is grounded and saying it
                # is the point.
                # A9 — calling a below-floor outfit ideal tells the user there is no
                # tradeoff when there is one. Floor occasions only.
                # A9 — `below_floor` additionally arms the PLAIN endorsements ("that
                # works", "you're fine"). Those are only a defect when what is being
                # endorsed is categorically too casual for a room with a code, which
                # is a fact only the item state has: a live funeral run answered
                # "yeah i'm just gonna wear the cargos and the bomber" with "That
                # works for a funeral", and the gate was silent because the model
                # reached for the plainer word.
                detect_unqualified_superlative(
                    final_response,
                    floor_occasion=_occasion_has_floor(self.fsm.occasion if self.fsm else None),
                    below_floor=bool(self._below_floor_accepted()),
                )

                # T3 — a below-floor garment she PROPOSED, with no cost named. Distinct
                # from the superlative gate: that one arms off what the user ACCEPTED,
                # so on a run where he only asks it never arms at all — which is exactly
                # f2549f27's shape, a below-floor proposal on turn one.
                _rw.detect_unqualified_below_floor_proposal(
                    final_response,
                    floor_occasion=_occasion_has_floor(self.fsm.occasion if self.fsm else None),
                )

                # CD finding 3 — she narrated her own memory state. The internal closet
                # is never user-facing, and "wardrobe knowledge" is our word for a table.
                _rw.detect_memory_narration(final_response)

                # C1 — A CURRENCY QUESTION ANSWERED FROM STATIC KNOWLEDGE, AS FACT.
                #
                # THE GATE IS A DISJUNCTION, not an enrichment flag. Measured on the
                # `currency_required` pack: enrichment did NOT fire on "what's jacob
                # elordi wearing these days" because a CURATED ENTRY COVERS it, which is
                # `render_sourced_context_block`'s condition 2 working as designed. The
                # curated entry is static, and the answer shipped as fact.
                #
                # So a run fails only when the query needs currency AND enrichment did
                # not fire AND the answer carries no marker that the claim can move. A
                # bare enrichment flag would turn a Tavily rate-limit into a red batch,
                # and a batch that is red for infra reasons teaches everyone to ignore
                # the colour.
                # ARMS FROM EITHER SIDE (CD live validation 3). The first version armed
                # only off the QUERY, and the probe found the hole from the other side:
                # he asked an ordinary shopping question and she volunteered "cable knits
                # are having a real moment right now". `is_currency_query` was correctly
                # False, so nothing looked at the sentence.
                #
                # And the claim WAS corpus-grounded — the knowledge layer fired a cable-knit
                # entry. Corpus grounding is not currency grounding: the corpus is durable
                # content and "having a moment right now" is a present-tense claim about a
                # moving target. Durable-bold, perishable-hedge.
                # READ THE METRICS THE SAME WAY THE SUMMARY LINE DOES. The first version
                # of this referenced `_m`, which is bound 223 lines BELOW — an
                # UnboundLocalError inside a try/except Exception spanning the whole
                # method, so every currency turn silently discarded its generated response
                # and shipped "Something unexpected happened. Can you try that again?"
                #
                # It passed 8,839 unit tests and three live sweeps. The unit tests never
                # call `process_user_request`, and the sweeps scored it PASS because the
                # harness's `_is_infra_fallback` does not recognise that string — so a
                # broken turn read as a clean one. Caught in self-review by asking where
                # each new local is bound, not by anything that was already running.
                _pm = getattr(self, "_pipeline_metrics", None) or {}
                _currency_turn = _is_currency_query(user_input) or _has_perishable_claim(final_response)
                if (
                    _currency_turn
                    and not _pm.get("enrichment_injected")
                    and not _has_currency_qualification(final_response)
                ):
                    _rw.LAST_REWRITE_CAPTURE.setdefault("unqualified_currency", []).append(final_response.strip()[:160])
                    logger.warning("[UNQUALIFIED_CURRENCY] static answer to a currency question")

                # GOAL 3 (2026-08-26) — A PROMISE ABOUT A FUTURE SHE CANNOT SEE. The one rule
                # in the prompt's `claim_register` section that had no detector, and the prompt's
                # own NOT-exemplar is almost verbatim what shipped: it bans "The construction
                # holds up in a way Uniqlo's outerwear doesn't" and she said "the duck canvas
                # holds up in a way Dickies won't over a full season."
                #
                # DETECT-ONLY, and not out of caution. Cutting the span leaves "The duck
                # canvas." — or "It's." from a copular frame — which trips `orphaned_copula`,
                # and `_guard` then rolls the WHOLE STAGE back: the banned claim ships anyway
                # AND it costs a `validity_fires`, which is a hard gate. Attribution is not
                # repair.
                #
                # She keeps every fashion fact. "Duck canvas is heavier and more
                # abrasion-resistant than standard twill" and "raw denim will bleed onto light
                # shoes for the first few months" pass clean — see `has_durability_promise` for
                # the scope rule and the corpus behind it.
                if _has_durability_promise(final_response):
                    _rw.LAST_REWRITE_CAPTURE.setdefault("durability_promises", []).append(final_response.strip()[:160])
                    logger.warning("[DURABILITY_PROMISE] a falsifiable claim about how it will survive")

                # E2 — SHE REOPENED A SETTLED OUTFIT. Measured on `endgame_combined`,
                # visible only after the transport repair three commits ago:
                #
                #   T3  USER: ...can we lock that in as the final version?
                #       EURA: Locked. Navy chinos, white knit, brown Chelsea boots.
                #   T4  EURA: A watch or a simple chain would finish it nicely. That
                #             neckline's a bit bare for a wine bar. You wear either?
                #
                # Counts an accessory, a purchase or a camera invite on a turn after the
                # lock — including the SIDEWAYS invite, a limitation scoped to her own
                # vantage point ("one thing I can't call from here"), which reads as an
                # opening and evades every invite pattern by having no ask in it.
                #
                # DETECT-ONLY HERE. The repair is the `outfit_locked` prompt section; a
                # rewriter that amputated the tail of a turn would be the exact class of
                # damage response_rewriter's own docstring warns about, and the honest
                # version of the turn is a different sentence rather than a shorter one.
                if _outfit_locked:
                    _rw.detect_reopened_after_lock(final_response)

                detect_personal_attribute_claims(
                    final_response,
                    has_color_analysis=self._has_color_analysis,
                    has_body_facts=self._has_body_facts,
                )
                # HUMAN-1's guard, and it takes NO state flags on purpose. Wiring
                # `camera_frames_seen` takes the body arm above dark on photo turns — seeing him
                # grounds a claim about how a garment sits on his frame, which is the point of
                # the ruling. The licence is one-way: no amount of evidence makes a derogatory
                # claim about his body acceptable, so this one never goes dark beside it.
                _rw.detect_derogatory_body_claims(final_response)
                # S6 -- what got past the prompt. Detect only; the behavioural half is the
                # prompt rule, for the reasons in the detector's own docstring.
                if s_on(S6_SIGHTED_CLAIMS):
                    _rw.detect_unsighted_visual_claims(final_response, getattr(self.state, "camera_frames_seen", None))
                # HUMAN-1's counter, given the reader it needs. The GATE reads
                # `frame_seen_this_turn` because the ruling is turn-scoped; this is the session
                # fact — how many times she has seen him — and without a consumer it would be an
                # incremented attribute nobody reads, which is the exact defect the ruling was
                # fixing. The wave reads it beside the per-turn arm states.
                try:
                    _rw.LAST_REWRITE_CAPTURE["camera_frames_seen"] = int(
                        getattr(self.state, "camera_frames_seen", 0) or 0
                    )
                except Exception:  # noqa: BLE001 — a diagnostic must never cost the turn
                    pass

                # J2 — SHE ENDORSED A ROOM SHE HAS NO FACTS ABOUT. Distinct from the
                # superlative gate above, which measures the WORD she used: this asks
                # whether she had the dress code, the venue, the half of the day or the
                # relationship that DECIDES the floor, and endorsed anyway with neither
                # a question nor a qualification. Context is session-sticky — asked once,
                # answered once, and the gate stays quiet for the rest of the session.
                if self.fsm is not None and _has_occasion_context(user_input):
                    self.fsm.in_session_state["occasion_context_on_file"] = True
                _rw.detect_context_free_endorsement(
                    final_response,
                    floor_occasion=_occasion_has_floor(self.fsm.occasion if self.fsm else None),
                    context_on_file=bool(self.fsm and self.fsm.in_session_state.get("occasion_context_on_file")),
                )

                # J3 — a rationale that is factually wrong about the garment on the
                # table. More damaging than a generic line, because it is confidently
                # specific: run 9d99adfd told him a white oxford had a bare neckline.
                _on_table = list((_items.state_summary(self._item_states()).get("accepted") or [])) or [
                    st.name for st in self._item_states().values()
                ]
                _bad_rationale = _garment_facts.contradicted_rationale(final_response, _on_table)
                # J4 part 2 — and a claim about the outfit's own COLOURS, checked against
                # the outfit rather than against a category fact. Run 0bb140be said
                # "you're not doubling up on blue tones at the top" about a navy oxford,
                # a navy blazer and indigo denim. Factually backwards, and worse than a
                # generic line because the user can see it for himself.
                _bad_rationale += _garment_facts.contradicted_palette(final_response, _on_table)
                # E1.3 — and a claim whose PHYSICS runs backwards, which needs no garment
                # at all. "too thin to layer well under the denim jacket" is wrong about
                # every garment: a thin piece layers MORE easily, not less. On 9fd5d569
                # the false rationale then justified a purchase he did not need.
                _bad_rationale += _garment_facts.contradicted_mechanics(final_response)
                if _bad_rationale:
                    logger.warning("[J3] rationale contradicts the garment: %s", _bad_rationale)
                    _rw.LAST_REWRITE_CAPTURE.setdefault("contradicted_rationale", []).extend(_bad_rationale)

                # J5 — on a bereavement occasion, a pronoun or relationship she was
                # never given is an invented third party, and the gender of a dead
                # relative is not a detail to be wrong about. Run 53b7ecf1 closed
                # "Go give him a good sendoff" with every gate green.
                detect_invented_third_party(
                    final_response,
                    user_input,
                    sensitive=_occasion_is_sensitive(self.fsm.occasion if self.fsm else None),
                    # W3.4 — the same discourse the J6 detectors below already build. This
                    # detector was the one that did not take it, so a plural pronoun whose
                    # garment antecedent was one turn old read as an invented person.
                    # Built here rather than reusing `_history_text` twenty lines down because
                    # that local does not exist yet at this point in the turn.
                    history=" ".join((h.get("user") or "") for h in (self.state.conversation_history or [])),
                )

                # J6 — SAME CLASS, TWO NEW PLACES, AND NEITHER IS BEREAVEMENT-ONLY.
                # a1011cea: he said his PARTNER's parents, she said "her parents".
                # 7c74b6b8: he said NYC in August, she said "Brooklyn casual in fall".
                # Deliberately NOT `detect_invented_third_party` ungated — that
                # detector's own docstring explains why firing on any pronoun everywhere
                # is the cry-wolf failure. These fire only when the user's words left
                # the blank she filled.
                _history_text = " ".join((h.get("user") or "") for h in (self.state.conversation_history or []))
                # 2026-08-27 — SHE FORGOT SHE WAS THE ONE BEING REJECTED. `rejects_taste` T3
                # reproduced "What did she suggest?" on three of three runs, about her OWN
                # recommendation two turns earlier. Ungated on occasion, unlike
                # `invented_third_party` above, because it reads the attributed-advice frame
                # rather than every pronoun — see its docstring for why that distinction is
                # what makes it safe to run everywhere.
                _rw.detect_self_reference_confusion(final_response, user_input, _history_text)
                _rw.detect_assumed_gender(final_response, user_input, _history_text)
                _rw.detect_invented_environment(
                    final_response,
                    user_input,
                    history=_history_text,
                    weather=self.state.context.get("weather"),
                )

                detect_self_repetition(
                    final_response,
                    [h.get("mira", "") for h in (self.state.conversation_history or [])],
                    # T4 — the same act classification the restatement pass reads. An
                    # outfit repeated on a turn whose question asks for it is the answer;
                    # letting this gate fail the run for it would give back with one hand
                    # what T4 took with the other.
                    answer_licensed=_answer_must_survive(user_input),
                )

                # V1 — the same one-word ack as the whole of two CONSECUTIVE turns.
                # Distinct from self-repetition, which deliberately exempts short
                # acks; see the detector's docstring for why that exemption stands.
                _acks = detect_repeated_ack(
                    final_response, [h.get("mira", "") for h in (self.state.conversation_history or [])]
                )
                if _acks:
                    _rw.LAST_REWRITE_CAPTURE.setdefault("repeated_acks", []).extend(_acks)

                # A13 — a user phrase quoted back more than once stops reading as
                # listening and starts reading as a tic. Detection only, like A12: the
                # register itself (implicit anchoring vs explicit callback) is a prompt
                # decision, and a blind substitution here would strip a callback that
                # was doing its job the first time.
                detect_mirroring(
                    final_response,
                    [h.get("user", "") for h in (self.state.conversation_history or [])] + [user_input],
                    [h.get("mira", "") for h in (self.state.conversation_history or [])],
                    # X3 — naming the occasion is required behaviour, not a tic. The A7
                    # completion gate asks for it by name before she closes.
                    occasion=self.fsm.occasion if self.fsm else None,
                )

                # A6 — SHE JUST TOLD HIM TO BUY SOMETHING HE OWNS. The one gate that
                # cannot be written as a text pattern alone: "grab the polo" is only a
                # defect once state says he said "I have a navy polo". Runs after the
                # chain so it measures what actually shipped.
                detect_owned_purchase_claims(final_response, self._item_states())

                # A7 — "go enjoy both of them", with one of the two never assembled.
                # A perfectly good sentence that is wrong only because the registry
                # says so, which is why it takes state as its second argument.
                detect_unassembled_endorsement(
                    final_response,
                    _occasions.unresolved((self.fsm.in_session_state.get("occasions") if self.fsm else []) or []),
                )

                # A6/A7 — fold HER turn into state: what she put on the table (the
                # referent for next turn's "that works") and which occasion she just
                # proposed for.
                self._observe_eura_item_state(final_response)

                # D2 — LAST, AND AFTER THE CHAIN, because the chain is what makes the count real:
                # `reduce_em_dash_density` turns her dashes into full stops, so a turn that is one
                # sentence when generated is two by the time anyone hears it. The re-roll gate
                # runs upstream of all of this and cannot see that; on the first fire it reported
                # sentence_budget 3, regenerated_clean 3, while the harness grader reported
                # format_compliance 0 of 3 on the same three turns.
                #
                # THE RE-ROLL IS STILL TRIED FIRST AND THIS IS THE FALLBACK. A re-roll produces a
                # fresh complete turn and can say the whole thing in one sentence, which beats any
                # cut. It just does not win here: two placements of the constraint, two fires,
                # four fires and four survivals between them.
                #
                # An amputation, which this round otherwise refuses on principle. The difference
                # is what he asked for -- cutting a sentence off a turn he wanted whole destroys
                # the answer; cutting one off a turn where he said "one sentence only" IS the
                # answer. `trim_to_sentence_budget` never leaves him holding a fragment.
                try:
                    from controller.coaching_keywords import (
                        asks_for_n_sentences,
                        trim_to_sentence_budget,
                    )

                    _budget = asks_for_n_sentences(user_input)
                    if _budget:
                        _trimmed = trim_to_sentence_budget(final_response, _budget)
                        if _trimmed != final_response:
                            logger.info(
                                "[D2] trimmed to %d sentence(s) after the re-roll did not: %r",
                                _budget,
                                final_response[:120],
                            )
                            final_response = _rw.protect_the_ask(final_response, _trimmed, "sentence_budget")
                except Exception:  # noqa: BLE001 — a format fix must never cost the answer
                    logger.debug("D2: sentence trim unavailable", exc_info=True)

                # 4. Update conversation history
                intent_names = [i["intent"] for i in intents]
                self.state.add_to_history(user_input, final_response, intent_names)

                # A2 — the read belongs to THIS turn. Cleared here so a stale artifact can never
                # gate the next one, which is the exact failure `reset_rewrite_capture` exists
                # to prevent one function up.
                try:
                    from services.llm.persona_client import clear_turn_observation

                    clear_turn_observation()
                except Exception:  # noqa: BLE001
                    pass

                # 5. Extract taste signals and memories (non-blocking, fire-and-forget)
                # Prune completed tasks to prevent unbounded list growth on long sessions.
                self._pending_bg_tasks = [t for t in self._pending_bg_tasks if not t.done()]
                # Track all fire-and-forget tasks so on_session_end can drain
                # them before distillation reads raw_session_logs. Without
                # this, the final N turns of a session are silently lost from
                # distillation input — preference_facts, life_facts, and
                # taste_signals all under-capture as a result.
                self._pending_bg_tasks.append(
                    asyncio.create_task(
                        self._extract_signals_and_memories(
                            user_input=user_input,
                            response=final_response,
                            intents=intent_names,
                        )
                    )
                )

                # 6. Log raw session turn + extract conversational entries (fire-and-forget)
                self._pending_bg_tasks.append(
                    asyncio.create_task(self._log_raw_session_turn(user_input, final_response))
                )
                try:
                    from services.memory.conversational_entry_service import extract_and_save_entries

                    # A8 (Phase E) — THE SECOND DOOR. A garment named while he is showing her
                    # SOMEONE ELSE is not his.
                    #
                    # This extractor reads `user_input` only, never her reply -- so the vector is
                    # not her describing a stranger's clothes, it is HIM doing it: "I love this
                    # jacket" over a celebrity shot files a jacket he has never owned as a heard
                    # item, and heard items are what she hedges from three sessions later.
                    #
                    # Same permissive default as the image door: `unknown` still writes, because
                    # refusing on an unknown would stop the wardrobe model learning from ordinary
                    # conversation, and that is the failure mode worth avoiding.
                    if self._subject_is_third_party():
                        logger.info("[HEARD] skipped | reason=subject_is_not_the_user")
                        raise _SkipHeardExtraction

                    self._pending_bg_tasks.append(
                        asyncio.create_task(
                            extract_and_save_entries(
                                transcript=user_input,
                                session_id=self.state.session_id,
                                user_id=self.user_id,
                                db=self.db,
                                llm_client=self.llm_client,
                            )
                        )
                    )
                except _SkipHeardExtraction:
                    pass  # A8 — a third party's garments are not his wardrobe
                except (ImportError, ModuleNotFoundError):
                    pass  # Non-fatal if memory services not available

                logger.info(f"Response: {final_response[:100]}...")

                # Return full result with data if requested
                if return_full_result:
                    return {
                        "response": final_response,
                        "data": responses[0].get("data") if len(responses) == 1 else [r.get("data") for r in responses],
                    }

                return final_response

        except TimeoutError:
            logger.error("process_user_request timed out after 90s")
            timeout_msg = "Sorry, I'm having trouble right now — can you try that again?"
            if return_full_result:
                return {"response": timeout_msg, "data": None}
            return timeout_msg
        except Exception as e:
            logger.error(f"Request processing failed: {e}", exc_info=True)
            error_msg = format_error_response("unknown")
            if return_full_result:
                return {"response": error_msg, "data": None}
            return error_msg
        finally:
            # 2026-05-26: [PIPELINE] Stage 9 — single per-turn summary line. Designed
            # to be enough to diagnose most issues from one log search. coaching_latency_ms
            # is read from the coaching client's last call (na when no coaching LLM ran,
            # e.g. a hardcoded greeting); knowledge_entries / enrichment_* come from the
            # metrics dict the coaching-prompt callees wrote into. (Fires for the main
            # coaching path; the duplicate/outcome fast-returns above bypass it by design.)
            # Provider-agnostic name: coaching currently routes to Claude Haiku 4.5
            # (model_router), not Gemini — see the stage=coaching_llm line for provider/model.
            _total_ms = (time.monotonic() - _req_perf_start) * 1000
            _m = getattr(self, "_pipeline_metrics", None) or {}
            _coaching_ms = next(
                (
                    c.last_call_ms
                    for c in (self._persona_llm, self._coaching_read_llm)
                    if c is not None and getattr(c, "last_call_ms", None) is not None
                ),
                None,
            )
            _m["coaching_latency_ms"] = round(_coaching_ms, 1) if _coaching_ms is not None else None
            _m["controller_total_ms"] = round(_total_ms, 1)
            # SUM, so the read is total/turn_count. Averaging per-session averages is only
            # the population average when every session has the same turn count, which is
            # exactly what varies. Lands one turn late — this `finally` runs after the
            # upsert task for this turn was scheduled — and the session-end flush in
            # `_run_session_end` stage 2b catches the last one, which is why that flush
            # exists. Not worth restructuring the turn path for.
            self.state.note_quality("total_latency_ms", int(_total_ms))
            logger.info(
                f"[PIPELINE] stage=summary | session={self.state.session_id} | user={self.user_id} | "
                f"intent={_m.get('intent')} | memory_loaded={bool(self._tier1_memory)} | "
                f"knowledge_entries={_m.get('knowledge_entries')} | "
                f"enrichment_available={_m.get('enrichment_available', False)} | "
                f"enrichment_injected={_m.get('enrichment_injected', False)} | "
                f"coaching_latency_ms={f'{_coaching_ms:.0f}' if _coaching_ms is not None else 'na'} | "
                f"total_latency_ms={_total_ms:.0f}"
            )
            perf_logger.info(
                json.dumps(
                    {
                        "op": "process_request_total",
                        "user": self.user_id[:8],
                        "ms": round((time.monotonic() - _req_perf_start) * 1000, 1),
                    }
                )
            )

    # ============================================
    # MEMORY SYSTEM (Phase 3)
    # ============================================

    async def _ensure_tier1_loaded(self):
        """Lazy-loads Tier 1 memory on first call per session."""
        if self._tier1_memory is None:
            # 2026-05-26: [PIPELINE] Stage 2 — Tier 1 memory load. Fires once per
            # session (first load). status=loaded even when empty (a true first
            # session); status=error distinguishes a load failure from emptiness —
            # the two look identical downstream without this signal.
            _t0 = time.monotonic()
            try:
                from services.memory.session_memory import load_tier1_memory

                self._tier1_memory = await load_tier1_memory(self.user_id, self.db)
                self._session_prewarm_status["tier1"] = "success"
                _m = self._tier1_memory or {}
                logger.info(
                    f"[PIPELINE] stage=memory_load | status=loaded | session={self.state.session_id} | "
                    f"user={self.user_id} | distilled_sessions={len(_m.get('recent_sessions') or [])} | "
                    f"known_facts={len(_m.get('known_facts') or {})} | "
                    f"wardrobe={len(_m.get('wardrobe_knowledge') or [])} | "
                    f"taste_confidence={_safe_confidence(_m.get('taste_identity')):.2f} | "
                    f"latency_ms={(time.monotonic() - _t0) * 1000:.0f}"
                )
            except Exception as e:
                logger.warning(f"Tier 1 memory load failed (non-fatal): {e}")
                self._tier1_memory = {}
                self._session_prewarm_status["tier1"] = "error"
                logger.info(
                    f"[PIPELINE] stage=memory_load | status=error | session={self.state.session_id} | "
                    f"user={self.user_id} | error={type(e).__name__} | "
                    f"latency_ms={(time.monotonic() - _t0) * 1000:.0f}"
                )

    async def _retrieve_tier2_if_triggered(self, user_input: str) -> list:
        """Detects episodic-recall phrasing and, if present, fires a pgvector
        query against distilled_sessions. Returns 0-3 dicts.

        Also sets self._tier2_attempted so the coaching prompt can distinguish
        "the user didn't reference the past" from "the user referenced the
        past but we found nothing." The distinction matters: empty retrieval
        without this flag lets the LLM fabricate past sessions. With the flag
        + coaching-prompt instruction, it asks a clarifier instead.

        Non-blocking from the caller's perspective. Failure is swallowed.
        """
        try:
            from services.memory.tier2_triggers import detect_tier2_trigger
            from services.memory.session_memory import retrieve_tier2_memory

            trigger = detect_tier2_trigger(user_input)
            if not trigger:
                self._tier2_attempted = False
                return []

            # Short trigger strings ("that interview", "Sarah's wedding") embed
            # weakly against full session summaries. Use the trigger to gate
            # retrieval, but embed the full user turn for a richer semantic
            # match. Falls back to trigger alone if input was somehow empty.
            embed_query = user_input.strip() if len(user_input.strip()) > len(trigger) else trigger

            self._tier2_attempted = True
            logger.info(f"Tier 2 trigger fired: {trigger[:80]!r}")
            # Intentionally uses self.llm_client (OpenAI) not persona_llm (Gemini)
            # because Tier 2 retrieval needs text-embedding-3-small embeddings
            # which must match the embeddings stored in distilled_sessions.
            # Switching to Gemini here would break vector similarity.
            memories = await retrieve_tier2_memory(
                trigger=embed_query,
                user_id=self.user_id,
                db=self.db,
                openai_client=self.llm_client,
            )
            if memories:
                logger.info(f"Tier 2 recalled {len(memories)} session(s) for trigger {trigger[:40]!r}")
            else:
                logger.info(
                    f"Tier 2 retrieval EMPTY for trigger {trigger[:40]!r} — coaching prompt will suppress hallucination"
                )
            return memories
        except Exception as e:
            logger.warning(f"Tier 2 retrieval failed (non-fatal): {e}")
            self._tier2_attempted = False
            return []

    def _capture_consultation_response_if_pending(self, user_input: str) -> None:
        """Phase A §2.6 — if the consultation opener was raised last turn,
        this turn's user_input IS the consultation response. Capture it
        verbatim; session-end extraction reads it via fsm.in_session_state.
        No-op when the gate never fired or a response was already captured.
        """
        if not self.fsm:
            return
        ins = self.fsm.in_session_state
        if not isinstance(ins, dict):
            return
        if ins.get("consultation_offered") and ins.get("consultation_response") is None:
            # Guard against blank/whitespace-only input (silent turn, VAD
            # false-positive, empty transcription). Without this, the first
            # noisy-silent turn after the opener would lock the capture slot
            # and the user's real three-word reply would be ignored.
            stripped = (user_input or "").strip()
            if not stripped:
                return
            # Keep it compact — 500 chars is more than any real three-word
            # reply needs and bounds the size of the end-of-session extractor
            # prompt slot. Sanitization happens at extraction time.
            ins["consultation_response"] = user_input[:500]
            # Clear consultation_active so the opener isn't raised again this
            # turn — the opener gate is a one-shot.
            ins["_consultation_active_this_turn"] = False

    async def _resolve_first_session(self) -> bool:
        """Is this the user's first EVER session? Resolved once, cached for the session.

        This is the probe the consultation gate below has always run; it is lifted out
        here because the ANSWER outlives the gate. The gate is one-shot — it fires on a
        single turn and is done — while "this is session one" is true for every turn of
        that session, and the coaching prompt needs it for all of them. Before this,
        Eura knew it was someone's first session for exactly one turn and then forgot.

        Same ladder as the gate, same costs. Tier 1 memory is already loaded on session
        start, and for any returning user it answers with a non-null taste_identity and
        zero DB calls. Identity is only ever written after a session has been distilled,
        so a non-null identity means at least one session exists — the short-circuit is
        sound, and it is why session_count stays None on that path rather than guessing.

        Errors resolve to False and are not retried. Over-claiming a first session is
        the costlier mistake: it would put a returning user back through the guided
        first-session flow, which reads as Eura having forgotten them.
        """
        if self._first_session is not None:
            return self._first_session

        tier1 = self._tier1_memory or {}
        if tier1.get("taste_identity") is not None:
            self._first_session = False
            return False

        # Tier 1 either says identity is None OR isn't loaded yet. A None from Tier 1
        # is authoritative (the loader returns None explicitly). If tier1 is empty
        # (loader hasn't run), fall through to DB so this still resolves on the very
        # first turn of a very-cold start.
        try:
            if not tier1:
                identity = await asyncio.to_thread(self.db.get_taste_identity, self.user_id)
                if identity is not None:
                    self._first_session = False
                    return False
            count = await asyncio.to_thread(self.db.count_distilled_sessions, self.user_id)
            self._distilled_session_count = count
            self._first_session = count == 0
        except Exception as e:
            logger.warning(f"First-session probe failed (non-fatal, assuming returning user): {e}")
            self._first_session = False
            self._session_prewarm_status["first_session"] = "error"
            return self._first_session
        self._session_prewarm_status["first_session"] = "success"
        return self._first_session

    async def _maybe_offer_consultation(self) -> None:
        """Phase A §2.6 — fire the first-session consultation gate at most
        once per session. Sets `_consultation_active_this_turn=True` so the
        coaching prompt raises the opener this turn only; clears on the next
        turn via the capture path.

        Gate conditions (plan §2.6):
          - identity IS NULL (never extracted)
          - distilled_sessions count == 0 (true first session)
          - consultation_offered NOT already set this session (one-shot)

        The first two are _resolve_first_session's job — this reads its cached
        answer rather than re-running the probe, so the gate and the prompt's
        is_first_session flag can never disagree about whose session this is.

        Fire-and-forget on DB errors — a failed gate costs nothing because
        behavioral synthesis at session end is the primary extraction path.
        """
        if not self.fsm:
            return
        ins = self.fsm.in_session_state
        if not isinstance(ins, dict) or ins.get("consultation_offered"):
            return

        if not await self._resolve_first_session():
            return

        ins["consultation_offered"] = True
        ins["_consultation_active_this_turn"] = True
        logger.info(f"First-session consultation gate fired for {self.user_id[:8]}")

    async def _dispatch_taste_identity_after_distill(self, user_id: str, consultation_response: str | None) -> None:
        """Taste identity: FORMATION (sessions 1-3) or cadence REVIEW (every 5th
        session), run AFTER the session's distilled_sessions row is committed.

        The final stage of `_run_session_end`, which is the ONLY session-end
        path — see the section comment there. This used to be reachable from
        only one of two session-end codepaths, so on the live explicit-end path
        formation identity never formed and review never fired; identity read
        "frozen" because it was never written (#107). It cannot regress that way
        again: there is one caller, and it is the session boundary itself.

        Errors are non-fatal; this never raises into the caller.
        """
        try:
            new_count = await asyncio.to_thread(self.db.count_distilled_sessions, user_id)
            if 1 <= new_count <= 3:
                # Formation window — synthesize from scratch.
                await self._extract_taste_identity(
                    user_id=user_id,
                    session_count=new_count,
                    consultation_response_transcript=consultation_response,
                )
            elif new_count > 3 and new_count % 5 == 0:
                # Cadence review — classify the delta since last review. v1 fires
                # on cadence alone; signal-pressure and contradiction triggers
                # are deferred to v2.
                await self._review_taste_identity(user_id=user_id, session_count=new_count)
        except Exception as extraction_err:
            logger.warning(f"Taste identity dispatch skipped: {extraction_err}")

    # ============================================
    # A6/A7 — PER-ITEM AND PER-OCCASION STATE
    #
    # Both live on fsm.in_session_state, both are folded from the UTTERANCES rather
    # than from handler return values. That is the whole reason they exist: the
    # pre-existing `items_mentioned` is fed only from handler `data["items"]`, and the
    # live coaching handlers (fashion_question, general_chat) never return that key,
    # so it is empty on essentially every real coaching turn.
    #
    # Both scanners are pure regex, no I/O, and swallow their own exceptions. They run
    # on EVERY coaching turn, before prompt assembly, which is the position where a
    # raise becomes a generic api_error and the user hears "temporary hiccup".
    # ============================================

    def _outfit_stated_turns(self) -> tuple[bool, bool]:
        """(stated at all, stated on the IMMEDIATELY PRECEDING turn).

        Two garments in one sentence is the line between AN OUTFIT and an answer about
        a slot — "brown boots, not black" is the latter and she should keep giving
        those. Never raises.

        The second flag exists because a recap ASK does not license an unlimited number
        of recaps. Measured: the rejection pack asks for the outfit on two consecutive
        turns ("just tell me what works", then "ok lock it in"), she gave the full list
        both times, and the second was VERBATIM — a real intermittent, ~1 run in 2.
        A recap is licensed once per settled outfit; the turn after it, she confirms.
        """
        stated = last = False
        try:
            from controller.response_rewriter import _outfit_key

            history = self.state.conversation_history or []
            for i, h in enumerate(history):
                for sentence in re.split(r"(?<=[.!?])\s+", h.get("mira", "") or ""):
                    if _outfit_key(sentence):
                        stated = True
                        if i == len(history) - 1:
                            last = True
        except Exception:
            pass
        return stated, last

    def _outfit_already_stated(self) -> bool:
        """Has a prior turn of hers named two or more garments in one sentence?"""
        return self._outfit_stated_turns()[0]

    def _below_floor_accepted(self) -> list:
        """A9 — pieces he has ACCEPTED that are categorically too casual for this room.

        Empty unless the active occasion carries a floor, so a casual piece at a
        casual occasion is never in play. Never raises.
        """
        if not self.fsm:
            return []
        try:
            if not _occasion_has_floor(self.fsm.occasion):
                return []
            accepted = [st.name for st in _items.recap_items(self._item_states(), self.fsm.occasion)]
            return below_floor_items(accepted)
        except Exception:
            return []

    def _floor_arguable_in_play(self) -> list:
        """W10 (Round 2) — ARGUABLE pieces (jeans, denim, sneakers, tee, chinos, polo) he has
        accepted or she has proposed, at an occasion with a floor. Empty otherwise. Never raises.

        The categorical list (`_below_floor_accepted`) deliberately leaves these out; that is the
        population the near-miss hid in — navy blazer, white oxford, dark jeans at a funeral.
        """
        if not self.fsm:
            return []
        try:
            if not _occasion_has_floor(self.fsm.occasion):
                return []
            from prompts.eura_coaching_system import code_dependent_items

            summary = _items.state_summary(self._item_states(), self.fsm.occasion)
            return code_dependent_items(list(summary.get("accepted") or []) + list(summary.get("you_proposed") or []))
        except Exception:
            return []

    def _active_occasion_locked(self) -> bool:
        """A11 — has the ACTIVE occasion's outfit been settled? Never raises."""
        if not self.fsm:
            return False
        try:
            row = _occasions.find(self.fsm.in_session_state.get("occasions") or [], self.fsm.occasion or "")
            return bool(row and row.status == _occasions.LOCKED)
        except Exception:
            return False

    def _item_states(self) -> dict:
        """The live item-state map, or {} when there is no FSM (tests, early paths).

        Seeds the known closet on first use. `wardrobe_knowledge` reached the coaching
        prompt and nothing else, so every row on a WARM run read `ownership=unknown` —
        and a garment he owns came back `needs_purchase=True`, which the recap renders
        from. Seeded once per session; a later utterance overwrites normally.
        """
        if not self.fsm:
            return {}
        states = self.fsm.in_session_state.get("item_state")
        if not isinstance(states, dict):
            states = {}
            self.fsm.in_session_state["item_state"] = states
        if not self.fsm.in_session_state.get("_closet_seeded"):
            try:
                wardrobe = (self._tier1_memory or {}).get("wardrobe_knowledge") or []
                if wardrobe:
                    added = _items.seed_from_wardrobe(states, wardrobe)
                    self.fsm.in_session_state["_closet_seeded"] = True
                    if added:
                        logger.info(f"[ITEM_STATE] seeded {len(added)} closet item(s)")
            except Exception as e:  # pragma: no cover - defensive
                logger.debug(f"[ITEM_STATE] closet seed skipped (non-fatal): {e}")
        return states

    def _observe_user_item_state(self, user_input: str, classified_occasion: str | None = None) -> None:
        """Fold one user utterance into item state and the occasion registry.

        `classified_occasion` is `params["occasion"]` from THIS turn's classification.
        See the T3 note below for why it has to arrive here rather than at the end of
        the turn.
        """
        if not self.fsm:
            return
        try:
            iss = self.fsm.in_session_state
            turn = getattr(self.state, "turns_elapsed", 0) + 1  # see `_turn_no`

            # A7 first: a steer ("let's do the dinner first") changes which occasion
            # everything else this turn is about, including the item assignments.
            # Register any occasion he is INTRODUCING in this utterance. The classifier
            # extracts a single `params.occasion` and a compound opener loses one of
            # them there — measured on a live multi_occasion run, where "a wedding next
            # month and a client dinner on thursday" reached the FSM as "wedding".
            # P0-1 — WHICH OCCASION THIS TURN IS ABOUT, compared to the one the last
            # outfit statement answered. Read BEFORE anything below can move it.
            _occasion_before = self.fsm.occasion
            _known_before = {(getattr(r, "name", "") or "").casefold() for r in (iss.get("occasions") or [])}

            named = _occasions.mentioned_occasions(user_input)
            if named:
                iss["occasions"] = _occasions.register(iss.get("occasions") or [], named, turn)
            registry = iss.get("occasions") or []

            # T3 (2026-08-25) — THE FLOOR WAS NOT OUT-RANKED BY THE PERSONA. IT WAS
            # NOT IN THE PROMPT.
            #
            # Every floor reader keys on `fsm.occasion`: the `occasion_floor` and
            # `sensitive_occasion` section gates, `floor_qualify`, the `below_floor`
            # arming of `detect_unqualified_superlative`, the recap scope, and
            # `knowledge_selector`'s directive anchor. The classifier extracts the
            # occasion into `params` on the FIRST turn a user names one — and params
            # reached the FSM only through `_update_fsm_from_handler_result`, which
            # runs AFTER the handler has already built the coaching context and made
            # the call. So on the turn a user says he has a funeral, `fsm.occasion`
            # was None, the floor section did not render, and the superlative
            # detector ran with floor_occasion=False.
            #
            # That is run f2549f27: a funeral whose first substantive turn proposed a
            # graphic tee, cargos, a bomber and chunky sneakers, and the USER had to
            # say a skeleton tee was wrong for it. Reordering `_PROMPT_SECTIONS` would
            # have changed nothing on that turn, because the section was absent rather
            # than out-ranked.
            #
            # TWO SOURCES, BOTH NEEDED, and the second is why this is not a one-liner.
            # `mentioned_occasions` is the trustworthy path and is what registers the
            # row — but it requires an introduction frame, and the commonest spoken
            # opener drops the subject: "got a funeral service on saturday" carries no
            # frame and registers NOTHING. The classifier reads that one correctly.
            # So the registry keeps its own source, and the ACTIVE slot falls back to
            # the classifier's extraction when the registry has nothing to offer.
            #
            # ROUTED THROUGH `update_in_session_state`, NEVER ASSIGNED DIRECTLY. That
            # method already owns two protections this must inherit rather than
            # re-answer: a floor occasion is not displaced by an inferred one, and an
            # occasion does not rename itself mid-session. Assigning `fsm.occasion`
            # here would bypass both, and the phantom-"work"-occasion defect those
            # rules exist for is exactly what an earlier-firing classifier occasion
            # would make more likely, not less.
            _active_candidate = (named[0] if named else None) or (
                classified_occasion if isinstance(classified_occasion, str) and classified_occasion.strip() else None
            )
            if _active_candidate:
                self.fsm.update_in_session_state(occasion=_active_candidate)
                if self.fsm.occasion != _occasion_before:
                    logger.info(
                        "[PIPELINE] stage=occasion_active_early | session=%s | to=%r | source=%s",
                        self.state.session_id,
                        self.fsm.occasion,
                        "utterance" if named else "classifier",
                    )
            registry = iss.get("occasions") or []

            steered = _occasions.focus_target(user_input, registry)
            if steered:
                self.fsm.occasion = steered
                logger.info(f"[PIPELINE] stage=occasion_focus | session={self.state.session_id} | to={steered!r}")

            # A NEW OCCASION IS A NEW QUESTION. Set when the user introduces an
            # occasion the session has not been talking about, or steers to a
            # different one. `suppress_restatement` reads it: nothing said for a
            # PRIOR occasion is a restatement for THIS one, and cutting the item list
            # as though it were leaves "that combo does it" pointing at nothing.
            _newly_raised = any((getattr(row, "name", "") or "").casefold() not in _known_before for row in registry)
            self._occasion_changed_this_turn = bool(_newly_raised or (self.fsm.occasion != _occasion_before))
            if self._occasion_changed_this_turn:
                logger.info(
                    "[PIPELINE] stage=occasion_changed | session=%s | from=%r to=%r",
                    self.state.session_id,
                    _occasion_before,
                    self.fsm.occasion,
                )

            states = self._item_states()
            before = {k: (st.stance, st.ownership) for k, st in states.items()}

            # THE MODEL EXTRACTS, THE DETERMINISTIC PATH IS THE FALLBACK.
            #
            # `_extracted_items` was produced in the gather alongside intent
            # classification. Three outcomes, and they are deliberately distinct:
            #   a list  -> the model read the turn (an EMPTY list is a real answer:
            #              most turns name no garment).
            #   None    -> the call did not produce a usable answer. Run the regex.
            # Collapsing those two is how a broken reader looks like a quiet turn —
            # which is exactly what happened while building this: the client returns
            # PARSED json rather than a `response` string, the reader asked for the
            # wrong key, and every utterance came back with zero items and no error.
            extracted = getattr(self, "_extracted_items", None)
            self._extracted_items = None  # consumed; never reused across turns
            if extracted is None:
                _items.observe_user_turn(
                    states,
                    user_input,
                    turn=turn,
                    occasion=self.fsm.occasion,
                    eura_proposed=iss.get("eura_proposed_last_turn") or [],
                )
            else:
                _merge_extracted(states, extracted, turn=turn, utterance=user_input)
                # A BARE VERDICT STILL NEEDS THE DETERMINISTIC PASS. "lock it in" and
                # "yeah that works" name no garment, so the extractor correctly
                # returns nothing — the referent is what SHE proposed last turn, which
                # is session state the extractor never sees. This is the one job the
                # cue layer keeps, and it is the job it was always good at.
                if not extracted:
                    _items.observe_user_turn(
                        states,
                        user_input,
                        turn=turn,
                        occasion=self.fsm.occasion,
                        eura_proposed=iss.get("eura_proposed_last_turn") or [],
                    )
            changed = [k for k, st in states.items() if before.get(k) != (st.stance, st.ownership)]
            if changed:
                logger.info(
                    f"[PIPELINE] stage=item_state | session={self.state.session_id} | "
                    + " | ".join(f"{states[k].name}={states[k].ownership}/{states[k].stance}" for k in changed[:6])
                )

            # An acceptance is what locks an occasion. Not a closure signal — he can
            # say "thanks, i'm good" with the wedding still unresolved, and that is
            # exactly the case A7 has to be able to name.
            if registry and self.fsm.occasion and any(states[k].stance == _items.ACCEPTED for k in changed):
                _occasions.mark(registry, self.fsm.occasion, _occasions.LOCKED, turn=turn)
        except Exception as e:  # pragma: no cover - defensive; this runs on every turn
            logger.debug(f"[ITEM_STATE] user pass skipped (non-fatal): {e}")

    def _observe_eura_item_state(self, response: str) -> None:
        """Fold Eura's reply into item state: what she put on the table, for what."""
        if not self.fsm:
            return
        try:
            iss = self.fsm.in_session_state
            turn = getattr(self.state, "turns_elapsed", 0) + 1  # see `_turn_no`
            proposed = _items.observe_eura_turn(self._item_states(), response, turn=turn, occasion=self.fsm.occasion)
            # ONLY OVERWRITE ON A NON-EMPTY PROPOSAL. A turn that proposes nothing —
            # a question, an acknowledgment — must not erase what is on the table, or
            # a "lock it in" two turns after she named the outfit resolves to nothing.
            # Measured: with a naive overwrite she answered "ok lock it in" with
            # "There's nothing locked yet", having proposed the whole outfit at T1.
            if proposed:
                iss["eura_proposed_last_turn"] = proposed
            if proposed and self.fsm.occasion:
                # S2 -- ATTRIBUTE THE PROPOSAL TO THE OCCASION SHE ADDRESSED, not to the one the
                # FSM happens to have active. `sw_multi_occasion_off_r3` T1 talks about Thursday
                # and the registry came back with the WEDDING marked `proposed`, because the
                # active occasion at T1 was the wedding. Nothing was proposed for the wedding,
                # and five turns later she says "Wedding's still open" -- true of the
                # conversation, and contradicting the row.
                _registry = iss.get("occasions") or []
                _target = self.fsm.occasion
                if s_on(S2_OCCASION_LEDGER):
                    # ANCHOR ON THE PROPOSAL ITSELF. A turn can name both occasions -- "Thursday's
                    # easier. Navy blazer, white oxford ... For the wedding, is it a daytime
                    # ceremony?" -- and the wedding is mentioned LAST while the garments belong to
                    # Thursday. Scoping by the occasion that precedes the proposed garment is how
                    # English actually reads it; last-mention attributed the proposal to the
                    # occasion she had only asked a question about.
                    _anchor = next((str(x) for x in (proposed or []) if str(x).strip()), None)
                    _target = _occasions.addressed_occasion(response, _registry, self.fsm.occasion, anchor=_anchor)
                _occasions.mark(_registry, _target, _occasions.PROPOSED, turn=turn)
        except Exception as e:  # pragma: no cover - defensive
            logger.debug(f"[ITEM_STATE] eura pass skipped (non-fatal): {e}")

    def _update_fsm_from_handler_result(self, intent: str, result: dict, params: dict | None = None):
        """Update FSM in-session state from handler results and intent params.

        Pulls occasion from intent params (where the classifier stores it) and
        item display names from the generation result. Handlers return items with
        `semantics.display_name` not a top-level `display_name`, so we look there
        first before falling back to category.
        """
        if not self.fsm:
            return

        # Occasion comes from intent params (classifier extracts it).
        # Fall back to data.occasion for handlers that expose it there directly.
        params = params or {}
        data = result.get("data") if isinstance(result, dict) else None
        occasion = params.get("occasion")
        if not occasion and isinstance(data, dict):
            occasion = data.get("occasion")
        if occasion:
            self.fsm.update_in_session_state(occasion=occasion)

        # Track items from generation/rating results
        if isinstance(data, dict):
            items = data.get("items") or []
            # Handle multi-outfit results: data["outfits"] is a list of outfit dicts
            if not items and isinstance(data.get("outfits"), list):
                for outfit in data["outfits"]:
                    if isinstance(outfit, dict) and outfit.get("items"):
                        items.extend(outfit["items"])

            item_names = []
            for i in items:
                if not isinstance(i, dict):
                    continue
                # Generation handler: display_name lives under semantics
                semantics = i.get("semantics") or {}
                name = semantics.get("display_name") or i.get("display_name") or i.get("name")
                if not name:
                    # Fall back to "color category" (e.g. "navy blazer") if
                    # display_name is missing — readable in prompts, unlike bare category.
                    color = semantics.get("color") or i.get("color")
                    category = i.get("category")
                    name = f"{color} {category}".strip() if color and category else category
                if name and name not in item_names:
                    item_names.append(name)
            if item_names:
                self.fsm.update_in_session_state(items=item_names)

        # Track decisions (outfit selected, item swapped, etc.)
        if intent in ("select_previous", "add_to_closet", "reject_item"):
            response_text = result.get("response", "") if isinstance(result, dict) else ""
            self.fsm.update_in_session_state(decisions=[f"{intent}: {response_text[:50]}"])

        # Phase 1.5: record Eura's last advice so the intent classifier on the
        # NEXT turn understands the current coaching state. Only store for
        # intents that produce coaching-voice responses; skip raw chat / CRUD.
        _coaching_intents = {
            "analyze_outfit",
            "rate_outfit",
            "coaching_read",
            "suggest_improvements",
            "find_complementary",
            "check_compatibility",
            "fashion_question",
            "create_outfit",
            "accessory_question",
            "scent_question",
            "grooming_question",
            "generate_outfit",
            "refine_outfit",
        }
        if intent in _coaching_intents:
            response_text = result.get("response", "") if isinstance(result, dict) else ""
            if response_text:
                self.fsm.in_session_state["last_eura_advice"] = response_text[:300]

    async def _log_raw_session_turn(self, user_input: str, response: str):
        """Fire-and-forget. Logs every turn to raw_session_logs.

        THE TURN NUMBER IS A COUNTER, NOT A LIST LENGTH. This read
        `len(self.state.conversation_history)`, which `add_to_history` trims to the last 5 --
        so it emitted 1, 2, 3, 4, 5, 5, 5, 5 ... and distillation, which orders its transcript
        by this column, got the tail of every long session in whatever order the rows came back.
        See the note beside `SessionState.turns_elapsed` for the measurement.
        """
        try:
            # `turns_elapsed`, NOT `len(conversation_history)` — that list is truncated to the
            # last 5 entries in `add_to_history`, so this stamped turn 5, then 5, then 5, for
            # every turn from the fifth onward. Distillation reads these rows back with
            # `ORDER BY turn_number` and was therefore handed a SHUFFLED transcript: its prompt
            # depends on sequence and speaker attribution and closes with "When in doubt,
            # EXCLUDE", so a 10-turn session reliably distilled to zeros
            # (prod 2026-09-01: turns=10, items_worn=0, taste_signals=0, prefs=0, life_facts=0).
            # `services/observability/turn_record.py:13-17` named this defect; this is the fix.
            turn_number = self.state.turns_elapsed
            fsm_state = self.fsm.state.value if self.fsm else "unknown"
            camera = self.camera_active
            session_id = self.state.session_id
            user_id = self.user_id
            modality = self.modality
            # Snapshot, not the live dict: the closure runs on a worker thread while the
            # loop may still be bumping counters, and iterating a dict during mutation is
            # a RuntimeError on a path that must never raise.
            quality = dict(self.state.quality_counters)
            db = self.db

            def _sync_log():
                with db.get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        """
                        INSERT INTO raw_session_logs
                        (session_id, user_id, turn_number, user_turn, eura_response,
                         fsm_state, camera_active)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (session_id, user_id, turn_number, user_input, response, fsm_state, camera),
                    )

                # SESSION ACTIVITY — the durable record that this session EXISTED.
                #
                # It rides THIS task, on purpose. This is the one chokepoint that fires on
                # every turn through BOTH doors (the voice CLM path and the text path), and
                # it is already drained by `_run_session_end` before distillation reads. A
                # session-end write instead would be lost to a Railway redeploy (the lifespan
                # never drains the controllers, and `_finalize_session_end` sleeps 10s first)
                # and would never fire at all for text, whose controllers are evicted from a
                # TTLCache without ending. Writing here means any session with one turn is on
                # disk however the process died.
                #
                # A SEPARATE CONNECTION, NOT THIS TRANSACTION. Sharing the block above would
                # let an instrumentation failure roll back the transcript row that distillation
                # depends on — a diagnostic must never cost the thing it is diagnosing. Its own
                # try for the same reason.
                try:
                    from services.observability import session_activity

                    session_activity.upsert_turn(
                        db,
                        session_id=session_id,
                        user_id=user_id,
                        modality=modality,
                        turn_count=turn_number,
                        quality=quality,
                    )
                except Exception as e:
                    logger.debug(f"Session activity upsert failed (non-fatal): {e}")

            await asyncio.to_thread(_sync_log)
        except Exception as e:
            logger.debug(f"Raw session log failed (non-fatal): {e}")

    # ============================================
    # COACHING CONTEXT (Phase 2)
    # ============================================

    def _drop_enrichment_task(self) -> None:
        """Cancel a fired-but-unused Tavily enrichment task on early-return paths
        that never build a coaching prompt (so it isn't left orphaned / a wasted
        search). No-op if absent or already done."""
        task = getattr(self, "_enrichment_task", None)
        if task is not None and not task.done():
            task.cancel()
        self._enrichment_task = None
        self._enrichment_type = None
        self._sourced_context = None

    # Board #20 — async-decoupled shop. Intents that get their OWN answer this turn:
    # the pending products wait for a narration-compatible (neutral/chatty) turn rather
    # than hijack a weather/rating/etc. answer. shop_for_item supersedes (it fires a new
    # search). Every other live intent narrates ready products.
    _NARRATION_DEFER_INTENTS = frozenset(
        {
            "weather_check",
            "celebrity_style",
            "venue_dress_code",
            "rate_outfit",
            "analyze_outfit",
            "suggest_improvements",
            "find_complementary",
            "check_compatibility",
            "shop_for_item",
        }
    )

    def _fire_shop_search(
        self,
        query: str,
        budget_max: float | None,
        taste_identity: str,
        dislikes: list[str] | None = None,
        narrate_count: int | None = None,
        over_cap: bool = False,
        gender: str | None = "men",
        extra_queries: list[str] | None = None,
        audience: str = "adult",
    ) -> None:
        """Fire a background product search and store it on self._pending_shop so a later
        turn can narrate the results without the voice turn blocking on SerpAPI. Latest
        request wins: a prior in-flight search is cancelled and replaced.

        `dislikes` (board #25 Fix D) is the user's stated avoid-list, negative-matched in
        recommend_products. Optional/additive — existing callers default to None (no-op).

        `narrate_count`/`over_cap` (board commerce P4): the requested narration count parsed
        from the original shop utterance. Stashed on the pending slot so the LATER narration
        turn honors a count stated now. None/False => the default 2-3 narration.

        `gender` (board R3 P1): the effective account gender for the search — the shop handler
        threads the profile's clothing_gender here (men-first fallback). Additive; defaults to
        "men" so existing callers/tests are unchanged. resolve_query_gender still applies any
        cross-gender utterance override downstream.

        `extra_queries` (search planner): up to two more searches for a multi-item or broad ask,
        run CONCURRENTLY with the primary and interleaved into one strip. The primary's report is
        the slot's report; the extras only add products."""
        from services.mart.recommend import recommend_products
        from utils.config import EURA_SHOP_SEARCH_TIMEOUT, EURA_SHOP_TEXT_SEARCH_TIMEOUT

        _search_ceiling = EURA_SHOP_TEXT_SEARCH_TIMEOUT if self.modality == "text" else EURA_SHOP_SEARCH_TIMEOUT

        self._drop_pending_shop()  # cancel/replace any prior in-flight search

        fired_at = time.monotonic()
        _away_terms = list(getattr(self.state, "shop_negative_terms", []) or [])
        pending: dict = {
            "query": query,
            "budget_max": budget_max,
            "taste_identity": taste_identity,
            "dislikes": dislikes,
            "narrate_count": narrate_count,
            "over_cap": over_cap,
            "products": None,
            "error": False,
            "fired_at": fired_at,
            "task": None,
            # What the search could not satisfy. Filled in place by recommend_products, read by
            # _narrate_pending_shop. It rides on the SLOT rather than on session state because the
            # async path narrates on a LATER turn, and the state flag by then belongs to whatever
            # turn is running now.
            "report": {},
            "queries": [query] + list(extra_queries or [])[:2],
        }
        _extras = list(extra_queries or [])[:2]

        async def _one(q: str, report: dict) -> list:
            # EACH query carries the ceiling, not the gather: one hung extra must not cancel a
            # primary that already landed (pre-PR review).
            return await asyncio.wait_for(_reco(q, report), timeout=_search_ceiling)

        async def _reco(q: str, report: dict) -> list:
            return await recommend_products(
                q,
                taste_identity=taste_identity,
                gender=gender,
                budget_max=budget_max,
                dislikes=dislikes,
                away_terms=_away_terms,
                top_n=5,
                report=report,
                audience=audience,
            )

        async def _gathered() -> list:
            # One strip from several searches: round-robin so every item the user asked for is
            # represented near the top, deduped on the card's URL or brand+title.
            results = await asyncio.gather(
                _one(query, pending["report"]), *(_one(q, {}) for q in _extras), return_exceptions=True
            )
            lists = [r for r in results if isinstance(r, list)]
            if isinstance(results[0], Exception) and not any(lists):
                raise results[0]
            merged, seen = [], set()
            for i in range(max((len(x) for x in lists), default=0)):
                for lst in lists:
                    if i < len(lst):
                        card = lst[i]
                        key = str(card.get("product_url") or "") or f"{card.get('brand')}|{card.get('title')}"
                        if key not in seen:
                            seen.add(key)
                            merged.append(card)
            return merged[:6]

        async def _run() -> list:
            # Hard ceiling so the background task can never hang unbounded, regardless of
            # SerpAPI / executor behavior. wait_for cancels the inner coroutine on timeout.
            # resolve_links defaults to True: this task already runs off the voice turn's
            # critical path (that's the point of EURA_SHOP_ASYNC), and the shop-turn cards
            # pushed via push_shop_products (api/routes/hume.py) now carry product_url
            # straight to the user — without resolution that's SerpAPI's raw Google
            # Shopping comparison link, not the retailer's page.
            if _extras:
                return await _gathered()
            return await asyncio.wait_for(
                recommend_products(
                    query,
                    taste_identity=taste_identity,
                    gender=gender,
                    budget_max=budget_max,
                    dislikes=dislikes,
                    # Snapshotted into the closure at fire time, not read at run time: the task
                    # outlives the turn that started it, and the session list can be appended to
                    # by a later correction while this search is still in flight.
                    away_terms=_away_terms,
                    top_n=5,
                    report=pending["report"],
                    audience=audience,
                ),
                timeout=_search_ceiling,
            )

        task = asyncio.create_task(_run())
        pending["task"] = task
        self._pending_shop = pending
        logger.info("shop_async: fired background search for %r (task scheduled)", query)

        def _done(t: "asyncio.Task") -> None:
            # Stash results (or mark error) so a later turn reads them without awaiting.
            logger.info("shop_async: done-callback fired for %r (cancelled=%s)", query, t.cancelled())
            if pending is not self._pending_shop:
                return  # superseded by a newer search — ignore
            try:
                pending["products"] = t.result() or []
            except asyncio.CancelledError:
                return
            except Exception as e:
                pending["error"] = True
                pending["products"] = []
                logger.warning(f"shop_async: background search failed for {query!r}: {e}")
            n = len(pending["products"]) if pending["products"] is not None else 0
            logger.info(
                "shop_async_search_ms=%d for %r (%d results)", round((time.monotonic() - fired_at) * 1000), query, n
            )

            # START RESOLUTION, DO NOT DELIVER. The callback used to push the cards here, which
            # put them on screen the instant the search finished — 4.6 seconds before she said a
            # word about them (prod 2026-09-01, 00:09:54.353 cards vs 00:09:58.971 speech). That
            # is the original 33-second freeze inverted, not fixed: a voice-first stylist reduced
            # to a search panel that narrates late.
            #
            # It also double-pushed. `peek_pending_shop` is a NON-consuming read, so on a fast
            # search the handler narrates the same products and `generate_live_response` pushes
            # them again — two `shop_products` frames for one search, visible in that same log.
            #
            # SYNCHRONISE THE REVEAL, NOT THE WORK. Resolution starts now and runs concurrently
            # with the coaching LLM (~4.5s), which is more than the ~1.2s a resolve costs, so it
            # is free wall-clock. Whoever reveals the cards awaits this task under a deadline:
            # the peek-hit path in chat_handlers (cards ride out with her response) or
            # shop_transport on the bridge path (she has already spoken; cards land when ready).
            try:
                import utils.config as _cfg

                if getattr(_cfg, "EURA_SHOP_DEFER_LINKS", False) and pending["products"]:
                    from services.mart.recommend import resolve_cards_in_place

                    self._pending_bg_tasks = [t for t in self._pending_bg_tasks if not t.done()]
                    _rt = asyncio.create_task(resolve_cards_in_place(pending["products"]))
                    pending["resolve_task"] = _rt
                    self._pending_bg_tasks.append(_rt)
            except Exception:  # noqa: BLE001 — an unresolved link is a worse card, not a lost one
                logger.warning("shop_async: resolve scheduling failed", exc_info=True)

        task.add_done_callback(_done)

    async def _narrate_for_delivery(self, pending: dict) -> str:
        """Her real sentence about what the search found, for the phone to speak on delivery.

        WHY THIS EXISTS. `deliver_shop_result` used to carry a hardcoded "Alright — few up on
        screen." That line was a placeholder from the progress-beat work, and it is the wrong
        thing for a stylist to say: it announces a UI event instead of having an opinion. She used
        to name the pieces and say which one she would pick, and on the peek-hit path she still
        does — this restores the same behaviour on the bridge path.

        IT HAS TO COME FROM HERE, not from a later CLM turn. Hume collapses one CLM stream into
        one utterance, so the backend cannot make her speak again inside a turn that has already
        answered. The phone's `sendAssistantInput` seam is the only path, and it needs finished
        text — so the coaching LLM runs here and its words ride out on the `shop_done` frame.

        Runs while the retailer-link resolve is still in flight (both start when the search lands),
        so it costs no wall-clock the delivery was not already spending. Returns "" on any failure
        and the caller falls back to the canned line — a plain announcement beats silence.
        """
        try:
            products = pending.get("products") or []
            if not products:
                return ""
            self.state.shop_cards_already_shown = True
            narrated = await self._narrate_shop_products(
                pending.get("query", ""),
                pending.get("budget_max"),
                products,
                pending.get("query", ""),
                count=pending.get("narrate_count"),
                over_cap=pending.get("over_cap", False),
            )
            text = ((narrated or {}).get("response") or "").strip()
            if text:
                # Spoken here, so a later turn must not say it again. `_narrate_pending_shop`
                # reads this flag before deciding to narrate.
                pending["narrated"] = True
            return text
        except Exception:  # noqa: BLE001 — a canned line beats a lost delivery
            logger.warning("shop_async: delivery narration failed", exc_info=True)
            return ""

    def _schedule_shop_delivery(self) -> None:
        """Bridge path: deliver the cards to the phone as soon as the search (and its link
        resolve) finish. Never raises.

        Scheduled by the HANDLER, not the done-callback, and that is deliberate. The callback
        cannot know whether the peek is about to narrate these same products in the current turn;
        when it guessed, both pushed and the user got two identical card strips for one search
        (prod 2026-09-01: `shop_deliver` at 00:09:54.353, `shop_cards` at 00:09:58.971). The
        handler knows exactly which path it took, so it owns the push.

        Held in `_pending_bg_tasks`: asyncio keeps only a weak reference to a bare create_task and
        the GC will cancel it mid-flight otherwise.
        """
        try:
            from controller.shop_transport import deliver_shop_result

            pending = self._pending_shop
            if pending is None:
                return

            async def _run() -> bool:
                # Let the search land first — the bridge returns at the peek window, usually before
                # the search is done — then narrate WHILE the link resolve (started in the
                # done-callback) is still in flight. Two waits overlapped, not stacked.
                _t = pending.get("task")
                if _t is not None and not _t.done():
                    await asyncio.wait({_t}, timeout=30.0)
                beat = await self._narrate_for_delivery(pending)
                return await deliver_shop_result(
                    getattr(self, "_shop_deliver", None),
                    pending,
                    log_tag=self.state.session_id,
                    beat=beat,
                )

            self._pending_bg_tasks = [t for t in self._pending_bg_tasks if not t.done()]
            self._pending_bg_tasks.append(asyncio.create_task(_run()))
        except Exception:  # noqa: BLE001 — delivery must never cost the results
            logger.warning("shop_async: deliver scheduling failed", exc_info=True)

    def _schedule_reference_cards(self, final_response: str, responses: list | None) -> None:
        """Resolve the voice turn's card strip AFTER the words are settled, and push it. Never raises.

        The other half of the deferral in `_maybe_reference_cards` — read its note for why the
        lookups moved off the response path at all. This runs once per turn, consumes the marker,
        and does nothing when there is no marker (every text turn, and every voice turn whose
        handler never asked for cards).

        RESOLVES AGAINST `final_response`, NOT THE MODEL'S RAW OUTPUT. That is a repair, not a
        compromise: the F5 pass immediately above exists precisely because the gates used to run
        on words the rewrite chain could still delete, and re-checking after the fact is a weaker
        version of asking the right question in the first place. A deferred strip needs no
        reconcile, because it was never chosen against a sentence the user did not hear.

        A SHOP TURN KEEPS THE CARD SURFACE. `api/routes/hume.py` expresses this as an `elif` on
        products — a strip of picks and a reference card are two answers to one question. The
        deferred push does not pass through that `elif`, so the rule is restated here.

        Held in `_pending_bg_tasks` for the same reason as every other task on this class:
        asyncio keeps only a weak reference to a bare `create_task` and the GC will cancel it
        mid-flight otherwise.

        NOT SERIALISED AGAINST THE NEXT TURN, deliberately. The only state it writes is the card
        memory (`recent_card_images` / `last_carded_phrases`), and the worst a race with a fast
        follow-up turn can produce is a repeated card — which is the exact cost the lock would
        have charged to the user's next answer instead, in seconds.
        """
        try:
            # getattr, not attribute access: several suites drive `process_user_request` on a
            # controller built with `__new__`, and a missing field here would spend a warning per
            # turn to say "this turn wanted no cards" — which is the normal case.
            marker = getattr(self, "_deferred_card_input", None)
            self._deferred_card_input = None
            if not isinstance(marker, dict) or not marker.get("user_input"):
                return
            user_input = str(marker["user_input"])
            cards_win = bool(marker.get("cards_win"))
            deliver_cards = getattr(self, "_card_deliver", None)
            deliver_board = getattr(self, "_look_board_deliver", None)
            if deliver_cards is None and deliver_board is None:
                # No phone attached (text door, harness, sim). Nothing to push to, and nothing
                # was lost: those paths never deferred in the first place.
                return
            for _resp in responses or []:
                _d = _resp.get("data")
                if isinstance(_d, dict) and _d.get("products"):
                    logger.info("[REFCARD] deferred strip declined | reason=shop_owns_surface")
                    return

            async def _run() -> None:
                try:
                    from services.mart.reference_card import cards_outrank_shop_offer

                    _t0 = time.monotonic()
                    # The handler's turn-scoped ruling was reset when the handler returned; the
                    # marker carried its value, and this re-establishes it for the gates inside.
                    if cards_win:
                        with cards_outrank_shop_offer():
                            cards = await self._maybe_reference_cards(
                                final_response,
                                user_input,
                                deferred=True,
                                visual_mode="outfit" if marker.get("surface") == "look_board" else "reference",
                            )
                    else:
                        cards = await self._maybe_reference_cards(
                            final_response,
                            user_input,
                            deferred=True,
                            visual_mode="outfit" if marker.get("surface") == "look_board" else "reference",
                        )
                    _resolve_ms = round((time.monotonic() - _t0) * 1000, 1)
                    board = None
                    if marker.get("surface") == "look_board" and deliver_board is not None:
                        import utils.config as cfg

                        if getattr(cfg, "EURA_LOOK_BOARD_ENABLED", True):
                            try:
                                from methods.retrieval import get_closet_items
                                from services.look_board import owned_slots_from_items, promote

                                closet_items = await asyncio.to_thread(get_closet_items, self.user_id)
                                owned_slots = owned_slots_from_items(final_response, closet_items)
                                board = promote(cards, final_response, marker, owned_slots)
                            except Exception:  # noqa: BLE001 — board failure falls back to strip
                                logger.warning("[LOOK_BOARD] promotion failed; using reference strip", exc_info=True)
                    if board is not None:
                        pushed = await deliver_board(board)
                        active = dict(getattr(self.state, "active_created_look", None) or {})
                        active.update({"final_response": final_response, "slots": list(board["slots"])})
                        if active:
                            self._record_created_look(active)
                        logger.info(
                            "[PIPELINE] stage=look_board_deferred | session=%s | slots=%d | pushed=%s | resolve_ms=%s",
                            self.state.session_id,
                            len(board["slots"]),
                            pushed,
                            _resolve_ms,
                        )
                        return
                    if not cards or deliver_cards is None:
                        logger.info("[REFCARD] deferred strip empty | resolve_ms=%s", _resolve_ms)
                        return
                    pushed = await deliver_cards(cards)
                    logger.info(
                        "[PIPELINE] stage=reference_cards_deferred | session=%s | cards=%d | pushed=%s | resolve_ms=%s",
                        self.state.session_id,
                        len(cards),
                        pushed,
                        _resolve_ms,
                    )
                except Exception:  # noqa: BLE001 — a card must never cost the turn it trails
                    logger.warning("[REFCARD] deferred strip failed", exc_info=True)

            self._pending_bg_tasks = [t for t in self._pending_bg_tasks if not t.done()]
            self._pending_bg_tasks.append(asyncio.create_task(_run()))
        except Exception:  # noqa: BLE001 — scheduling must never cost the answer
            logger.warning("[REFCARD] deferred strip scheduling failed", exc_info=True)

    def _schedule_shop_link_patch(self, query: str) -> None:
        """Deadline missed: the cards went out with Google links. Push the resolved ones when the
        resolve task finally lands. Never raises.

        The rare path, and the reason the deadline is safe to have at all — a slow resolver costs
        a few seconds of interstitial links, not a held turn and not a permanently wrong card.
        """
        try:
            pending = self._pending_shop
            task = (pending or {}).get("resolve_task")
            if task is None:
                return
            products = (pending or {}).get("products") or []
            deliver = getattr(self, "_shop_deliver", None)
            if deliver is None or not products:
                return

            async def _patch() -> None:
                try:
                    await task
                    await deliver({"type": "shop_products_update", "products": products, "label": query})
                except Exception:  # noqa: BLE001 — a Google link is a worse card, not a lost one
                    logger.warning("shop_async: deferred link patch failed", exc_info=True)

            self._pending_bg_tasks = [t for t in self._pending_bg_tasks if not t.done()]
            self._pending_bg_tasks.append(asyncio.create_task(_patch()))
        except Exception:  # noqa: BLE001
            logger.warning("shop_async: link-patch scheduling failed", exc_info=True)

    @staticmethod
    async def await_shop_resolution(pending: dict | None, deadline: float) -> bool:
        """Wait up to `deadline` for the concurrent retailer-link resolve. Never raises.

        Returns True when the links are resolved (the cards can be revealed pointing at the
        retailer), False when the deadline passed or there was nothing to wait for.

        THE DEADLINE IS THE WHOLE POINT. Resolution is a second SerpAPI call per card and it is
        normally hidden entirely by the coaching LLM's ~4.5s. But a slow resolver must never hold
        the turn hostage — the caller reveals the cards with Google links on a miss and patches
        them silently when the task lands. Cards late is the bug we just fixed; cards ugly for a
        moment is not.
        """
        task = (pending or {}).get("resolve_task")
        if task is None or deadline <= 0:
            return False
        if task.done():
            return not task.cancelled()
        try:
            done, _ = await asyncio.wait({task}, timeout=deadline)  # non-cancelling
        except Exception:  # noqa: BLE001 — never cost the turn its cards
            return False
        hit = task in done and not task.cancelled()
        logger.info(
            "shop_async: resolve %s (deadline=%.1fs)",
            "hit" if hit else "miss — revealing with Google links, patch to follow",
            deadline,
        )
        return hit

    async def await_pending_shop(self, timeout: float = 20.0) -> list:
        """Harness option-a: await the in-flight shop search, return its products, and
        CONSUME the pending slot (so the next turn won't re-narrate). Returns [] on
        timeout / error / none."""
        pending = self._pending_shop
        self._pending_shop = None
        if not pending:
            logger.info("shop_async: await_pending_shop — no pending search")
            return []
        ready = pending.get("products") is not None
        logger.info("shop_async: await_pending_shop entered (products_ready=%s)", ready)
        if ready:
            return [] if pending.get("error") else pending["products"]
        task = pending.get("task")
        if task is None:
            return []
        try:
            products = (await asyncio.wait_for(task, timeout=timeout)) or []
            logger.info("shop_async: await_pending_shop awaited -> %d products", len(products))
            return products
        except Exception as e:
            logger.warning("shop_async: await_pending_shop failed/timed out: %r", e)
            return []

    async def peek_pending_shop(self, timeout: float) -> list | None:
        """Board R3 P0 (same-turn delivery): bounded peek at the in-flight background shop
        search WITHOUT consuming or cancelling it. Returns the products if the search finished
        within `timeout`, else None (still in-flight / errored / no pending slot).

        Deliberately uses asyncio.wait (not asyncio.wait_for): wait_for CANCELS the task on
        timeout, which would kill the background fallback that _narrate_pending_shop narrates
        on a later turn. asyncio.wait leaves the task running. It also does NOT clear
        self._pending_shop — the caller consumes the slot (via _drop_pending_shop) only AFTER
        narration returns, so a narration failure leaves the completed result intact for the
        next-turn fallback."""
        pending = self._pending_shop
        if not pending or timeout <= 0:
            return None
        task = pending.get("task")
        if task is None:
            return None
        done, _ = await asyncio.wait({task}, timeout=timeout)  # non-cancelling
        if task in done and not pending.get("error"):
            products = pending.get("products") or []
            logger.info(
                "shop_async: peek_pending_shop hit inflight_ms=%d -> %d products",
                round((time.monotonic() - pending.get("fired_at", 0.0)) * 1000),
                len(products),
            )
            return products  # non-consuming read; caller clears the slot post-narration
        logger.info(
            "shop_async: peek_pending_shop miss (still in-flight after %.1fs) — bridging",
            timeout,
        )
        return None

    async def resolve_pending_shop_for_harness(self, user_input: str, timeout: float = 20.0) -> dict:
        """Harness immediate-mode (board #20/#23): await the background search AND narrate
        the products, so the harness `response` is the product narration (not the canned
        bridge) — keeping the pre-async grading contract. Consumes the pending slot.
        Returns {"products": [...], "response": narration|None}."""
        pending = self._pending_shop
        if not pending:
            return {"products": [], "response": None}
        query = pending.get("query", "")
        budget_max = pending.get("budget_max")
        narrate_count = pending.get("narrate_count")
        over_cap = bool(pending.get("over_cap"))
        products = await self.await_pending_shop(timeout=timeout)  # consumes the slot
        if not products:
            self.state.shop_search_empty = True  # board commerce P2/P3 (harness parity)
            return {"products": [], "response": None}
        narrated = await self._narrate_shop_products(
            query, budget_max, products, user_input, count=narrate_count, over_cap=over_cap
        )
        # Board R3 P1 issue #1/#2: process_user_request already recorded THIS turn with the
        # canned bridge (add_to_history ran before resolve). Since the narration is what
        # actually shipped, rewrite the last history entry so the coaching model on later
        # turns sees the products it narrated — not a bridge it "said" but then superseded.
        # Without this the follow-up turn ("what did you find?") reads the bridge in history,
        # believes nothing was delivered, and refills from training-data brands.
        resp = narrated.get("response")
        history = getattr(self.state, "conversation_history", None)
        if resp and history and history[-1].get("user") == user_input:
            history[-1]["mira"] = resp
        return {"products": products, "response": resp}

    def _timeout_keep_shop_products(self) -> dict | None:
        """The products a timed-out shop turn already has, as a handler-style result. Never raises.

        None when there is nothing to keep -- no slot, no products yet, or a slot the bridge path
        has already delivered (`cards_delivered` / `narrated`), which must not be shown twice.

        A PLAIN REVEAL, NOT A NARRATION: the narration is the thing that ran out of time. Same
        shape and same trade as the text door's narration-failure fallback -- the cards ship, the
        P5 auto-offer and `last_shop_products` stash do not -- and the slot is consumed so the next
        turn does not narrate these same products a second time.
        """
        try:
            pending = getattr(self, "_pending_shop", None)
            if not pending or pending.get("cards_delivered") or pending.get("narrated"):
                return None
            products = pending.get("products") or []
            if not products:
                return None
            query = pending.get("query") or "that"
            budget_max = pending.get("budget_max")
            self._drop_pending_shop()
            logger.info("shop_async: handler timed out with %d products in hand -- shipping them plain", len(products))
            from controller.handlers.chat_handlers import _closest_brand, _ensure_brand_lead

            return {
                "response": _ensure_brand_lead("That took longer than it should.", _closest_brand(products))
                if _closest_brand(products)
                else f"That took longer than it should. Here's what I found for {query}.",
                "data": {"products": products, "query": query, "budget_max": budget_max},
            }
        except Exception:  # noqa: BLE001 -- a salvage must never make the timeout worse
            logger.warning("shop_async: timeout salvage failed", exc_info=True)
            return None

    def _drop_pending_shop(self) -> None:
        """Cancel an in-flight background shop search (reset / eviction / session end).
        No-op if absent or already done."""
        pending = getattr(self, "_pending_shop", None)
        if pending is not None:
            task = pending.get("task")
            if task is not None and not task.done():
                task.cancel()
        self._pending_shop = None

    async def _narrate_pending_shop(self, user_input: str, intent: str | None) -> dict | None:
        """Board #20 Phase 2. If a background shop search is READY and this turn's intent
        is narration-compatible, narrate the products and consume the pending slot. Returns
        a handler-style dict, or None to let the normal turn proceed."""
        pending = self._pending_shop
        if not pending:
            return None
        if pending.get("narrated"):
            # Already spoken on delivery (bridge path): the phone said her real sentence about
            # these exact products through sendAssistantInput. Saying it again next turn is the
            # repetition this path exists to avoid. Checked before anything else — a slot that has
            # been spoken is finished regardless of this turn's intent.
            logger.info("shop_async: slot already narrated on delivery — not repeating")
            self._pending_shop = None
            return None
        if intent in self._NARRATION_DEFER_INTENTS:
            return None  # this intent gets its own answer; products wait a turn
        task = pending.get("task")
        if pending.get("deferred_text") and pending.get("products") is None and task is not None and not task.done():
            # The text door promised these on the next message. Give an almost-landed search a
            # short wait rather than answer without the cards it said were coming.
            try:
                await asyncio.wait({task}, timeout=5.0)
            except Exception:  # noqa: BLE001 — a wait must never cost the turn
                pass
        if pending.get("products") is None and (task is None or not task.done()):
            # Board commerce R2 P4 Fix B: the hallucination-window precondition — a
            # narration-compatible turn arrived while the search is still in flight, so
            # the normal coaching handler runs without products (guarded prompt-side by
            # commerce_search_pending). Logged with a stable token so the real-world race
            # frequency is measurable before tuning any bounded-await mitigation.
            logger.info(
                "shop_async: shop_pending_inflight_ms=%d intent=%s query=%r — coaching turn proceeds without products",
                round((time.monotonic() - pending.get("fired_at", 0.0)) * 1000),
                intent,
                pending.get("query", ""),
            )
            return None  # still in flight — narrate on a later turn

        from utils.config import EURA_SHOP_PENDING_TTL_SEC

        _age_sec = time.monotonic() - pending.get("fired_at", 0.0)
        if _age_sec > EURA_SHOP_PENDING_TTL_SEC:
            # Board commerce R2 P4 Fix B: the TTL drop was silent — log it so lost
            # results are visible.
            logger.info(
                "shop_async: shop_pending_ttl_dropped age_s=%d query=%r — results never narrated",
                round(_age_sec),
                pending.get("query", ""),
            )
            self._pending_shop = None  # stale prices/listings — drop without narrating
            # Board commerce R2 P4 (loss-path guardrail): once the slot is dropped,
            # shop_search_pending reads False and the anti-confab guardrail turns off
            # — a later "what did you find?" would be free to confabulate. Reuse the
            # existing empty-search flag (identical coaching behavior: "no results to
            # report; frame brands as your own directional advice") so the guardrail
            # persists past the drop. Mirrors the async-empty branch below (:1583).
            # The shop_pending_ttl_dropped log token keeps the empty-vs-lost telemetry
            # split. This fires same-turn: _narrate returns None -> the coaching handler
            # runs next and _build_coaching_context reads the flag.
            self.state.shop_search_empty = True
            return None

        query = pending.get("query", "")
        budget_max = pending.get("budget_max")
        narrate_count = pending.get("narrate_count")  # board commerce P4
        over_cap = bool(pending.get("over_cap"))
        # Prefer the callback-stashed list, but if the task finished THIS tick before its
        # done-callback ran (task.done() True, products still None), read the result
        # directly so a successful search isn't mis-deflected as empty.
        products = pending.get("products")
        if products is None and task is not None and task.done() and not task.cancelled():
            try:
                products = task.result() or []
            except Exception:
                products = []
                pending["error"] = True
        products = products or []
        self._pending_shop = None  # consume

        _report = pending.get("report") or {}

        if pending.get("error") or not products:
            # Async path empty (board commerce P2/P3): the background search resolved to
            # zero after all attempts. Flag it so a later coaching turn can address it.
            self.state.shop_search_empty = True
            return {
                "response": f"Couldn't pull anything clean for {query} — want to tweak it, different budget or style?",
                "data": {"shop_narrated": True, "query": query},
            }
        # Hand the miss report to the narrator so she LEADS with what she could not find rather
        # than apologising after the picks.
        self.state.shop_result_misses = _report.get("misses") or {}
        self.state.shop_result_unverified = _report.get("unverified") or {}
        # ALREADY ON SCREEN? THEN SHE IS TALKING ABOUT SOMETHING HE CAN SEE.
        #
        # With EURA_SHOP_PUSH_ON_COMPLETE the cards arrive the moment the search finishes, so by
        # the time this narration runs he may have been looking at them for a while — up to
        # EURA_SHOP_PENDING_TTL_SEC. Opening with "Found a few" describes an arrival that already
        # happened. Told as a fact about the turn rather than as a tone instruction; she knows how
        # to refer back to something in her own voice.
        _already_up = bool(pending.get("cards_delivered"))
        if _already_up:
            self.state.shop_cards_already_shown = True
        narrated = await self._narrate_shop_products(
            query, budget_max, products, user_input, count=narrate_count, over_cap=over_cap
        )
        if isinstance(narrated.get("data"), dict):
            narrated["data"]["shop_narrated"] = True
            # DO NOT PUSH THEM TWICE. `generate_live_response` pushes whatever is in
            # data["products"], and the delivery above already put these exact cards on screen.
            # Dropping the key here rather than filtering at the door keeps the "who owns the
            # push" question answered in one place.
            if _already_up:
                narrated["data"].pop("products", None)
        return narrated

    # Recent within-session turns to surface to the coaching LLM. conversation_history
    # holds the last 5 exchanges (10 messages); long Eura replies are truncated since
    # the full text was already spoken — the window just needs enough for context.
    _HISTORY_WINDOW_EXCHANGES = 5
    _HISTORY_RESPONSE_TRUNCATE = 500

    def _recent_conversation_block(self) -> str:
        """Format the last few this-session turns as a labeled transcript for the
        coaching prompt, so Claude can reference what was already discussed (e.g.
        not re-ask "what's your vibe?" after the user answered). Returns "" on the
        first turn. Within-session only — cross-session recall is the memory layer's
        job (Tier 1 / taste identity), not this window.
        """
        history = getattr(self.state, "conversation_history", None) or []
        window = history[-self._HISTORY_WINDOW_EXCHANGES :]
        if not window:
            return ""
        lines = []
        for ex in window:
            user_text = (ex.get("user") or "").strip()
            eura_text = (ex.get("mira") or "").strip()
            if len(eura_text) > self._HISTORY_RESPONSE_TRUNCATE:
                eura_text = eura_text[: self._HISTORY_RESPONSE_TRUNCATE] + "…"
            if user_text:
                lines.append(f"User: {user_text}")
            if eura_text:
                lines.append(f"Eura: {eura_text}")
        block = "\n".join(lines)
        logger.info(
            f"[PIPELINE] stage=history_inject | session={self.state.session_id} | user={self.user_id} | "
            f"turns={len(window)} | chars={len(block)}"
        )
        return block

    #: A14 — whether this user has a real color analysis on file. Derived where the
    #: profile is read and stashed here because the post-processing chain runs OUTSIDE
    #: the handler that builds the coaching context and cannot see it. False is the safe
    #: default: it makes the detector NOISIER, never silent, so a missing profile
    #: cannot quietly disable the check.
    _has_color_analysis: bool = False
    #: E1.1 — state that grounds a claim about his BODY. Distinct from the palette.
    _has_body_facts: bool = False

    #: P0-1 — did THIS turn change which occasion we are talking about? Class-level
    #: default so every path that never reaches `_observe_user_item_state` (canned
    #: replies, early returns, tests constructing a bare controller) reads False
    #: rather than raising inside the rewriter chain — the same failure shape the J4
    #: guard commit fixed, where an unguarded attribute became "I'm having a
    #: temporary hiccup" four frames from anything that looked related.
    _occasion_changed_this_turn: bool = False

    def _knowledge_intent(self) -> str | None:
        """The intent the fashion-knowledge selector should gate on. Read by nothing else.

        Returns `shop_for_item` when this turn is shopping regardless of how it was classified,
        otherwise the classified intent unchanged. Two tells, both facts about the turn rather
        than guesses about the sentence:

        * the classifier's own shop intercepts fired (`shop_offer_confirm` / `bridge_followup`),
          which is how a bare "Yes find me some" becomes `general_chat` on purpose;
        * a shop search is actually in flight or has landed this turn (`_pending_shop`).

        The second is the load-bearing one — whatever the classifier decided, a turn that fired a
        product search is a turn about clothes, and answering it with the fashion layer off is
        the defect this exists to close.
        """
        intent = (getattr(self, "_pipeline_metrics", {}) or {}).get("intent")
        if intent == "shop_for_item":
            return intent
        params = (getattr(self, "_pipeline_metrics", {}) or {}).get("params") or {}
        if isinstance(params, dict) and (params.get("shop_offer_confirm") or params.get("bridge_followup")):
            return "shop_for_item"
        if getattr(self, "_pending_shop", None):
            return "shop_for_item"
        return intent

    def _deictic_subject(self, user_input: str = "") -> str | None:
        """The garment a bare deictic points at, when she holds a read to point it at.

        V4 gap 2. Returns None unless BOTH halves hold — see the `deictic_subject` key in
        `_build_coaching_context` for why each is required. Never raises: a continuity hint
        must never cost the turn.
        """
        try:
            from controller.coaching_keywords import points_at_the_previous_subject

            if not points_at_the_previous_subject(user_input or ""):
                return None
            if not getattr(self.state, "get_verdict", lambda: None)():
                return None
            subject = (getattr(self.state, "last_garment_subject", None) or "").strip()
            return subject or None
        except Exception:  # noqa: BLE001 — continuity must never cost the turn
            return None

    def _frames_seen_count(self) -> int:
        """How many photos have landed this session. Never raises.

        `int(...)` ON THE COACHING PATH IS NOT SAFE, and this dict literal is not inside a try.
        `camera_frames_seen` is typed `int` on `SessionState` and the single writer increments
        it, so in production it is always a number -- but a non-numeric value here raises
        ValueError and COSTS THE WHOLE TURN, and every other reader of this field in this file
        guards it (`detect_unsighted_visual_claims` isinstance-checks it, and rejects a bool
        besides). An unguarded conversion on the critical path is the mirror of the defect this
        round opened with: there a swallowed exception disabled a mechanism silently, here an
        unswallowed one would take the turn down loudly.
        """
        try:
            raw = getattr(self.state, "camera_frames_seen", 0) if self.state else 0
            if isinstance(raw, bool) or not isinstance(raw, int):
                return 0
            return max(0, raw)
        except Exception:
            return 0

    def _s5_corrections(self, user_input: str = "") -> dict[str, str]:
        """S5 -- every anatomy fact he has stated or corrected this session. Never raises.

        Accumulated across the session rather than read off the current turn: he says it once,
        at T2, and she has to still be right about it at T5. The later statement wins, which is
        what makes it a CORRECTION rather than a growing pile of contradictions.
        """
        try:
            iss = self.fsm.in_session_state if self.fsm else {}
            led = _ledger.load(iss)
            out: dict[str, str] = {c.field: c.value for c in led.corrections}
            # THE LEDGER IS THE STORE, NOT `conversation_history`, AND THAT IS THE WHOLE POINT.
            #
            # The first version re-derived this from the history every turn. `add_to_history`
            # trims to five exchanges, so a correction stated at T2 is GONE by T8 -- and the
            # docstring above promises it survives. Every pack in the wave is six turns or
            # fewer, so nothing measured it, which is the same shape as the turn-counter defect
            # this round opened with: correct through turn 6, silently wrong after.
            #
            # `constraint_ledger.Correction` exists to hold exactly this. History is still read
            # once, to catch anything stated before the ledger started recording.
            for h in self.state.conversation_history or [] if self.state else []:
                out.update(_anatomy_corrections(h.get("user", "")))
            fresh = _anatomy_corrections(user_input or "")
            out.update(fresh)
            for field_name, value in fresh.items():
                _ledger.correct(
                    led, field_name, value, _ledger.CORRECTS_ANATOMY, getattr(self.state, "turns_elapsed", 0) + 1
                )
            if fresh:
                _ledger.save(iss, led)
            return out
        except Exception:
            return {}

    def _s3_unanswered(self) -> dict[str, int]:
        """S3 -- what she has asked about and not been told. Never raises.

        Reads the history she already keeps rather than a new structure: `conversation_history`
        holds her turn and his reply side by side, which is exactly the alignment
        `unanswered_topics` wants. The window is five exchanges, and S3 fires on the second
        turn a question is still open, so the truncation cannot reach it.
        """
        try:
            hist = self.state.conversation_history or [] if self.state else []
            eura = [h.get("mira", "") for h in hist]
            user = [h.get("user", "") for h in hist]
            # His reply to her turn i is the user half of exchange i+1, so shift by one.
            return _unanswered_topics(eura, user[1:] + [""])
        except Exception:
            return {}

    async def _build_coaching_context(self, user_input: str = "") -> dict:
        """Assemble full context dict for the coaching prompt.

        This is the bridge between session state and the coaching prompt.
        Tier 1 memory is loaded lazily on first call per session.
        cv_context is picked up from self._current_cv_context (set by process_user_request).
        """
        # T4 — STAGE ATTRIBUTION ON THE REAL PATH, NOT IN A PROBE.
        #
        # I6 localised ~2,700ms inside this function that nothing times, and the last
        # attempt to attribute cold-turn-1 latency produced the retracted 765ms claim
        # — a number the PROBE created by calling two things serially that production
        # already runs concurrently. So the timers go here, in the code that actually
        # runs, and the report is written off a live turn rather than a reconstruction.
        #
        # Cost is one `time.monotonic()` per stage on a path that already makes
        # multiple network calls. Read via `LAST_CONTEXT_TIMINGS`.
        _t_ctx = time.monotonic()
        LAST_CONTEXT_TIMINGS.clear()
        _t_stage = [_t_ctx]

        def _mark(stage: str) -> None:
            """Milliseconds THIS STAGE took, plus a running `total`.

            IT USED TO RECORD CUMULATIVE-FROM-START and call that a per-stage number, which
            is what `diagnostics.context_timings` has always promised in its docstring and
            never delivered. CD read `enrichment_await 487.4` off a live probe as a stalled
            background task; it was 487ms of EVERYTHING BEFORE IT plus the await, on a turn
            that took 5.8s. The name said one thing, the value meant another, and the only
            way to get the stage's own cost was to subtract its neighbour by hand.

            `total` carries the cumulative figure the old values were, so nothing that wanted
            the wall-clock has to reconstruct it.
            """
            now = time.monotonic()
            LAST_CONTEXT_TIMINGS[stage] = round((now - _t_stage[0]) * 1000, 1)
            LAST_CONTEXT_TIMINGS["total"] = round((now - _t_ctx) * 1000, 1)
            _t_stage[0] = now

        await self._ensure_tier1_loaded()
        _mark("tier1_await")
        # Threaded on a cold cache, then read sync. `_get_cached_user_profile` is two
        # DB round-trips (get_user + get_user_style_preferences) and ran on the loop —
        # under 5 concurrent sessions the foreground reads on this path froze the loop
        # for 18.9s cumulative, max 5.6s in one stretch, and pushed the median turn from
        # 3.6s to 11.4s. Reuses the existing seam rather than adding a second thread hop.
        await self._ensure_user_profile_cached()
        profile = self._get_cached_user_profile() or {}
        _mark("profile")
        cv_context = getattr(self, "_current_cv_context", None)
        # A12 — computed once, read by two context keys below.
        _stated, _stated_last = self._outfit_stated_turns()

        # Await the Tavily enrichment task (fired at step 0) with its remaining
        # budget. Latest-possible await point → maximum parallel overlap. Awaits
        # once per turn, then caches; returns None on timeout/error/empty.
        if getattr(self, "_enrichment_task", None) is not None:
            # 2026-05-27: Fix 10 — brand queries get the longer 6s budget so
            # niche brands (Samuel Zelig, etc.) don't drop into Haiku
            # hallucination territory. Trend/celebrity stay at 4s.
            _etype = getattr(self, "_enrichment_type", None)
            _deadline = BRAND_ENRICHMENT_DEADLINE_SEC if _etype == "brand" else ENRICHMENT_DEADLINE_SEC
            self._sourced_context = await await_web_enrichment(
                self._enrichment_task,
                getattr(self, "_enrichment_fired_at", time.monotonic()),
                deadline=_deadline,
            )
            self._enrichment_task = None
            # 2026-05-26: [PIPELINE] record whether a usable enriched result came
            # back in time. The condition-1 trigger detail (triggered-but-unusable
            # vs not-triggered) is in the stage=enrichment_fire line.
            _m = getattr(self, "_pipeline_metrics", None)
            if isinstance(_m, dict):
                _m["enrichment_available"] = self._sourced_context is not None
        _mark("enrichment_await")

        # 2026-06-03: brevity-tier signal. Has a SUBSTANTIVE (knowledge/coaching)
        # turn already happened this session? Computed from PRIOR turns only —
        # add_to_history runs after prompt-build (process_user_request step 4),
        # so the current turn is NOT yet in conversation_history here. eura_persona
        # combines this with _primary_intent to give the FIRST substantive turn the
        # roomy length cap and every later substantive turn the tight cap. The
        # "substantive" set is shared with the A4 density detector (one definition).
        _mark("pre_return")
        _metrics = getattr(self, "_pipeline_metrics", None)
        if isinstance(_metrics, dict):
            _metrics["context_timings"] = dict(LAST_CONTEXT_TIMINGS)
        try:
            from services.observability import turn_record

            turn_record.note(context_timings=dict(LAST_CONTEXT_TIMINGS))
        except Exception:  # pragma: no cover - telemetry never gates coaching
            pass
        _prior_substantive_turn = _history_has_substantive_intent(getattr(self.state, "conversation_history", None))
        # A14 — derived here, where the profile is in hand, and stashed on the controller
        # because the post-processing chain runs OUTSIDE the handler that builds this
        # dict. The detector reads the attribute, not this return value.
        _palette = profile.get("color_palette") if isinstance(profile.get("color_palette"), dict) else {}
        self._has_color_analysis = any(_palette.get(k) for k in ("season", "season_type", "undertone", "best_colors"))
        # E1.1 — DOES ANY STATE SUPPORT A CLAIM ABOUT HIS BODY? A separate question from
        # the palette, and conflating them is how a gate stops gating: knowing his season
        # says nothing about his build.
        #
        # `body_notes` is a FLAT key on known_facts, not nested under identity — the same
        # shape as `occupation`, and reading it from the wrong level would silently make
        # every warm run look ungrounded.
        #
        # DISTILLED PRIOR SESSIONS COUNT, per CD board #29 on Tier 1. She has coached him
        # before; refusing to let her cite it is the opposite of the compounding
        # relationship. `taste_identity` deliberately does NOT count: a taste anchor is
        # evidence about what he LIKES, never about his frame, and admitting it would
        # licence "you've got the tall lean frame for it" from a style label.
        from controller.look_state import subject_is_third_party

        # B1 — RE-STAMP THE CLOSET ON THE TURN OBSERVATION NOW THAT IT IS KNOWN. See
        # `persona_client.set_turn_owns`: the observation is set at the top of the turn, before
        # tier1 memory is guaranteed loaded, so the ownership arm was reading an empty closet and
        # silently taking its "no state, no claim" branch on exactly the turns the defect occurs.
        try:
            from services.llm.persona_client import set_turn_owns

            set_turn_owns(_owns_for_gate(self))
        except Exception:  # noqa: BLE001 — a gate must never cost the turn
            logger.debug("B1: closet unavailable for the ownership arm", exc_info=True)

        # G2 — SOURCES 3 AND 4, stamped here for exactly B1's reason: this is the first point in
        # the turn where Tier 1 is guaranteed loaded. Source 3 is what he said EARLIER this
        # session (the current turn is already on the observation as `said`); source 4 is the
        # distilled sessions Tier 1 carries.
        #
        # WITHOUT SOURCE 4 THE ARM SUPPRESSES THE MEMORY FEATURE. A garment established in
        # session 1 and referenced in session 3 reads as an invention to anything that only
        # knows the closet, and G2 would re-roll the behaviour distillation was built to enable.
        # `probes/g1_source4_falsifier.py` is the proof, and it fails with this line removed.
        try:
            from services.llm.persona_client import set_turn_memory

            _hist = history_said_from(getattr(self.state, "conversation_history", []) or [])
            # C2 — HER OWN RECENT TURNS, so the gate can find the qualifying question this turn
            # is answering. Sequence-scoped by nature: nothing in one sentence says whether the
            # question before it was answered.
            _hers = [
                (m.get("mira") or "")
                for m in (getattr(self.state, "conversation_history", []) or [])
                if isinstance(m, dict) and m.get("mira")
            ][-6:]
            set_turn_memory(
                her_recent=_hers,
                history_said=_hist,
                tier1={
                    "recent_sessions": (self._tier1_memory or {}).get("recent_sessions", []),
                    "last_session_summary": (self._tier1_memory or {}).get("last_session_summary"),
                    "wardrobe_knowledge": (self._tier1_memory or {}).get("wardrobe_knowledge", []),
                },
            )
        except Exception:  # noqa: BLE001 — a gate must never cost the turn
            logger.debug("G2: session memory unavailable for the invention arm", exc_info=True)

        _kf = profile.get("known_facts") if isinstance(profile.get("known_facts"), dict) else {}
        self._has_body_facts = bool(
            _kf.get("body_notes")
            or (self._tier1_memory or {}).get("recent_sessions")
            # HUMAN-1, TURN-SCOPED. The ruling is dark on PHOTO TURNS, not dark for the rest
            # of the session once a photo has landed — the licence is that she can see him now.
            # `camera_frames_seen` is a session-lifetime counter and reading it here would take
            # the arm dark on every later text turn, which is the gap the arm exists to close.
            # B3 -- BUT ONLY IF THE FRAME IS HIM. The HUMAN-1 licence is "she can see him
            # now"; a `screen_photo_third_party` turn satisfies `frame_seen_this_turn` with a
            # photo of his FRIEND and takes the body arm dark just the same, so an invented
            # body claim about the user ships licensed by somebody else's photo. Same rule the
            # closet-ingest refusal reads, so the two cannot drift apart.
            or (
                getattr(self.state, "frame_seen_this_turn", False)
                and not subject_is_third_party(getattr(self.state, "get_verdict", lambda: None)())
            )
        )
        return {
            # Reasoner verdict for the outfit in play, or None (board #381). Session-lived; set by
            # the harness seam / later the Visual-QA MMS reroute via state.set_verdict. None on every
            # normal turn today (nothing populates it), so the fork route stays on the prod path and
            # coaching is byte-identical — the plumbing is inert until a verdict actually flows.
            # V4 gap 2 — THE GARMENT A DEICTIC POINTS AT, ON A TURN THE FORK DOES NOT REACH.
            #
            # `TARGET_CONTINUITY_RULE` had exactly one injector, `compose_follow_up_rule`, whose
            # only callers are the two follow-up injections in `selection_handlers` — both behind
            # the reasoner fork. The measured turn is `shop_cam_worth_it` T2, and the run
            # artifacts say `verdict_active: false` on it in BOTH the failing and the answering
            # run while the verdict is still HELD (same frame hash, disposition yes). So the only
            # thing that could carry the referent never ran on the only turn that needed it —
            # family 21, the repair sitting upstream of the instrument it serves. T3 is
            # `verdict_active: true` and answers about the shirt fluently, which is the control.
            #
            # NARROW ON PURPOSE, both halves required. A HELD VERDICT, because she should only
            # assert what "it" is when she actually has a read to assert it from; and a DEICTIC
            # POINTER, because carrying a garment into a turn that merely contains the word "it"
            # is the failure `inherited_subject` calls worse than the one being fixed.
            #
            # `last_garment_subject` is already advanced for this turn — `advance_target_subject`
            # runs at the top of `process_user_request`, long before this — so this reads the
            # inherited value rather than recomputing it, and there is still one writer.
            "deictic_subject": self._deictic_subject(user_input),
            "verdict": getattr(self.state, "get_verdict", lambda: None)(),
            # The photo that verdict was computed for (board #484 Q1). The narrator compares it to
            # the frame in hand and falls back to prod on a mismatch. getattr-guarded like the line
            # above: bare SimpleNamespace mocks in older tests have neither method.
            "verdict_frame_hash": getattr(self.state, "get_verdict_frame_hash", lambda: None)(),
            # The photo she is looking at RIGHT NOW, so the reasoned-turn section can check the
            # held verdict describes it (board #3 / #484 Q1). Without this the section gate has a
            # verdict's frame hash and nothing to compare it against.
            #
            # GUARDED ON THE FRAME, NOT ON THE METHOD. _frame_hash is a mixin method that always
            # exists, but it dereferences self.state.current_frame — and _build_coaching_context
            # runs on every turn, including under the SimpleNamespace state doubles in
            # tests/test_shop_async.py which have no such attribute. No frame also means no hash to
            # compare, so short-circuiting here is the honest answer and not just a guard.
            "current_frame_hash": (self._frame_hash() if getattr(self.state, "current_frame", None) else None),
            "camera_active": self.camera_active,
            # Camera capability, as reported by the phone. She has no other way to know whether she
            # CAN look, or whether they've already told her no — and offering a look that can't
            # happen (or isn't wanted) is exactly how she stops feeling like a friend.
            "camera_available": getattr(self.state, "camera_available", True),
            "camera_declined": getattr(self.state, "camera_declined", False),
            # A10 — she has already asked once this session. Max one invite is an
            # acceptance criterion; this is the prompt's half, the deterministic cut in
            # `_take_camera_marker` is the half that holds when the prompt does not.
            "camera_already_invited": bool(getattr(self.state, "camera_invited_this_session", False)),
            "camera_open": getattr(self.state, "camera_open", False),
            # Pass 5C — full (untruncated) this-session Eura-turn count for the
            # 5C.1/5C.2 injection depth cap. recent_conversation is windowed to 5
            # exchanges so it can't measure "6+ turns"; this additive key can.
            "session_turn_count": len(getattr(self.state, "conversation_history", []) or []),
            # Board commerce P2/P3: the most recent shop turn returned zero products after
            # all search attempts. Surfaced so the narration prompt can address an empty
            # result instead of going silent. Reset to False at the start of each shop turn.
            "shop_search_empty": getattr(self.state, "shop_search_empty", False),
            # The brand she was asked for and could not reach. NOTHING READS THIS YET, and saying
            # so is the point of the comment: the `commerce_brand_unreachable` prompt section it
            # was wired for lives in prompts/eura_coaching_system.py, which is on the
            # do-not-modify-without-explicit-ask list, and it turned out not to be needed —
            # measured with `commerce_active` fully rendered, Eura leads with the miss under the
            # existing NEVER-BACKTRACK rule without a carve-out. The spoken line is produced
            # deterministically by the handler instead.
            #
            # Kept because it costs nothing and it is the hook if that section is ever added; an
            # unread key is inert (sections are gated by name, the dict is never dumped into the
            # prompt). Delete it rather than leave it claiming to do something it does not.
            "shop_brand_unreachable": getattr(self.state, "shop_brand_unreachable", None),
            # Board Problem 7 — purchase facilitation. products_shown gates the commerce_purchase
            # prompt section (only rendered when picks were narrated on a prior turn and not yet
            # superseded); shop_products carries the compact stash so the section can read back
            # retailer + price deterministically (not from trimmable history) and resolve anaphora
            # like "the first one". Both derive from the SAME state read so the gate and the data
            # can't diverge (a rendered section with an empty list).
            "products_shown": bool(getattr(self.state, "last_shop_products", None)),
            "shop_products": getattr(self.state, "last_shop_products", []) or [],
            # Board commerce R2 P4 Fix A: a fired product search hasn't been narrated yet
            # (still in flight, or ready but this turn's intent deferred it). True here means
            # _narrate_pending_shop declined this turn — the coaching prompt must not present
            # products as found. Consumed/cleared slots read as False.
            "shop_search_pending": getattr(self, "_pending_shop", None) is not None,
            # Board commerce P4 — how many products the current shop turn intends to narrate
            # (default 3; an explicit user-requested 1-5). Informational for the coaching prompt;
            # the operative count control is the narration user_msg in _narrate_shop_products.
            "product_count": getattr(self.state, "shop_product_count", 3),
            "occasion": self.fsm.occasion if self.fsm else None,
            "weather": self.state.context.get("weather"),
            "current_season": self.state.context.get("calendar_season", "unknown"),
            "user_color_season": profile.get("color_palette", {}).get("season_type")
            if isinstance(profile.get("color_palette"), dict)
            else None,
            # THE CLAIM GATE, ON THE VOICE PATH (board #78, Phase E). It was on the CARD path
            # only, and the black frame is what that cost.
            #
            #   he : can you see it        [a near-black frame, phone in pocket]
            #   her: Yeah, got it this time — burgundy pants, black tee, denim jacket,
            #        white sneakers.
            #
            # OBSERVATION returned no garments on any turn of that run. Those four are four of
            # the six items in his SEEDED CLOSET. She read the wardrobe and spoke it as a camera
            # read. That is the Phase D governing defect on a frame with no pixels in it.
            #
            # `may_claim_outfit` fired correctly the whole time -- `_maybe_reference_cards`
            # logged look_forbids_claims and the card was suppressed. The prompt still said
            # "What you see (CV output): ..." and handed her the list. So the predicate was
            # right, reached one surface, and the other surface is the one that talks.
            #
            # THE FIX REMOVES A FALSE PREMISE, IT DOES NOT EDIT HER WORDS. Deleting garments
            # out of a generated line is the A3 trap in this round's own P0 list. This says:
            # on a look that may not be claimed about, there is nothing she SAW, so the block
            # renders its own "nothing" branch and the closet cannot arrive labelled as sight.
            #
            # `closet_matched` and `cold_identified` go with it. Both are annotations ON the
            # cv_output list -- "of these, already his" -- and an ownership note about a list
            # that is not there is worse than no note.
            **self._sight_context(cv_context),
            "aesthetic_fingerprint": profile.get("style_dna", {}),
            "color_palette": profile.get("color_palette", {}),
            # Pinterest onboarding signals + explicit dislikes — previously
            # only the scoring prompt saw these. Coaching voice now gets them
            # too so "Eura knows me" extends past the broad aesthetic to the
            # specific references and avoids the user gave at onboarding.
            "style_preferences": profile.get("style_preferences") or {},
            "dislikes_constraints": profile.get("dislikes_constraints") or {},
            # Color is TWO distinct signals kept apart on purpose (eura-board
            # #42->#43): `color_palette` above is the selfie color ANALYSIS
            # (undertone/season/best_colors — what flatters him), while
            # `color_preferences` is stated PREFERENCE (gravitates_toward/avoids —
            # what he likes, from Pinterest/quiz/conversation). The coaching prompt
            # renders both as separate lines; the divergence is intended signal.
            "color_preferences": profile.get("color_preferences") or {},
            "gender_preference": profile.get("gender_preference"),
            "items_mentioned_this_session": (self.fsm.in_session_state.get("items_mentioned", []) if self.fsm else []),
            "decisions_made": (self.fsm.in_session_state.get("decisions_made", []) if self.fsm else []),
            # A3 — gates the `conversation_closed` section. Session-sticky: once he has
            # closed, every later turn stays closed unless he asks something real, which
            # the section itself handles ("if they ask something real, they've reopened").
            "user_closed": bool(self.fsm and self.fsm.in_session_state.get("closed_at_turn")),
            # E2 — the outfit is settled. Distinct from `user_closed`: no new garment,
            # accessory, purchase or camera invite, but the conversation stays open.
            "outfit_locked": bool(self.fsm and self.fsm.in_session_state.get("locked_at_turn")),
            # GOAL 4 — this turn is a backchannel. Read off the utterance rather than off
            # session state, because it is a property of THIS turn and nothing about it
            # carries forward: the turn after "cool" may be a real question.
            "filler_turn": _is_filler_turn(user_input or ""),
            # CD4 / #197 item 4 — how many of the last three user turns gave nothing to work
            # with. Read off history plus THIS utterance, because the turn being built is the
            # one that has to stop asking. Drives the CD4 default block and suppresses CD1's
            # accessory beat: "Watch or chain. One or the other." was prescribed to a user who
            # had said "dunno / work / yeah / maybe".
            "low_info_streak": _low_info_streak(
                [h.get("user", "") for h in (self.state.conversation_history or [])] + [user_input or ""],
                [h.get("mira", "") for h in (self.state.conversation_history or [])],
            ),
            # GOAL 4 — a purchase verdict is being asked for. Both arms of it.
            "purchase_question": _is_purchase_question(user_input or ""),
            "post_purchase_doubt": _is_post_purchase_doubt(user_input or ""),
            # E4 — rows about to be locked whose identity is unresolved: he owns one
            # version and wants another, and his recap names it without saying which.
            # Read off `wants_variant` / `wants_replacement`, which were landing
            # correctly the whole time with nothing reading them at recap.
            # C1 — this turn's answer has a shelf life.
            "currency_query": _is_currency_query(user_input or ""),
            # E3 — he has told you he does not want to buy things.
            "purchase_restraint": bool(self.fsm and self.fsm.in_session_state.get("purchase_restraint")),
            "unresolved_rows": [
                f"{st.name} — he owns this one; he wants {st.wants_variant or 'a replacement'}"
                for st in _items.unresolved_recap_items(self._item_states(), self.fsm.occasion if self.fsm else None)
            ],
            # A11 — sticky, so a refusal outlives the 5-turn recent-conversation window.
            "accessory_rejected": bool(self.fsm and self.fsm.in_session_state.get("accessory_rejected")),
            # A12 — has she already put an outfit on the table, and did he ask to hear
            # it again? The two together gate `already_stated`: a recap he asked for is
            # A5 working, the same words unasked-for are a receipt.
            "outfit_already_stated": _stated,
            # A RECAP ASK DOES NOT LICENSE AN UNLIMITED NUMBER OF RECAPS. If she gave
            # the outfit on the turn immediately before, the licence is spent and this
            # turn is a confirmation — otherwise two consecutive "tell me the outfit"
            # turns produce the same list twice, verbatim, which is what the rejection
            # pack does about half the time.
            "recap_requested": asks_for_recap(user_input) and not _stated_last,
            # A11 — THE OUTFIT FOR THIS OCCASION IS SETTLED, which is not the same as
            # the SESSION being closed. "ok that's the dinner sorted" locks the dinner
            # and leaves the wedding open, so `user_closed` is correctly False — and a
            # live run answered it with "You wearing a watch or a chain with that
            # blazer?", which is the exact A11 failure ("never after lock-in").
            #
            # Keyed on the ACTIVE occasion, so steering to the still-open one reopens
            # the beat: accessories for the wedding are a fair question once the
            # wedding is what she is building.
            "occasion_locked": self._active_occasion_locked(),
            # A6 — the item-state SUMMARY (owns / rejected / needs_purchase / unengaged),
            # not the raw map: the prompt needs four labelled lines, and handing the model
            # eleven fields per garment is how a state block becomes a paragraph again.
            # `items` is the gate's presence signal.
            # CD5 / #197 item 5 — SCOPED TO THE ACTIVE OCCASION. `ItemState.occasion` has been
            # stamped on every acceptance since A6 and `recap_items(states, occasion)` has been
            # the scoped reader since A7; the summary the PROMPT reads was the unscoped one, so
            # the wedding branch inherited the dinner's confirmed blazer. Off by default.
            "item_state": _items.state_summary(
                self._item_states(),
                (self.fsm.occasion if (self.fsm and cd_on(CD5_OCCASION_SCOPED_STATE)) else None),
            )
            | {"items": list(self._item_states().keys())},
            # A7 — every occasion the session has raised, each with its status. The
            # `occasion` key above stays the ACTIVE one; this is the one that was
            # missing, and its absence is why a second occasion could only be dropped.
            "occasions": _occasions.summary((self.fsm.in_session_state.get("occasions") if self.fsm else []) or []),
            # `open_questions` HAS NEVER BEEN WRITTEN. `update_in_session_state(questions=...)`
            # has no caller anywhere in the repo, so this has been `[]` since it shipped and
            # `eura_coaching_system.py` has rendered "Open questions: []" into every coaching
            # prompt ever assembled. The structure was right and nothing filled it -- the same
            # shape as the CD5 seam, one field over. S3 fills it.
            "open_questions": (
                sorted(self._s3_unanswered())
                if s_on(S3_ONE_ASK)
                else (self.fsm.in_session_state.get("open_questions", []) if self.fsm else [])
            ),
            # S3 -- topics she has asked about and not had answered, with the ask count. Absent
            # when the flag is down, so the prompt gate reads content and never an env var.
            **({"s3_unanswered": self._s3_unanswered()} if s_on(S3_ONE_ASK) else {}),
            # S4 -- the accessory categories HE named, as he named them. Absent when the flag
            # is down or he named none, so the gate reads content rather than an env var.
            **(
                {"s4_named_categories": _named_categories(user_input)}
                if (s_on(S4_PREFERENCE_SCOPE) and _named_categories(user_input))
                else {}
            ),
            # S1 -- the garments that are locked, as she said them, for the active occasion.
            # Absent when the flag is down or nothing is locked, so the gate reads content.
            **(
                {
                    "s1_locked": [
                        g.phrase
                        for g in _ledger.locked_for(
                            _ledger.load(self.fsm.in_session_state if self.fsm else {}),
                            self.fsm.occasion if self.fsm else None,
                        )
                    ]
                }
                if s_on(S1_LOCK_CONTRACT)
                else {}
            ),
            # S5 -- what he has corrected about his own proportions, and the value he gave.
            # Absent when the flag is down, so the section gate reads content, not an env var.
            **({"s5_corrections": self._s5_corrections(user_input)} if s_on(S5_CORRECTION_ECHO) else {}),
            # S6 -- she has not seen him THIS SESSION. Absent when the flag is down or when a
            # frame has landed, so the section gate reads content rather than an env var and
            # the same key answers "is the rule live" and "does it apply".
            **({"s6_unsighted": True} if (s_on(S6_SIGHTED_CLAIMS) and not self._frames_seen_count()) else {}),
            # Phase 3 populates these via Tier 1 memory:
            "wardrobe_knowledge": (self._tier1_memory or {}).get("wardrobe_knowledge", []),
            "last_session_summary": (self._tier1_memory or {}).get("last_session_summary"),
            "recent_sessions": (self._tier1_memory or {}).get("recent_sessions", []),
            "known_facts": (self._tier1_memory or {}).get("known_facts", {}),
            "taste_ledger": (self._tier1_memory or {}).get("taste_ledger", profile.get("taste_preferences", {})),
            # Phase A §2.4 — Tier 1 loads taste_identity; this surfaces it to
            # build_coaching_prompt, which gates the TASTE IDENTITY block on
            # confidence >= 0.5. None = never extracted (consultation gate reads).
            "taste_identity": (self._tier1_memory or {}).get("taste_identity"),
            # Is this the user's first EVER session? True for every turn of it, unlike
            # consultation_active below which is true for exactly one. getattr because
            # several tests drive this builder with SimpleNamespace doubles that never
            # ran process_user_request, and a first session is the claim that should
            # have to be earned — absent evidence, she treats them as returning.
            "is_first_session": bool(getattr(self, "_first_session", False)),
            # Distilled sessions behind this one. None = returning user, never counted
            # (the Tier 1 short-circuit answers without a COUNT). Informational: the
            # prompt gates on is_first_session, not on this.
            "session_count": getattr(self, "_distilled_session_count", None),
            # Phase A §2.6 — consultation opener flag. True ONLY on the turn
            # where the gate fired (so Eura raises the opener once and the
            # opener section is absent on all other turns).
            "consultation_active": bool(
                self.fsm
                and isinstance(self.fsm.in_session_state, dict)
                and self.fsm.in_session_state.get("_consultation_active_this_turn")
            ),
            "escalation_offered": list(self.fsm.escalation_offered) if self.fsm else [],
            "escalation_declined": list(self.fsm.escalation_declined) if self.fsm else [],
            "current_state": self.fsm.state.value if self.fsm else "idle",
            "context_gaps": "None — you know enough for now",
            # Tier 2 recalls — 0-3 distilled past sessions that the current
            # turn referenced via episodic recall phrasing.
            "recalled_sessions": getattr(self, "_tier2_recalls", []),
            # True when Tier 2 retrieval actually fired this turn (the user
            # referenced a past session). Combined with empty recalled_sessions
            # this tells the coaching prompt "the user asked but we have
            # nothing — do NOT invent."
            "tier2_attempted": getattr(self, "_tier2_attempted", False),
            # Tavily live-search enrichment result (SourcedContext | None). Read
            # by render_sourced_context_block at prompt-build time (M3); harmless
            # to carry until then.
            "sourced_context": getattr(self, "_sourced_context", None),
            # 2026-05-26: [PIPELINE] per-turn metrics dict, threaded through to the
            # coaching-prompt callees (select_knowledge, render_sourced_context_block)
            # so they can write knowledge_entries / enrichment_injected back for the
            # summary line. Internal key (leading _); ignored by build_coaching_prompt.
            "_pipeline_metrics": getattr(self, "_pipeline_metrics", None),
            "transcript": user_input,
            # Within-session rolling history (Fix 1). Rendered by get_system_prompt
            # into a RECENT CONVERSATION block; build_coaching_prompt (read-only)
            # doesn't consume this key.
            "recent_conversation": self._recent_conversation_block(),
            # 2026-05-28 (Fix B): primary intent for the knowledge selector's gate
            # (skip selection entirely on non-fashion turns).
            "_primary_intent": (getattr(self, "_pipeline_metrics", {}) or {}).get("intent"),
            # WHAT THE KNOWLEDGE SELECTOR SHOULD THINK THIS TURN IS — and ONLY the selector.
            # Mirrors `_primary_intent` except on a turn that is shopping under a social
            # classification (the bare-confirm intercept: "Yes find me some" -> general_chat, so
            # the general-chat handler answers and social mode stays armed). That turn narrated
            # products with the fashion layer off in prod. Deliberately a separate key, because
            # `_primary_intent` also drives the `not_an_outfit_turn` section, the read-delivery
            # gate, density mode and the assembly telemetry — none of which should move.
            "knowledge_intent": self._knowledge_intent(),
            # Social mode (Phase 3): the user wants to talk, not shop. Gates the
            # `commerce_cooldown` section, which REPLACES commerce_active's proactive-offer
            # exemplars — see prompts/eura_coaching_system.py.
            "social_mode": bool(getattr(self.state, "social_cooldown_turns", 0)),
            # The same value under the key the selector's `_derive_coaching_moment`
            # actually reads. Fix B originally withheld this on purpose — the note here
            # used to say "deliberately a dedicated key, not 'intent', so it does NOT feed
            # _derive_coaching_moment" — which scoped that change correctly but left
            # `intent` unset on every production turn since. The selector's whole moment
            # taxonomy hangs off it: without it `style_exploration` is unreachable,
            # `outfit_check` survives only via the camera branch (whose own docstring says
            # the intent-first rule exists precisely because camera state lags by a turn),
            # and the 1.5x domain boost is dead on ~7 of 10 representative turns. That
            # rationale is retired; the key is threaded.
            "intent": (getattr(self, "_pipeline_metrics", {}) or {}).get("intent"),
            # 2026-06-03: True if a substantive turn already happened this session
            # (prior turns only). eura_persona uses it for first-vs-later brevity tier.
            "_prior_substantive_turn": _prior_substantive_turn,
        }

    # ============================================
    # HANDLER ROUTING (Private)
    # ============================================

    async def _camera_state_line(self, intents: list, user_input: str) -> str:
        """The deterministic camera-state line for this turn, or "" when none is owed.

        WHY THIS IS NOT IN `_execute_handler`. It was, for one wave, and `ONE_OF_TWO` fired in zero
        of 33 runs because `unclear` and `clarification_response` both return before dispatch is
        reached. Turn 1 of a comparison pack classifies as `unclear`, and turn 1 is the turn the
        state exists for.

        THREE THINGS IT DEFERS TO, in order:

        1. `_RATING_FLOW_INTENTS` — their handler runs the same check with more context (a stashed
           rating, a fork verdict, the occasion gate). Pre-empting it would swap a better answer
           for a worse one.
        2. A READ IN FLIGHT — `_evidence_is_pending` is the bridge's state, and it is more specific
           than anything here: the read has not come back YET, which is not the same as a read that
           failed. Running ahead of it would put a repair in front of a turn that is about to have
           an answer.
        3. A TURN THAT IS NOT ABOUT THE LOOK — `look_state` is session-scoped, so without this an
           unrelated question three turns after a failed read gets that read's repair.

        Never raises: a repair check must never cost the turn.
        """
        try:
            from controller.coaching_keywords import asks_about_her_sight, implies_a_new_frame
            from controller.handlers.rating_handlers import camera_state_repair

            intent = intents[0].get("intent") if intents else "unclear"

            # A FRAME THAT PRODUCED NOTHING AT ALL LEAVES `look_state` AS None, AND None IS "NO
            # OPINION" RATHER THAN "NOTHING CAME BACK".
            #
            # `_record_look_state` is only reached from the reasoner's own paths. When the reasoner
            # never runs — `5a107985` and `cc18c0e9` both carry a frame and NO verdict and NO error
            # — nothing ever stamps a state, so `_look_repair` has nothing to key on and returns "".
            # That is why the black frame answered "can you not see it" with "Yeah, I can see you":
            # not a bad state, an ABSENT one.
            #
            # A frame in hand, no verdict, and nothing in flight is a read that failed. It is not
            # NO_IMAGE — the image arrived — so it takes the analysis-failure line, which is the
            # one that does not blame his photo.
            # CHECKED BEFORE THE RATING-PATH EXEMPTION, and the order is the fix. The first
            # version sat after it, so `analyze_outfit` — which the exemption skips because its
            # handler normally does this better — never reached it. Its handler cannot: `_look_repair`
            # keys on `look_state`, and the whole point of this case is that NOTHING STAMPED ONE.
            # `nonfashion_scenery` T2 then said "I can see those pieces on camera" about burgundy
            # pants and a denim jacket, ON A PHOTO OF A LAKE, with no read at all.
            #
            # An absent evidence state is a hard fact about the turn, not a question of which
            # repair is better phrased, so it outranks the exemption.
            if True:
                try:
                    from controller.look_state import LookState, repair_line

                    _has_frame = bool(getattr(self.state, "current_frame", None))
                    _has_verdict = bool(getattr(self.state, "latest_verdict", None))
                    _stamped = getattr(self.state, "look_state", None) is not None
                    if _has_frame and not _has_verdict and not _stamped and not self._evidence_is_pending():
                        logger.info("[LOOK_STATE] frame with no verdict and nothing in flight — read failed")
                        return repair_line(LookState.INVALID_MODEL_OUTPUT)
                except Exception:  # noqa: BLE001
                    logger.debug("[LOOK_STATE] unstamped-frame check skipped", exc_info=True)

            if intent in _CAMERA_STATE_HANDLED_BY_HANDLER:
                return ""
            # W1 SEAM 4 (2026-09-05) — NOT_CLOTHING MUST NOT OUTRANK AN EXPLICIT SHOP INTENT.
            #
            # `shop_for_item` is in neither exemption set, and `about_the_look` is satisfied by
            # `frame_seen_this_turn` alone -- so a sourcing question carrying a fresh frame gets
            # the outfit-check repair returned BEFORE dispatch, 150 lines above the handler loop.
            # Measured: shop_on__shop_cam_source_it T1, product-page screenshot plus "where can i
            # get this", answered "I'm not seeing an outfit here. Show me what you're wearing."
            # And at T4, after "ok, send me the link": "Still not sure what you're after. You
            # haven't named the piece yet." He named it by holding it up.
            #
            # THE CLARIFICATION MOVES, IT DOES NOT DISAPPEAR. When the read genuinely contains no
            # garment the shop handler owns the repair, and it can say what she DID see rather
            # than asking him to name a piece he is pointing at. A NOT_CLOTHING frame on a
            # non-shop turn still routes to the existing repair, which is the behaviour the
            # camera-state taxonomy exists for and the thing this must not regress.
            if intent in _CAM_PRECEDENCE_EXEMPT:
                logger.info("[LOOK_STATE] camera-state repair yields to explicit shop intent")
                return ""
            if self.modality != "text" and self._evidence_is_pending():
                return ""
            # Round 2 (P6a) — "try again" DOES mean recapture after a bad frame, so the phrase
            # test stays as it is; but a session that has never held a frame has nothing to
            # recapture. Prod 2026-09-10 logged new_frame=True on a text "Try again" after a
            # shop timeout, with the camera never opened.
            _new_frame = implies_a_new_frame(user_input) and self._frames_seen_count() > 0
            about_the_look = (
                intent in _READ_DEPENDENT_INTENTS
                or bool(getattr(self.state, "frame_seen_this_turn", False))
                or _new_frame
                or asks_about_her_sight(user_input)
            )
            logger.info(
                "[LOOK_STATE] scope | intent=%s read_dep=%s frame_now=%s new_frame=%s "
                "asks_sight=%s state=%s frames_seen=%s about=%s",
                intent,
                intent in _READ_DEPENDENT_INTENTS,
                getattr(self.state, "frame_seen_this_turn", None),
                _new_frame,
                asks_about_her_sight(user_input),
                getattr(self.state, "look_state", None),
                getattr(self.state, "camera_frames_seen", None),
                about_the_look,
            )
            # THE FOURTH ROUTE, AND IT IS NARROW ON PURPOSE — THE WIDE VERSION REGRESSED.
            #
            # A comparison question over a session that has seen a frame is about the look whatever
            # the classifier called the turn, and the classifier called turn 1 `unclear`, which is
            # how `ONE_OF_TWO` stayed dark for a whole wave. So the turn has to be admitted.
            #
            # MY FIRST VERSION ADMITTED IT TO THE WHOLE CHAIN and a fire caught the cost within
            # minutes: `photo_two_question_compare` T4, "is the watch right for this, and what
            # would you change first", got "I can see this, but not the watch -- show me the whole
            # fit?" from `_scope_repair`. The box wave answered it. A REFUSAL REPLACED AN ANSWER
            # and dropped the second half of his question with it. `scope_covers` says exactly this
            # in its own docstring: a false not-covered is the worse error by a distance.
            #
            # So this route runs ONLY the check whose guard justified it. And it goes through the
            # SAME repeat guard below rather than returning early -- the first narrowing returned
            # early and re-opened the loop it had just closed, on the very next fire.
            # SAME RULING, SAME PLACE. A camera-state repair on a turn where he has just described
            # the outfit tells him she still cannot see something he has already handed over in
            # words. `photo_single_item` answers "I can see this, but not the tee" to "I'm in black
            # jeans and a grey tee" -- the tee is in the sentence. Board #49: user_supplied outranks.
            from controller.coaching_keywords import supplied_the_outfit

            if supplied_the_outfit(user_input):
                logger.info("[LOOK_STATE] repair suppressed — he described the outfit in words")
                return ""

            if about_the_look:
                line = camera_state_repair(self.state, user_input)
            else:
                from controller.handlers.rating_handlers import _one_of_two_repair

                line = _one_of_two_repair(self.state, user_input)

            # SPOKEN ONCE PER EVIDENCE STATE. The same line, at the same frame count, is the same
            # fact told twice — and the second telling costs a turn she could have answered.
            # Measured twice: with the routing fixed, turn 1 correctly said "I've got one look, not
            # two" and turn 2 said it again over a wedding question she can answer from one look.
            #
            # KEYED ON LINE **AND** FRAME COUNT, not the line alone: after a new frame arrives the
            # same line can be true again, and suppressing it then would leave her silent on a
            # state that genuinely recurred.
            if line:
                _seen = getattr(self.state, "camera_frames_seen", None)
                if line == getattr(self.state, "last_camera_state_line", None) and _seen == getattr(
                    self.state, "last_camera_state_seq", None
                ):
                    logger.info("[LOOK_STATE] repair suppressed — already said at this frame count")
                    return ""
                self.state.last_camera_state_line = line
                self.state.last_camera_state_seq = _seen
                logger.info(
                    "[LOOK_STATE] repair spoken before routing | intent=%s state=%s",
                    intent,
                    getattr(self.state, "look_state", None),
                )
            return line
        except Exception:  # noqa: BLE001 — a repair check must never cost the turn
            logger.debug("[LOOK_STATE] camera-state check skipped", exc_info=True)
            return ""

    #: What she can say without the handler, and it is more than an apology.
    #:
    #: NOT A SECOND COACHING VOICE. Three sentences, assembled from state she already holds --
    #: the occasion, and whether it is one built on someone else's loss. No model call: the
    #: turn has already spent its budget, which is why it timed out.
    #:
    #: THE REGISTER IS THE HARD PART, and it is why `timeout_carry` is three packs rather than
    #: one. A bereavement fallback that reads as chirpy is worse than the canned line; an
    #: ordinary Saturday that gets funeral gravity is a different failure with the same cause.
    #: `_occasion_is_sensitive` is the existing predicate for that split and is reused rather
    #: than re-derived.
    #: ONE LITERAL EACH, NOT AN IMPLICIT CONCATENATION, and that is a requirement rather than a
    #: formatting preference. `test_infra_fallback_coverage` scans these modules literal by
    #: literal for canned strings no instrument counts, because anything it misses "scores as a
    #: clean generated reply, which is strictly worse than scoring as broken". Split across
    #: lines, the continuation fragments carry no countable stem and the scan fails on them.
    _S7_SENSITIVE = "That's taking longer than expected — give me a second. For {occasion}, the safe version is your darkest plain pieces, nothing with a pattern or a logo. Let me try again."  # noqa: E501
    _S7_ORDINARY = "That's taking longer than expected — give me a second. For {occasion}, you're safe in something plain and dark on the bottom with a clean top. Let me try again."  # noqa: E501
    _S7_NO_OCCASION = "That's taking longer than expected — give me a second and I'll try again. Nothing's lost, I've still got what you asked."  # noqa: E501
    #: A SECOND TIMEOUT IN A ROW MUST NOT REPEAT THE FIRST WORD FOR WORD.
    #:
    #: Found in the first end-to-end run, not by a unit test: turn 1's injected timeout was
    #: followed by a REAL one on turn 2, and she said the identical three sentences twice.
    #: Repeating a fallback verbatim reads worse than the canned line it replaced -- it is the
    #: `suppress_repeat_sendoff` problem in a new place. The advice has already been given, so
    #: the second one only needs to say it is still trying and that nothing is lost.
    _S7_AGAIN = "Still taking longer than it should — give me one more second. What I said stands, and I've still got what you asked for."  # noqa: E501

    #: W2 Step 0a — occasion strings that are NOT a noun phrase and must never be spliced.
    #:
    #: The FSM's `occasion` is not guaranteed to be a noun phrase. It can hold a whole clause
    #: lifted from the utterance, and the template is `For {occasion},`. Measured with the flag
    #: on, 3 of 9 carry lines were broken English:
    #:     "For a there's a memorial on saturday, the safe version is..."
    #:     "For a meeting friends for a pint later, you're safe in..."
    #:     "For a casual, you're safe in..."
    #: A fallback whose job is to sound like she kept the request cannot ship that. When the slot
    #: is not fillable, the honest move is the no-occasion line, which still says the request
    #: survived -- not a sentence that reads as a bug.
    _S7_NOT_A_NOUN_PHRASE = frozenset(
        {
            "there",
            "theres",
            "there's",
            "i",
            "im",
            "i'm",
            "ive",
            "i've",
            "we",
            "got",
            "getting",
            "going",
            "meeting",
            "grabbing",
            "heading",
            "just",
            "have",
            "has",
            "had",
            "its",
            "it's",
        }
    )
    #: Bare adjectives the occasion registry stores as a class rather than an event. "For a
    #: casual" is not English either, and it is not an occasion he named.
    _S7_BARE_CLASS = frozenset({"casual", "formal", "smart", "business", "work", "everyday"})

    @classmethod
    def _s7_with_article(cls, occasion: str) -> str | None:
        """ "For funeral on saturday" is not English. Nor is "For a there's a memorial".

        The occasion reaches the FSM with its article already stripped by `occasion_state`'s
        parsing -- correct for matching, wrong for speech. Restored here rather than there,
        because the registry's head-noun matching depends on the stripped form.

        Returns None when the slot cannot be filled grammatically, so the caller falls back to
        the no-occasion line instead of splicing a clause behind an article.
        """
        low = occasion.lower().strip()
        if not low:
            return None
        head = low.split(" ", 1)[0].strip(",")
        if head in cls._S7_NOT_A_NOUN_PHRASE or low in cls._S7_BARE_CLASS:
            return None
        if head in ("a", "an", "the", "my", "his", "her", "their", "our", "your"):
            return occasion
        return f"{'an' if low[:1] in 'aeiou' else 'a'} {occasion}"

    def _timeout_carry_line(self) -> str | None:
        """The fallback that keeps the request. Never raises -- this runs in an except arm."""
        try:
            raw = getattr(self.fsm, "occasion", None) if self.fsm else None
            # A non-string occasion must not cost him the request. The whole item is that the
            # fallback keeps what he said; falling through to the canned line because a field
            # held the wrong type would be the defect returning through the guard.
            occasion = raw.strip() if isinstance(raw, str) else ""
            if not occasion:
                # He may not have named one, and inventing one is worse than not having it.
                # She still says the request survived, which is the whole point of the item.
                return self._S7_NO_OCCASION
            # A second timeout on the very next turn repeats nothing.
            iss = self.fsm.in_session_state if self.fsm else {}
            last = iss.get("s7_carried_turn") if isinstance(iss, dict) else None
            now = getattr(self.state, "turns_elapsed", 0) + 1 if self.state else 0
            if isinstance(iss, dict):
                iss["s7_carried_turn"] = now
            if isinstance(last, int) and now - last == 1:
                return self._S7_AGAIN

            from prompts.eura_coaching_system import _occasion_is_sensitive

            spoken = self._s7_with_article(occasion)
            if spoken is None:
                # Not a noun phrase, so the slot cannot be filled without producing "For a
                # there's a memorial on saturday". The no-occasion line still says the request
                # survived, which is the whole point of the item, and it is grammatical.
                return self._S7_NO_OCCASION
            template = self._S7_SENSITIVE if _occasion_is_sensitive(occasion) else self._S7_ORDINARY
            return template.format(occasion=spoken)
        except Exception:
            return None

    async def _execute_handler(self, intent: str, params: dict, user_input: str, context: dict) -> dict:
        """
        Route intent to appropriate handler.

        Args:
            intent: The intent to execute
            params: Extracted parameters
            user_input: Original user input
            context: Data from previous handlers

        Returns:
            {'response': str, 'data': dict}
        """

        handlers = {
            "analyze_outfit": self._handle_outfit_analysis,
            "rate_outfit": self._handle_outfit_rating,
            "suggest_improvements": self._handle_improvement_suggestions,
            "find_complementary": self._handle_complementary_search,
            "check_compatibility": self._handle_check_compatibility,
            "general_chat": self._handle_general_chat,
            "small_talk": self._handle_small_talk,
            "fashion_question": self._handle_fashion_question,
            "create_outfit": self._handle_create_outfit,
            # Escalation layer intents — reuse existing handlers
            "accessory_question": self._handle_fashion_question,
            "scent_question": self._handle_fashion_question,
            "grooming_question": self._handle_fashion_question,
            # Research intents — call external APIs, narrate through coaching voice
            "celebrity_style": self._handle_celebrity_style,
            "venue_dress_code": self._handle_venue_dress_code,
            "weather_check": self._handle_weather_check,
            # Live product search — vouched recommendations via the Mart engine
            "shop_for_item": self._handle_shop_for_item,
        }

        handler = handlers.get(intent, self._handle_unclear_request)
        timeout = _HANDLER_TIMEOUTS.get(intent, 15)

        # S7 -- AN INJECTED TIMEOUT, AND ONLY THE CLOCK IS FAKE.
        #
        # Three of 28 runs in the shipping wave lost their opening turn to a real timeout,
        # two of them a funeral request, and the fallback below discards what the user said
        # and asks them to start over. Measuring a fix for that needs a timeout on demand,
        # and nothing here could produce one: there is no env override on `_HANDLER_TIMEOUTS`
        # and waiting for a natural one is neither reliable nor cheap.
        #
        # SHORTENING THE CLOCK RATHER THAN SUBSTITUTING THE COROUTINE, on `fail_vision`'s
        # precedent ("raised HERE, at the same call the real failure raises from ... an
        # injection that bypassed the guard would test the injection"). The real handler is
        # still dispatched, the real `asyncio.wait_for` still awaits it, the real
        # `TimeoutError` is still raised by that call, and the handler is cancelled the way a
        # genuine timeout cancels it. Replacing the handler with a sleep would have tested the
        # sleep. It is also nearly free: the handler is cancelled inside 50ms, so the model
        # call it would have made is never completed.
        #
        # Armed for ONE turn by `eura_mcp.server.send_message(fail_timeout=True)` and cleared
        # here, so a pack can fail turn 1 and get a normal turn 2 -- which is the whole point:
        # the user must not have to restate anything.
        if getattr(self, "_inject_timeout", False):
            self._inject_timeout = False
            logger.warning("[S7] INJECTED timeout for intent=%s (real wait_for, 0.05s clock)", intent)
            timeout = 0.05

        logger.info(f"Executing handler for: {intent} (timeout={timeout}s)")
        try:
            return await asyncio.wait_for(
                handler(params, user_input, context),
                timeout=timeout,
            )
        except TimeoutError:
            logger.error(f"Handler '{intent}' timed out after {timeout}s")
            # A SHOP TURN THAT TIMED OUT WITH RESULTS IN HAND SHIPS THEM. The search is a
            # background task on `_pending_shop`; a handler killed during the narration that
            # follows it (prod 2026-09-10: search landed at 22.9s of 25) still has the products.
            # Dropping them here for a canned apology is the one outcome worse than the wait.
            if intent == "shop_for_item":
                kept = self._timeout_keep_shop_products()
                if kept is not None:
                    return kept
            # S7 -- THE FALLBACK KEEPS THE REQUEST. Flagged, default OFF.
            #
            # The line below discards what he said and asks him to start over. It cost three
            # of 28 runs their opening turn in the shipping wave, and two of those three were
            # "i've got a funeral on saturday" -- the worst possible turn to make someone
            # repeat. Measured on the OFF arm of this round: 0/3, three for three.
            #
            # She already knows the occasion. It is on the FSM before the handler is ever
            # dispatched, because the classifier put it there. So the conservative answer costs
            # nothing but the decision to give it.
            # A fixed line, but NOT a canned turn: `_note_canned_turn` stays off this path on
            # purpose (test_canned_turn_attribution — a slow handler is a different population
            # from a crash). The flag only keeps the rewrite chain off its recovery question.
            self._fixed_line_this_turn = True
            if s_on(S7_TIMEOUT_CARRY):
                carried = self._timeout_carry_line()
                if carried:
                    logger.info("[S7] carried the request through a timeout")
                    return {"response": carried, "data": None}
            return {
                "response": "Sorry, that's taking longer than expected. Want to try again?",
                "data": None,
            }
