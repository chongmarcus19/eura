"""
Intent classification for Mira controller.
Uses OpenAI to understand user requests and extract intents with parameters.
Supports multi-intent requests (e.g., "Rate this and add to closet").
"""

import json
import logging
import os
import re

import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from controller.cd_flags import CD6_CLOSURE_FAST_PATH, cd_on
from controller.coaching_keywords import is_closure_signal, is_shop_adjustment
from services.llm import OpenAIClient
from services.observability import turn_record
from utils.prompt_guard import sanitize_for_prompt

# Research intents — routed to direct tool calls (N10 Stage 1).
# Stage 2: rename to requires_agent when agentic loop justifies it.
#
# Paired with MINI_ONLY_INTENTS (intent_to_state.py) as sibling classification
# flags on every intent dict. They are orthogonal:
#   - `requires_research` (this set, positive membership): handler will call
#     external APIs — Tomorrow.io weather, Gemini+Google Search for celebrities.
#   - `requires_4o` (MINI_ONLY_INTENTS negation): coaching complexity warrants
#     gpt-4o over gpt-4o-mini. Transport layer uses this to decide whether
#     to wait for CV context before calling backend.
RESEARCH_INTENTS = {
    "weather_check",
    "celebrity_style",
    "venue_dress_code",
    "shop_for_item",
}

logger = logging.getLogger(__name__)


def _record_decision(method: str, intents: list[dict]) -> None:
    """Per-turn record (board #127): WHICH MECHANISM decided this turn's intent.

    Draft field, and the reason it is in the draft at all: "the regex was wrong"
    and "the LLM was wrong" are the same bad turn from the outside and completely
    different fixes from the inside. `intent` alone can't tell them apart.

    Called from the three sites that actually decide. The `unclear` fallbacks
    below (JSON parse failure, empty validation, exception) deliberately leave
    decided_by absent rather than claiming a mechanism — those turns already log
    an error, and an absent value reads as "no decision was reached", which is
    what happened. No-op when no turn is open; pure dict write, no I/O.
    """
    turn_record.note(
        intent=(intents[0]["intent"] if intents else None),
        decided_by=method,
        intents_all=[i.get("intent") for i in intents],
    )


# Model for intent classification — configurable via env var.
# Default: gpt-4o-mini (fast, cheap). Set INTENT_MODEL=gpt-4o to upgrade.
INTENT_MODEL = os.getenv("INTENT_MODEL", "gpt-4o-mini")

# Singleton client — avoids creating/destroying httpx connection pools per call.
# Thread-safety: safe under single-event-loop async (FastAPI/uvicorn default).
# The lazy init has no lock, but property access is synchronous and the event
# loop is single-threaded, so no TOCTOU race in practice.
_intent_client = None


def _get_intent_client() -> OpenAIClient:
    global _intent_client
    if _intent_client is None:
        _intent_client = OpenAIClient(model=INTENT_MODEL)
    return _intent_client


def _close_intent_client():
    """Shutdown hook: close the singleton's httpx connection pools."""
    global _intent_client
    if _intent_client is not None:
        try:
            _intent_client.client.close()
        except Exception:
            pass
        _intent_client = None


# ---------------------------------------------------------------------------
# Regex fast path — skip LLM for clearly-expressed intents
# ---------------------------------------------------------------------------

# Board commerce R2 P4 (bridge-aware follow-up). When an async product search is
# still pending (the bridge line fired, products not yet narrated), terse "did you
# find anything?" follow-ups must NOT reach the LLM: it can label them shop_for_item,
# which fires a NEW search and cancels the in-flight one (latest-wins), re-bridging on
# junk. This only fires when shop_search_pending is set, so matching broadly is safe —
# it always routes to general_chat (narration-compatible), letting _narrate_pending_shop
# deliver the real products when they land.
_BRIDGE_FOLLOWUP_RE = re.compile(
    r"\b("
    r"what(?:'?d| did| ?ve| have)? ?(?:you |ya |u )?(?:find|found|got|get|come up with)"
    r"|(?:did |do |you |ya |u )+find anything"
    r"|find anything"
    r"|what came up|anything come up|anything come back|come up with anything"
    r"|anything (?:good|come of it|turn up)"
    r"|got anything|you got anything|whatcha got|what you got"
    r"|show me (?:them|those|it|what you)"
    r"|any (?:luck|options|picks)"
    r")\b",
    re.IGNORECASE,
)

# Board id 8 P5 — the browse pattern below asks a brand what it has. These openers mean the user
# is asking about their OWN things (or about Eura), never about a storefront, so they must never
# reach it: "what's my closet got", "what do you have on you".
_NOT_OWN_WARDROBE = r"(?!my |your |our |their |the |this |that |it |you |u |we |i )"


# Each intent has: patterns (list of compiled regex), flow_aware (bool).
# flow_aware=True: fires even during active flows (unambiguous iteration phrases)
# flow_aware=False: only fires when current_flow is idle/None (original behavior)
_REGEX_INTENTS = {
    # === Idle-only (original patterns, need flow == idle) ===
    "rate_outfit": {
        "flow_aware": False,
        "patterns": [
            re.compile(r"^rate (my|this|the)\b", re.I),
            re.compile(r"^(give me a |)(score|rating)\b", re.I),
            re.compile(r"^rate .* out of\b", re.I),
        ],
    },
    # A dedicated creation lane keeps outfit construction separate from broad
    # fashion Q&A while preserving one-model-call coaching semantics.
    "create_outfit": {
        "flow_aware": False,
        "patterns": [
            # Pass 26.3's styling-pairing regex MOVED to find_complementary (2026-09-02) — see
            # the note on that entry. It lived here because the alternative at the time was
            # shop_for_item; the intent it actually describes now has a handler that answers
            # these correctly.
            # BUILD ME AN OUTFIT. Prod 2026-08-31: "Make me an outfit." and "Can you make me a
            # outfit for going on a trail run?" both classified `unclear`, because the prompt
            # above used to instruct exactly that. `unclear` then two-hopped to this same handler
            # via `_handle_unclear_request` Mode 1 — but `_primary_intent` stayed "unclear", which
            # is in neither `_KNOWLEDGE_INTENTS` nor the telemetry's idea of a fashion turn. So the
            # single most natural voice request reached the coaching prompt with the fashion
            # knowledge layer switched off. Both turns logged
            # `knowledge_select ... skipped=non_fashion_intent`.
            #
            # Here in the fast path as well as in the prompt: this phrasing is unambiguous, and a
            # regex hit skips the classifier call entirely.
            # `(?!.*\blike\b)` on both: "dress me like Zendaya" and "make me an outfit like
            # Kendrick's" are celebrity_style requests, and a fast path that answered them as
            # generic styling would drop the name the whole turn is about. Anything with "like"
            # in it falls through to the classifier, which is where that distinction already
            # lives — the cost is one LLM call on a phrasing that pays for one today anyway.
            re.compile(
                r"^(?!.*\blike\b)(?:hey\s+|ok(?:ay)?\s+|so\s+)?"
                r"(?:can|could|would)?\s*(?:you\s+)?"
                r"(?:please\s+)?"
                r"(?:make|build|put\s+together|create|come\s+up\s+with|throw\s+together|give)\s+"
                r"(?:me\s+)?(?:a|an|one|some)?\s*"
                r"(?:outfit|fit|look|ensemble)\b",
                re.I,
            ),
            re.compile(r"^(?!.*\blike\b)\s*(?:style|dress)\s+me\b", re.I),
            re.compile(r"^(?:so\s+)?what\s+should\s+i\s+wear\b", re.I),
            re.compile(r"^(?!.*\blike\b).*\b(?:outfit|look|fit)\s+ideas?\b", re.I),
        ],
    },
    # 2026-05-27: Fix 9 — "What does X look like" → fashion_question fast-path.
    # MUST sit BEFORE analyze_outfit so it intercepts before the LLM (which was
    # misclassifying "So what does that look like?" as analyze_outfit → FSM
    # transitioned to RATING → Eura asked "What are you wearing?" — wrong).
    # Negative lookahead excludes self-referentials (this/my/it/i/me) so
    # "what does my outfit look like" still falls through to analyze_outfit
    # / LLM. "That" intentionally allowed — most uses refer to a previously-
    # discussed concept ("So what does that look like?" continuing a brand chat).
    "fashion_question": {
        "flow_aware": False,
        "patterns": [
            re.compile(
                r"^(?:so\s+)?(?:what|how)\s+(?:does|do)\s+"
                r"(?!(?:this|my|it|i|me)\b)"
                r"\w[\w\s.\-]*?\s+look(?:s|ing)?(?:\s+like)?\s*[?.!]?\s*$",
                re.I,
            ),
        ],
    },
    "analyze_outfit": {
        "flow_aware": False,
        "patterns": [
            re.compile(r"^how do(es)? (this|i|it) look(?!\s+like)\b", re.I),
            re.compile(r"^how'?s this look(?!\s+like)\b", re.I),
            # 2026-05-27: was bare `^what do you think\b` — that matched brand /
            # concept questions ("what do you think of bode", "...gorpcore")
            # and misrouted them to the rating handler. Narrowed to require
            # either end-of-input, sentence punctuation, or an outfit-pointing
            # subject (this/that/my/the/it) so concept questions fall through
            # to the LLM classifier (→ fashion_question / brand_preference).
            re.compile(
                r"^what do you think(?:[?.!]|$|\s+(?:of|about)\s+(?:this|that|my|the|it)\b)",
                re.I,
            ),
            re.compile(r"^does this (look|work)\b", re.I),
            re.compile(r"^thoughts on (this|my)\b", re.I),
            re.compile(r"^am i good\b", re.I),
        ],
    },
    # === Additional idle-only intents ===
    "find_complementary": {
        "flow_aware": False,
        "patterns": [
            re.compile(r"^what (goes|pairs|looks good) with\b", re.I),
            re.compile(r"^(find|suggest|show).*(complement|match|pair|goes with)\b", re.I),
            # PASS 26.3'S REGEX, MOVED HERE FROM fashion_question (2026-09-02).
            #
            # It was written to stop "what goes with this?" reaching shop_for_item, and parked on
            # fashion_question because that was the safe destination AT THE TIME: this intent's
            # handler then ran a full CV pipeline — segment the frame, FashionCLIP-embed it,
            # pgvector-search a closet — which measured 117s on a real prod turn and answered with
            # nothing. Routing a styling question into that was the worse of two bad options.
            #
            # That handler is gone. `_handle_complementary_search` now reads the photo once and
            # delegates to `_handle_fashion_question`, so the ANSWER is produced by the very code
            # this used to route to — same prompt, same narration. What changes is the four things
            # keyed off the intent LABEL, and each is more right here than there: the knowledge
            # selector scores `_SHOPPING_INTENTS` rather than style-exploration entries,
            # `intent_to_state` maps to COACHING_CLOTHING, the handler gets its own 20s budget, and
            # the turn stays a labelled commerce entry point instead of disappearing into the
            # general fashion-question bucket.
            #
            # ANCHORING IS UNCHANGED — deliberately unanchored, and this entry still precedes
            # shop_for_item in dict order, so 26.3's original guarantee ("find something that goes
            # with X" does not become a product search) holds exactly as before.
            #
            # Found by a real voice run (2026-09-02): the canonical phrasing "what goes with this?"
            # was reaching fashion_question while the slightly-off "what goes WELL with this?" fell
            # through to the LLM and reached this intent. Two phrasings of one question, two
            # different pipelines.
            # `goes (well|best) with` — the adverb is the whole reason this was found. The real
            # voice run asked "what goes WELL with this?", which matched neither this regex nor the
            # anchored one above, fell through to the LLM, and only landed on this intent by luck.
            # Kept to a two-word allowlist rather than `\w+`: "what goes wrong with this" is not a
            # styling question.
            re.compile(
                r"\b(?:build\s+around|(?:pair|style)s?\s+(?:(?:it|them|this|these|that)\s+)?with|"
                r"what\s+goes\s+(?:well\s+|best\s+)?with|what\s+matches|what\s+works\s+with)\b",
                re.I,
            ),
        ],
    },
    # === Research intents — short-circuit to handler, skip LLM classify ===
    "weather_check": {
        "flow_aware": False,
        "patterns": [
            re.compile(r"^(what'?s|how(?:'?s)?|is it)\s+(the\s+)?weather", re.I),
            re.compile(r"^(is it|will it|should i)\s+(rain|snow|cold|hot|warm)", re.I),
            re.compile(r"^(do i need|need)\s+(a\s+|an\s+)?(jacket|coat|umbrella|sweater)", re.I),
            # Outfit-adjacent phrasings — fashion users ask about weather in clothing terms.
            re.compile(r"^(is it|will it be)\s+(jacket|layers?|sweater)\s+weather", re.I),
            re.compile(
                r"^(should i|do i)\s+(bring|wear|pack)\s+"
                r"(layers?|a sweater|a jacket|a coat|an umbrella|umbrella)",
                re.I,
            ),
        ],
    },
    # Live product search — vouched recommendations via the Mart engine. Ordered
    # AFTER find_complementary so "find something that goes with X" still wins; the
    # ambiguous verbs (find/get/recommend/need) only fire with a garment noun so
    # "get me hyped" / "I need help" fall through to the LLM.
    "shop_for_item": {
        "flow_aware": False,
        "patterns": [
            # Unambiguous shopping verbs — the object is whatever follows.
            re.compile(
                r"^(?:can you |could you |please |hey )?(?:help me )?"
                r"(?:buy|shop for|look for|search for|cop|pick up|purchase)\s+(?:me\s+)?"
                r"(?:a|an|some|the|new)?\s*\S",
                re.I,
            ),
            re.compile(r"^where can i (?:get|buy|find|shop for)\b", re.I),
            re.compile(r"^i'?m looking (?:for|to buy|to cop)\b", re.I),
            # Board id 8 P5 — BROWSE phrasing, where the brand is the whole request: "show me
            # what Aime Leon Dore has", "what's Skims got", "tell me what Uniqlo carries". All of
            # these reached the LLM and came back general_chat / fashion_question, so a real shop
            # request never saw the shop handler. The trailing verb is what makes it a request for
            # their PRODUCT rather than a question about the brand.
            #
            # TWO EXPLICIT BRANCHES, and neither may be collapsed into an optional group. Written
            # as `what(?:'?s| does| do)?\s+`, the group matches EMPTY and backtracks straight past
            # the pronoun guard — which is how "what do you have on you", a question about HER,
            # read as a storefront. The branches are disjoint (the second excludes the auxiliaries
            # the first consumes), so there is nothing to backtrack into.
            re.compile(
                r"^(?:show me |tell me )?what"
                r"(?:"
                r"(?:'?s|'?ve| does| do| did| is| are)\s+" + _NOT_OWN_WARDROBE + r"|"
                r"\s+" + _NOT_OWN_WARDROBE + r"(?!do |does |did |is |are |have |has |can )"
                r")"
                r".+?\s+(?:has|have|got|carries|sells|stocks|dropped|is dropping)\b",
                re.I,
            ),
            # Explicit search verbs — require a garment noun to fire. Desire verbs
            # (recommend/suggest/i need/i want/i'd like/get) were removed (board #31):
            # implicit interest must reach a coaching turn that offers to search, not
            # auto-fire SerpAPI. "find/pull up/show me options for" are explicit search.
            # "pull up" needs a product determiner (some/a/the/…) so the possessive-action
            # reading ("pull up my pants", "pull up your jeans") stays off the search path.
            re.compile(
                r"^(?:find|show me options for|pull up (?:a|an|some|the|new|those|a few))\b.*\b"
                r"(jackets?|coats?|shirts?|tees?|t-?shirts?|sweaters?|sweatshirts?|hoodies?|"
                r"crewnecks?|knits?|jeans|pants|trousers|slacks|chinos|shorts|boots?|shoes|sneakers|"
                r"trainers|loafers|sandals|belts?|watch(?:es)?|bags?|scarf|scarves|hats?|caps?|"
                r"beanies?|blazers?|suits?|overshirts?|cardigans?|polos?|henleys?|vests?|"
                r"parkas?|trench(?:es)?|chelseas?|derbies?|oxfords?)\b",
                re.I,
            ),
        ],
    },
    # === Escalation layer intents (coaching FSM) ===
    # These use ^ or question-word prefixes to avoid firing on incidental mentions.
    "accessory_question": {
        "flow_aware": False,
        "patterns": [
            re.compile(r"^(what|which|any)\b.*(watch|belt|jewelry|bracelet|necklace|ring|accessori)", re.I),
        ],
    },
    "scent_question": {
        "flow_aware": False,
        "patterns": [
            re.compile(r"^(what|which|any|suggest|recommend)\b.*(cologne|perfume|fragrance|scent)", re.I),
            re.compile(r"^(cologne|perfume|fragrance)\b", re.I),
        ],
    },
    "grooming_question": {
        "flow_aware": False,
        "patterns": [
            re.compile(r"^(should i|how should i|any)\b.*(hair|grooming|tuck|sleeve|cuff)", re.I),
            re.compile(r"^(tuck or untuck|sleeve roll|roll my sleeves)", re.I),
        ],
    },
    # Identity / personal questions — route to general_chat so the coaching
    # prompt's known_facts block can answer ("Your name is Marcus").
    # Also intercept brand-preference mentions before the LLM classifier
    # can misroute them to celebrity_style (Uniqlo is not a person).
    # And ambiguous interjections ("what.", "yeah sure.", "huh?") so they
    # get a warm short response instead of empty output via unclear.
    "general_chat": {
        "flow_aware": True,
        "patterns": [
            re.compile(r"^(what('?s| is) my name|do you (know|remember) (my name|me|who i am))", re.I),
            re.compile(r"^who am i\b", re.I),
            re.compile(r"^(what|huh|wait|hm+|um+|uh+|hmm+|sorry|say that again)[.!?]*\s*$", re.I),
            re.compile(
                r"^(yeah|yep|yup|sure|ok(ay)?|alright|sounds good|cool|fine|right)[.!, ]*\s*(sure|cool|good|thanks)?[.!]*\s*$",
                re.I,
            ),
            re.compile(r"^(no+|nope|nah)[.!, ]*\s*(thanks|thank you)?[.!]*\s*$", re.I),
            # Closing signals — user is settling on a look. Optional leading
            # confirmation ("cool, I'll do that"), contracted + uncontracted
            # ("I'm"/"I am"), and "that works"/"works for me". These miss the
            # bare-confirmation pattern above and otherwise fall to the LLM, which
            # reads "this/it" as an outfit ref -> analyze_outfit -> blind re-ask
            # (rating_handlers.py:602-610). Route to general_chat so the coaching
            # prompt's closing-signal directive sends them off instead of reopening
            # a settled outfit.
            re.compile(
                r"^(?:(?:cool|ok(?:ay)?|alright|yeah|yep|sure)[,!.\s]+)?"
                r"(i(?:'?m|\s+am)\s+(gonna\s+)?(go|going|roll|rolling)\s+with\s+(this|it|that)"
                r"|i'?ll\s+(do|go\s+with|wear)\s+(this|that|it)"
                r"|i\s+feel\s+good\s+about\s+(this|that|it)"
                r"|i(?:'?m|\s+am)\s+(good|set|done)(\s+with\s+(this|it|that))?"
                r"|we(?:'re|\s+are)?\s+(good|set|done)"
                r"|that\s+works|works\s+for\s+me)"
                r"[.!, ]*\s*(now)?[.!, ]*\s*(for\s+me|thanks|thank you|i'?m\s+good)?[.!?]*\s*$",
                re.I,
            ),
            # Brand-preference mentions. Use \s* between syllables for brand
            # names Hume frequently mis-transcribes as two words
            # ("uni clo" / "uni qlo" for Uniqlo, "new balance" stays multi-word).
            re.compile(
                r"^i\s+(really\s+)?(like|love|am into|'?m into|rock|wear|live in|fw|mess with)\s+"
                r"(uni\s*[cq]lo|uniqlo u|u by uniqlo|"
                r"nike|adidas|new\s+balance|jordan|supreme|stussy|patagonia|arc'?\s*teryx|"
                r"dior|gucci|prada|balenciaga|loewe|miu\s+miu|celine|the\s+row|bottega|bode|"
                r"aime\s+leon\s+dore|a\.?\s?l\.?\s?d\.?|noah|kith|cdg|comme\s+des\s+gar[cç]ons|"
                r"issey\s+miyake|carhartt|dickies|levi'?s?|muji|acne|rick\s+owens|"
                r"j\.?\s*crew|madewell|everlane|zara|h\s*&\s*m|cos|reformation|aritzia)\b",
                re.I,
            ),
        ],
    },
}


# Short affirmative that green-lights a pending shop offer. Broader than classify_chat_type's
# exact tokens ("yeah"/"yes") because users confirm naturally: "yeah do it", "yes please",
# "go for it". Kept as ONE predicate used by BOTH the classifier fast-path intercept and the
# _handle_general_chat interception (chat_handlers.py imports it), so the two never diverge —
# anything force-routed to general_chat is guaranteed to fire the search there.
_CONFIRM_LEAD = frozenset(
    {"yes", "yeah", "yep", "yup", "yea", "ya", "sure", "ok", "okay", "k", "absolutely", "definitely", "please"}
)
_CONFIRM_IDIOMS = ("go for it", "go ahead", "do it", "let's do it", "lets do it", "for sure", "why not", "go on")
# Words that flip a short affirmative into a pivot/negation — block the confirm so a "yes but
# what about jackets" or "yeah no" never fires the stale pending search.
_CONFIRM_BLOCKERS = frozenset(
    {
        "no",
        "not",
        "nah",
        "nope",
        "don't",
        "dont",
        "stop",
        "wait",
        "actually",
        "but",
        "instead",
        "nvm",
        "nevermind",
        "hold",
        "what",
        "about",
        "how",
        "why",
        "which",
        "rather",
        "or",
    }
)


# Board id 8 P5 — a reply that is plausibly the ANSWER to "what are you hunting for?".
# Deliberately shaped as "what an answer looks like" rather than "what a garment looks like":
# the whole point of this change is that Eura stops requiring the user's words to appear in a
# list we maintain. What disqualifies a reply is that it is doing something else — asking a
# question back, changing the subject at length, or declining.
_ANSWER_MAX_WORDS = 8
_ANSWER_DECLINES = re.compile(
    r"^(?:no|nope|nah|never ?mind|forget it|stop|cancel|not now|later|hold on|wait)\b", re.IGNORECASE
)


def _is_shop_answer(text: str) -> bool:
    """Could `text` be the answer to the question she just asked?"""
    clean = (text or "").strip()
    if not clean or "?" in clean:
        return False
    if _ANSWER_DECLINES.match(clean):
        return False
    words = clean.split()
    if len(words) > _ANSWER_MAX_WORDS:
        return False
    # An interrogative opener is a new question, not an answer — "what about the weather".
    return not re.match(r"^(?:what|where|when|why|who|how|is|are|do|does|did|can|could|should)\b", clean, re.IGNORECASE)


def _is_bare_confirm(text: str) -> bool:
    """True for a short, unambiguous affirmative (<=5 words) — the green-light for a pending
    shop offer. Exact confirmation tokens, confirm idioms ("go for it"), or an affirmative
    lead word ("yeah do it", "yes please"), as long as no pivot/negation word is present.
    """
    clean = (text or "").lower().strip().rstrip(".!?,;:").strip()
    words = clean.split()
    if not words or len(words) > 5:
        return False
    if any(w.strip(".!?,;:") in _CONFIRM_BLOCKERS for w in words):
        return False
    if classify_chat_type(text) == "confirmation":
        return True
    if any(clean == idiom or clean.startswith(idiom + " ") for idiom in _CONFIRM_IDIOMS):
        return True
    return words[0].strip(".!?,;:") in _CONFIRM_LEAD


# Board Problem 7 — purchase facilitation on an ALREADY-SHOWN product. Consulted ONLY when the
# caller passes products_shown=True (picks were narrated on a prior turn and not yet superseded).
# Matches anaphoric requests for DIRECTIONS to a shown pick — "how do I buy it", "where can I get
# that", "link me that one", "I'll take the first one" — which today either hit the shop_for_item
# regex (firing a NEW search for a product already on screen) or fall to the LLM unhandled. The
# object is deliberately permissive ("the first", "the cheaper one", "that one") so ordinal/
# descriptor anaphora resolves against the stashed picks.
_PURCHASE_OBJ = r"(?:it|that|this|these|those|them|one|that\s+one|the\s+\w+(?:\s+one)?)"
_PURCHASE_INTENT_RE = re.compile(
    "|".join(
        [
            rf"how\s+(?:do|can|would|should|could)\s+i\s+(?:buy|get|grab|order|cop|purchase)\s+{_PURCHASE_OBJ}",
            rf"where\s+(?:can|do)\s+i\s+(?:buy|get|find|order|grab)\s+{_PURCHASE_OBJ}",
            rf"(?:can|could|would)\s+you\s+(?:buy|get|order|grab|purchase)\s+{_PURCHASE_OBJ}",
            r"(?:link|send)\s+me\b",
            r"(?:what'?s|where'?s|drop|gimme|send)\s+(?:me\s+)?the\s+link",
            rf"i(?:'?ll|\s+will)\s+take\s+{_PURCHASE_OBJ}",
            rf"i\s+want\s+{_PURCHASE_OBJ}",
            rf"(?:buy|order|cop|purchase)\s+{_PURCHASE_OBJ}\b",
            rf"add\s+{_PURCHASE_OBJ}\s+to\s+(?:my\s+)?cart",
        ]
    ),
    re.I,
)
# New-search language: presence of any of these flips a would-be purchase match back to a fresh
# search, so "find me MORE options" / "show me OTHER ones" / something DIFFERENT still reach
# shop_for_item instead of being intercepted as purchase intent.
_PURCHASE_NEW_SEARCH_WORDS = frozenset({"more", "other", "another", "else", "different", "instead", "similar"})


#: Round 2 (P4, fifth seam) — asking to source, price or identify what he is showing her. Only
#: consulted when a frame landed this turn (see `_try_regex_fast_path`).
_CAM_SOURCING_RE = re.compile(
    r"\b(?:"
    r"how\s+much\s+(?:is|are|does|do|would)\s+(?:this|that|these|those|it|they)"
    r"|who\s+makes\s+(?:this|that|these|those|it|them)"
    r"|what\s+brand\s+(?:is|are)\s+(?:this|that|these|those|it)"
    r"|where\s+(?:do|would|could|can|should)\s+i\s+(?:buy|get|find|order|grab)\s+"
    r"(?:this|that|these|those|it|them|one|this\s+one|that\s+one)"
    r"|what\s+(?:does|do|would)\s+(?:this|that|these|those|it)\s+(?:run|cost|go\s+for)"
    r"|(?:is|are)\s+(?:this|that|these|those|it)\s+worth\s+it"
    r"|anything\s+like\s+(?:this|that|these|those)\s+(?:for\s+less|cheaper|but\s+cheaper)"
    r"|(?:this|that)\s+(?:but\s+)?(?:for\s+less|cheaper)"
    r")\b",
    re.I,
)


def _is_purchase_facilitation(text: str) -> bool:
    """True for an anaphoric purchase request on a product Eura just showed. The caller gates this
    on products_shown; a match force-routes to general_chat (no new search) so the commerce_purchase
    prompt section directs the user to the shown pick. Excludes new-search phrasing (see
    _PURCHASE_NEW_SEARCH_WORDS)."""
    clean = (text or "").lower()
    if _PURCHASE_NEW_SEARCH_WORDS.intersection(clean.split()):
        return False
    return bool(_PURCHASE_INTENT_RE.search(clean))


def _try_regex_fast_path(
    user_input: str,
    current_flow: str | None = None,
    fsm_state: str | None = None,
    camera_active: bool = False,
    shop_pending: bool = False,
    shop_offer_pending: bool = False,
    products_shown: bool = False,
    shop_awaiting_item: bool = False,
    frame_seen: bool = False,
    create_outfit_pending: bool = False,
) -> list[dict] | None:
    """Match clearly-expressed intents via regex, skipping the LLM call.

    Returns None if no high-confidence match — caller falls through to LLM.
    Single dict with flow_aware flag per intent controls which patterns fire
    during active flows vs idle-only.

    FSM-aware bypass: during camera-on coaching, reject_item's regex would
    match "change the top" / "swap the shoes" and block the LLM from routing
    these to suggest_improvements. Those phrases in a coaching context are
    improvement requests on the user's live outfit, not rejections of a
    generated outfit. Skip reject_item regex in that state — the LLM
    classifier has the right rules to handle it.
    """
    text = user_input.strip()

    def _outfit_intent() -> str:
        # Read at classification time so the rollback flag applies to the next
        # request without restarting the process.
        import utils.config as cfg

        return "create_outfit" if getattr(cfg, "EURA_CREATE_OUTFIT_ENABLED", True) else "fashion_question"

    if create_outfit_pending and text and not text.endswith("?"):
        return [{"intent": _outfit_intent(), "params": {"clarification": text}, "priority": 1}]
    if current_flow == "generation" and re.search(
        r"\b(?:another (?:one|option|look|outfit)|something (?:else|different)|"
        r"more (?:casual|formal|relaxed|bold)|make it (?:bolder|simpler|more casual|more formal)|"
        r"swap (?:the )?(?:shoes|top|pants|jacket))\b",
        text,
        re.I,
    ):
        return [{"intent": _outfit_intent(), "params": {"refinement": text}, "priority": 1}]

    # Board commerce R2 P4 (bridge-aware follow-up): checked FIRST, before the
    # multi-intent bail, so even a compound "cool, and what did you find?" is
    # protected while a search is pending. Routes to general_chat — never to the
    # LLM, which could pick shop_for_item and cancel the live search.
    if shop_pending and _BRIDGE_FOLLOWUP_RE.search(text):
        return [{"intent": "general_chat", "params": {"bridge_followup": True}, "priority": 1}]

    # Board Problem 6 (proactive-offer confirm): when Eura has a live proactive shop offer
    # (shop_pending_item + shop_pending_offered), a bare "yeah" must reach _handle_general_chat
    # so its bare-confirm interception fires the real search. Force it to general_chat here,
    # before the LLM — in a fashion/wardrobe context the LLM labels "yeah" as fashion_question,
    # and an active SEARCH flow (find_complementary) skips the confirmation fast-path upstream.
    # Checked alongside the bridge guard so a pending offer is protected like an in-flight search.
    if shop_offer_pending and _is_bare_confirm(text):
        return [{"intent": "general_chat", "params": {"shop_offer_confirm": True}, "priority": 1}]

    # Board Problem 7 (purchase facilitation): when products were shown on a prior turn, an
    # anaphoric purchase request ("how do I buy it", "where can I get that", "link me that one")
    # must NOT fire a new search — "where can I get that" hits the shop_for_item regex below, and
    # "how do I buy it" would fall to the LLM. Force it to general_chat so the commerce_purchase
    # prompt section directs the user to the pick already on screen. Gated on products_shown so a
    # bare "how do I buy a good jacket" with nothing shown stays a normal shop request.
    # W1 SEAM 1 (2026-09-05) — A FRESH FRAME OUTRANKS THE ON-SCREEN CARDS.
    #
    # This intercept is right about its own case and wrong about one: "where can i get this"
    # matches `_PURCHASE_OBJ` (which includes a bare "this"), so once ANY prior turn narrated
    # products, a sourcing question about a garment HE IS HOLDING UP is force-routed to
    # general_chat and the shop handler is never invoked at all. Before the regex table, and
    # regardless of flow state -- which is why the two seams the report named could not explain
    # the failure on their own.
    #
    # `shop_cam_source_it` T1 is exactly this: product-page screenshot plus "where can i get
    # this", answered with "I'm not seeing an outfit here. Show me what you're wearing."
    #
    # NARROW ON PURPOSE. The exemption needs a frame THIS TURN, so "how do I buy the second one"
    # over a card grid still routes here, which is the case the intercept was built for. The
    # deictic referent moves to the thing in front of the camera only when there is one.
    if products_shown and _is_purchase_facilitation(text) and not frame_seen:
        return [{"intent": "general_chat", "params": {"product_purchase_intent": True}, "priority": 1}]

    # Round 2 (P4, fifth seam) — SOURCING WHAT HE IS HOLDING UP. The shop_for_item table only
    # covers "where can i get / buy / find / shop for"; these phrasings routed to unclear or
    # fashion_question in both Round 1 arms. Frame-gated: without a photo this turn, "how much is
    # this" or "is this worth it" is a question about something on screen or in conversation, and
    # routing is unchanged.
    if frame_seen and _CAM_SOURCING_RE.search(text):
        return [{"intent": "shop_for_item", "params": {"item": "this"}, "priority": 1}]

    # Board id 8 — ADJUSTING the picks she just showed ("more fitted", "cheaper", "in olive",
    # "any others?"). The shop handler has had `_maybe_adjust_prior_query` for this since board
    # R3 P2 — it rebuilds the query from `last_shop_query` so an adjustment re-searches the same
    # garment type instead of re-extracting from a context-less utterance — but nothing routed a
    # turn to it. Prod: "More fitted" right after five tops classified as suggest_improvements,
    # rerouted to fashion_question on `no_frame`, and she answered from memory without searching.
    #
    # AFTER the purchase intercept above, deliberately: "how do I buy the cheaper one" carries a
    # budget cue AND purchase intent, and it is a purchase. Gated on products_shown, so a bare
    # "something more relaxed" with nothing on screen is still a coaching turn.
    # CD6 / board #197 item 6 -- "ok good, that works" MUST CLOSE THE TASK, and this is the
    # Pass 2.3 classifier gap finally closed at the seam that was always named for it.
    #
    # THE TWO CLOSING REGEXES DISAGREED. `_REGEX_INTENTS["general_chat"]` carries its own closing
    # pattern, and it needs "I'm/we're + good/set/done" or a bare "that works". W6 widened
    # `_CLOSURE_RE` for the acknowledgment+endorsement shape ("ok good", "cool, that works") and
    # `mira_controller` has been setting `closed_at_turn` off it ever since -- but the ROUTING
    # decision never read it. So the signal arrived, the state was set, and the turn still went
    # to the LLM, which reads "that works" as an outfit reference, routes `analyze_outfit`, and
    # the blind-coach handler hands the model "ask what they're wearing"
    # (rating_handlers.py:595-610). Measured on the canary, verbatim: T5 "ok good. that works"
    # -> fashion_question -> "Good. So which jacket were you going to tell me about?"
    #
    # CALLING `is_closure_signal` RATHER THAN ADDING A THIRD REGEX. A third pattern is a third
    # thing to drift, and this one comes with W6's vetoes already attached: `_STILL_ASKING_RE`,
    # `_TAG_CONFIRM_RE` and the whole lock family. Checked against the routing set: "locked." is
    # a LOCK not a close and stays out, a bare "cool" is filler and stays out, and "ok good, but
    # what about the shoes" stays out.
    #
    # AFTER the shop guards above, deliberately. A closure during a live search still needs its
    # bridge params, and `shop_pending`/`shop_offer_pending` own that turn.
    if cd_on(CD6_CLOSURE_FAST_PATH) and is_closure_signal(text):
        return [{"intent": "general_chat", "params": {"closure_signal": True}, "priority": 1}]

    if products_shown and is_shop_adjustment(text):
        return [
            {
                "intent": "shop_for_item",
                "params": {},
                "priority": 1,
                "requires_research": True,
                "requires_4o": True,
            }
        ]

    # Bail out on likely multi-intent inputs — let the LLM decompose them.
    #
    # Board id 8 P5: NOT while she is waiting for the answer to "what are you hunting for?".
    # A conjunction in an answer is usually part of the thing being named ("the Sporty and Rich
    # stuff", "tops and jeans"), not a second intent — and handing it to the LLM is what routed
    # these to coaching in the first place. The answer intercept at the bottom of this function
    # is narrow enough to carry the case: it takes only short, non-interrogative replies, and
    # every explicit pattern below still gets first refusal.
    lower = text.lower()
    if not (shop_awaiting_item and _is_shop_answer(text)) and any(
        sig in lower for sig in (" and ", " also ", " then ", " plus ", " & ", ", and ", ", then ")
    ):
        return None

    is_active_flow = current_flow and current_flow != "idle"

    from controller.intent_to_state import MINI_ONLY_INTENTS

    for intent, config in _REGEX_INTENTS.items():
        # Skip idle-only patterns during active flows
        #
        # W1 SEAM 3 — `shop_for_item` IS FLOW-AWARE WHEN A FRAME JUST LANDED. "Where can I get
        # this" is not ambiguous mid-flow; it is the least ambiguous thing he says all session.
        # Losing the deterministic path here does not block the intent (the LLM prompt still
        # describes shop_for_item) -- it makes it non-deterministic, which is how the same
        # utterance got a different answer on two runs of one pack.
        if is_active_flow and not config["flow_aware"] and not (intent == "shop_for_item" and frame_seen):
            continue
        for pattern in config["patterns"]:
            if pattern.search(text):
                resolved_intent = _outfit_intent() if intent == "create_outfit" else intent
                return [
                    {
                        "intent": resolved_intent,
                        "params": {},
                        "priority": 1,
                        "requires_research": resolved_intent in RESEARCH_INTENTS,
                        "requires_4o": resolved_intent not in MINI_ONLY_INTENTS,
                    }
                ]

    # Board id 8 P5 (answering the question she just asked). LAST, after every explicit pattern
    # above has had its chance — "rate my outfit" is still a rating even when a shop question is
    # open. Only when nothing else matched does a short, non-interrogative utterance get read as
    # the answer to "what are you hunting for?", because that answer is usually a bare noun phrase
    # ("Just tops", "the Sporty and Rich stuff") that the LLM labels suggest_improvements — and
    # then she asks what they're hunting for a second time. One-turn TTL: the flag is consumed
    # where the snapshot is built, so it cannot hijack a later turn.
    if shop_awaiting_item and _is_shop_answer(text):
        return [
            {
                "intent": "shop_for_item",
                "params": {"item": text},
                "priority": 1,
                "requires_research": True,
                "requires_4o": True,
            }
        ]

    return None


async def classify_intents(
    user_input: str,
    conversation_history: list[dict] | None = None,
    pending_clarification: str | None = None,
    current_flow: str | None = None,
    fsm_state: str | None = None,
    camera_active: bool = False,
    in_session_state: dict | None = None,
    frame_seen: bool = False,
) -> list[dict]:
    """
    Classify user intent(s) using OpenAI.
    Handles multiple intents in a single request.

    Args:
        user_input: What the user said/typed
        conversation_history: Recent exchanges for context (optional)
        pending_clarification: If set, treat this as a clarification response
        current_flow: Current conversation flow ('idle', 'rating', 'generation', 'addition', 'search')

    Returns:
        List of intent dictionaries, ordered by execution priority

        Example output:
        [
            {
                'intent': 'rate_outfit',
                'params': {},
                'priority': 1
            },
            {
                'intent': 'add_to_closet',
                'params': {},
                'priority': 2
            }
        ]

    Supported intents:
        - analyze_outfit: User wants general feedback/analysis on current outfit (e.g., "how do I look", "what do you think", "does this look good", "thoughts on this")
        - rate_outfit: User explicitly wants numerical rating/score (e.g., "rate my outfit", "give me a score", "rate this out of 10")
        - suggest_improvements: User wants specific changes to what they have on
        - find_complementary: User wants matching items
        - check_compatibility: User asks if specific items go well together by name
        - general_chat: ONLY simple greetings, thanks, goodbyes (hi, thanks, bye) - NOT outfit comments
        - small_talk: Casual conversation, emotions, sharing personal things (e.g., "I had a bad day", "I'm excited for tonight", "feeling cozy today")
        - fashion_question: Questions about fashion advice, styling tips, fashion knowledge (e.g., "what colors go with navy?", "how to style a leather jacket?", "what's the difference between chinos and khakis?")
        - create_outfit: User wants one complete outfit or asks what to wear for an occasion/activity (e.g., "build me a look", "style me", "what should I wear to dinner?")
        - accessory_question / scent_question / grooming_question: outfit-finishing escalations
        - weather_check: User asks about CURRENT or FORECASTED conditions — "what's the weather", "is it cold today", "should I bring a jacket". NOT conceptual / comparative "weather wise" phrasings (those go to fashion_question)
        - celebrity_style: User wants to dress like a specific person
        - venue_dress_code: User asks about a specific venue's dress code
        - shop_for_item: User wants to FIND or BUY a specific product to add to their wardrobe (e.g., "find me a navy field jacket", "where can I get good chelsea boots under $300", "recommend me a crewneck", "I need new jeans"). Extract the item param, KEEPING any brand the user names ("some pants from zara" -> "zara pants"). NOT fashion_question (that's advice, no product); NOT find_complementary (that matches an item they already have).
        - clarification_response: User is answering a clarifying question (only when pending_clarification is set)
        - unclear: Cannot determine intent
    """

    # Sanitize user input before any prompt interpolation
    user_input = sanitize_for_prompt(user_input)

    logger.info(f"Classifying intent for: {user_input[:50]}... (flow={current_flow or 'idle'})")

    # If there's a pending clarification, this is likely an answer
    if pending_clarification:
        logger.info(f"Treating as clarification response for: {pending_clarification}")
        return [
            {
                "intent": "clarification_response",
                "params": {"field": pending_clarification, "response": user_input},
                "priority": 1,
            }
        ]

    # Quick check for simple chat (saves OpenAI API call)
    chat_type = classify_chat_type(user_input)
    if chat_type != "unknown":
        # Don't fast-path confirmations during active flows — they need LLM context
        if chat_type == "confirmation" and current_flow and current_flow != "idle":
            logger.info(f"Skipping fast-path for '{chat_type}' in active flow '{current_flow}'")
        else:
            # 2026-05-26: [PIPELINE] Stage 3 — method=chat_fast_path (no LLM call).
            logger.info("[PIPELINE] stage=intent_classify | method=chat_fast_path | intents=['general_chat']")
            chat_result = [{"intent": "general_chat", "params": {"chat_type": chat_type}, "priority": 1}]
            _record_decision("chat_type", chat_result)
            return chat_result

    # Regex fast path for high-confidence intents — skips LLM call (~20-30% of requests)
    # Runs AFTER flow context check so confirmations in active flows aren't intercepted.
    # Board commerce R2 P4: pass the pending-shop flag so a bridge follow-up is caught
    # here instead of reaching the LLM (which could route it to shop_for_item).
    shop_pending = bool(in_session_state.get("shop_search_pending")) if isinstance(in_session_state, dict) else False
    # Board Problem 6: a live proactive offer (item stashed + offer spoken) lets a bare confirm
    # force-route to general_chat below, where the interception fires the search.
    shop_offer_pending = (
        isinstance(in_session_state, dict)
        and bool(in_session_state.get("shop_pending_item"))
        and bool(in_session_state.get("shop_pending_offered"))
    )
    # Board Problem 7: products were narrated on a prior turn (stash still armed), so a purchase-
    # intent utterance should route to general_chat instead of firing a new search.
    products_shown = bool(in_session_state.get("products_shown")) if isinstance(in_session_state, dict) else False
    # Board id 8 P5: she asked what they're hunting for on the previous turn, so a short reply is
    # the answer to that question rather than a fresh coaching turn.
    shop_awaiting_item = (
        bool(in_session_state.get("shop_awaiting_item")) if isinstance(in_session_state, dict) else False
    )
    create_outfit_pending = (
        bool(in_session_state.get("create_outfit_pending")) if isinstance(in_session_state, dict) else False
    )
    regex_result = _try_regex_fast_path(
        user_input,
        current_flow,
        fsm_state=fsm_state,
        camera_active=camera_active,
        shop_pending=shop_pending,
        shop_offer_pending=shop_offer_pending,
        products_shown=products_shown,
        shop_awaiting_item=shop_awaiting_item,
        frame_seen=frame_seen,
        create_outfit_pending=create_outfit_pending,
    )
    if regex_result is not None:
        # 2026-05-26: [PIPELINE] Stage 3 — method=regex_fast_path (no LLM call).
        logger.info(
            f"[PIPELINE] stage=intent_classify | method=regex_fast_path | intents={[i['intent'] for i in regex_result]}"
        )
        _record_decision("regex_fast_path", regex_result)
        return regex_result

    # Build conversation context if provided
    context_str = ""
    if conversation_history:
        recent = conversation_history[-2:]  # Last 2 exchanges
        context_lines = []
        for exchange in recent:
            context_lines.append(f"User: {exchange['user']}")
            context_lines.append(f"Eura: {exchange['mira']}")
        context_str = "\n".join(context_lines)

    # Build prompt
    # Include flow context for better understanding of follow-ups
    flow_context_str = ""
    if current_flow and current_flow != "idle":
        flow_descriptions = {
            "rating": "Eura just rated the user's outfit. Follow-ups like 'add it', 'what would you change' relate to the rated outfit.",
            "generation": "Eura just suggested an outfit. Follow-ups like 'something different', 'more casual', 'I like it' relate to the suggestion.",
            "addition": "Eura just added item(s) to closet. Follow-ups like 'actually it's blue', 'that's wrong' are corrections.",
            "search": "Eura just showed complementary item suggestions. Follow-ups like 'the second one', 'something brighter' relate to those.",
        }
        flow_context_str = (
            f"\nCurrent conversation flow: {current_flow}\nContext: {flow_descriptions.get(current_flow, '')}\n"
        )

    # Live coaching context — FSM state + live frame + in-session memory.
    # Without this, the classifier treats every turn as message #1 and
    # misroutes follow-ups ("swap anything?", "more put-together", "good to go?")
    # that are obviously continuations of the current coaching.
    coaching_context_str = ""
    iss = in_session_state if isinstance(in_session_state, dict) else {}
    items_mentioned = iss.get("items_mentioned") or []
    last_eura_advice = iss.get("last_eura_advice") or ""
    session_occasion = iss.get("session_occasion") or ""

    if (fsm_state and (fsm_state.startswith("coaching_") or fsm_state == "building_outfit")) or camera_active:
        bits = []
        if fsm_state:
            bits.append(f"FSM state: {fsm_state}")
        if camera_active:
            bits.append(
                "Camera is ON — Eura can see the user RIGHT NOW wearing their actual outfit. "
                "Follow-up questions about 'the outfit', 'what I'm wearing', or 'should I swap X' "
                "refer to what they have on, NOT to a generated outfit."
            )
        if items_mentioned:
            bits.append(f"Items Eura has identified on the user: {', '.join(str(i) for i in items_mentioned[:8])}")
        if session_occasion:
            bits.append(f"Occasion already established this session: {session_occasion}")
        if last_eura_advice:
            bits.append(f'Eura\'s most recent advice: "{last_eura_advice[:200]}"')
        if bits:
            coaching_context_str = "\nLIVE COACHING CONTEXT:\n" + "\n".join(f"- {b}" for b in bits) + "\n"

    from controller.eura_persona import get_system_prompt

    system_msg = get_system_prompt("intent_classifier")

    # PROMPT ORDER IS A CACHE DECISION, AND IT USED TO BE THE WRONG ONE.
    #
    # Prompt caching on every backend — OpenAI's, vLLM's, Fireworks' — is an EXACT
    # PREFIX match: the cache covers the longest run of leading tokens identical to a
    # previous request, and one differing byte discards everything after it. OpenAI
    # caches automatically above 1,024 tokens, in 128-token increments.
    #
    # The volatile block (recent conversation, flow context, LIVE COACHING CONTEXT)
    # used to sit HERE, above the taxonomy. It changes on essentially every turn, so
    # every request diverged inside the first ~50 tokens and the ~3.3k-token taxonomy
    # behind it could never be a cache hit. We paid full prefill on the entire
    # taxonomy on every single classified turn, forever, on any provider.
    #
    # Now: static first (this line + the whole taxonomy + the output format), volatile
    # last, user's message last of all. The cacheable prefix goes from ~0 to ~3.3k
    # tokens.
    #
    # THE ORDER CHANGE IS NOT FREE OF BEHAVIOURAL RISK and must not be assumed safe:
    # moving context below the taxonomy also moves it CLOSER to the question, which
    # recency generally favours, but "generally" is not evidence. It is verified by
    # replaying the same logged turns through both orderings and diffing the labels —
    # probes/qwen_small_call_corpus.py captures the prompt, probes/qwen_small_call_report.py
    # diffs the answers. This is the one prompt in the system whose output is a label
    # rather than prose, which is exactly why it can be verified offline at all.
    prompt = f"""Analyze the user's request and identify ALL intents and their parameters.

Available intents:
- analyze_outfit: User wants general feedback/analysis on their outfit (e.g., "how do I look", "what do you think", "does this look good", "thoughts?", "how's this outfit")
- rate_outfit: User explicitly wants numerical rating/score (e.g., "rate my outfit", "give me a score", "rate this", "score out of 10")
- suggest_improvements: User wants styling tips or feedback on their OWN outfit from a photo, OR expresses DESIRE/INTEREST in changing or adding to their wardrobe without explicit search language (e.g., "I kinda want some different pants", "I've been thinking I need better boots", "I need a good overshirt", "recommend me a crewneck", "suggest a jacket"). These are gap-identification turns — diagnose and offer a direction, don't auto-search. (Explicit search language like "find me X" / "look for X" → shop_for_item.)
- find_complementary: User wants items that match something specific
- check_compatibility: User asks if specific items go well together BY NAME (e.g., "do my navy blazer and white sneakers go together?", "does my black dress match my red heels?", "how do my jeans and that flannel shirt pair?")
- general_chat: ONLY greetings (hi, hey, hello), thanks, goodbyes, confirmations (yes, ok, sure) - NO outfit-related statements
- small_talk: Casual conversation, sharing feelings/emotions, personal updates (e.g., "I had a bad day", "feeling tired", "excited for my date", "just got promoted")
- fashion_question: General fashion advice or knowledge questions NOT about their current outfit (e.g., "what colors match with navy?", "how do I style a leather jacket?", "what's business casual?", "tell me about denim jackets")
- create_outfit: User wants one new, complete outfit or asks what to wear for an occasion/activity (e.g., "make me an outfit", "put together a look", "style me", "what should I wear to dinner?", "brunch outfit ideas"). NOT education (fashion_question), feedback on what they are wearing (analyze_outfit), matching one owned item (find_complementary), or a named-person reference (celebrity_style).
- weather_check: ONLY when the user wants a live forecast/condition back. Examples: "what's the weather like?", "is it going to rain?", "do I need a jacket today?", "is it cold outside?". Test: is the user expecting a temperature/condition value, or are they asking about style implications? Only the former is weather_check. Route to fashion_question instead when: (1) "weather wise" / "climate wise" comparisons ("what about weather wise", "how do they differ weather wise"); (2) climate-as-fashion-variable statements ("weather is different in NYC vs Austin"); (3) "how does weather affect what I should wear".
- celebrity_style: User wants to dress like a specific PERSON — a celebrity, athlete, musician, actor, or influencer (e.g., "dress me like SGA", "I want Rihanna's style", "what does Zendaya wear?"). DO NOT use for BRANDS (Uniqlo, Nike, Supreme, Dior, Aime Leon Dore, etc.) — brand mentions are style/taste signals, route to general_chat or small_talk. "I really like Uniqlo", "I'm into Dior", "my Supreme stuff" → general_chat (taste preference), NOT celebrity_style.
- accessory_question: User asks about accessories, watches, jewelry, belts for their outfit (e.g., "what watch should I wear with this?", "which belt?", "any jewelry suggestions?", "what bag goes with this?")
- scent_question: User asks about fragrance, cologne, perfume, deodorant (e.g., "what cologne for a date?", "any fragrance suggestions?", "what perfume goes with this vibe?")
- grooming_question: User asks about grooming, hair styling, or small detail finishing touches (e.g., "should I do something with my hair?", "any grooming tips?", "should I roll my sleeves?", "tuck or untuck?")
- venue_dress_code: User mentions a SPECIFIC venue, club, restaurant, or event and asks about dress code (e.g., "what should I wear to Carbone", "dress code at Zuma Miami", "is Delilah's strict about dress code"). Extract venue_name param. DO NOT use for generic occasions (work, date, brunch) or activities (gym, volleyball, hiking): use create_outfit when they want a complete look, or fashion_question when they only want dress-code knowledge.
- shop_for_item: User uses EXPLICIT SEARCH language to find or buy a product (e.g., "find me a navy field jacket", "can you look for a lightweight jacket", "pull up some chelsea boots", "search for a waxed cotton jacket", "show me options for boots", "where can I get good chelsea boots under $300", "I'm looking for a good overshirt"). Extract the `item` param (the garment phrase, e.g. "navy field jacket", "chelsea boots"). KEEP A BRAND THE USER NAMES IN `item`, leading: "some pants from zara" -> "zara pants", "uniqlo oxford shirt" -> "uniqlo oxford shirt". The brand is what they asked for, not filler. DO NOT use for: styling ADVICE with no product ("what colors go with navy?" → fashion_question); matching something they ALREADY have ("what goes with my black jeans?" → find_complementary); DESIRE or INTEREST without an explicit search verb ("I kinda want some different pants", "I've been thinking I need better boots", "I need a good overshirt", "recommend me a crewneck", "suggest a jacket") → suggest_improvements (diagnose the gap and offer to search, don't auto-search).
- unclear: Cannot determine what user wants - LAST RESORT only

NOT venue_dress_code (a generic occasion or activity is not a NAMED venue):
- "what should I wear for dinner?" → create_outfit (complete-look request for a generic occasion)
- "going to a house party Saturday, what should I wear?" → create_outfit (complete-look request for a generic activity)
- "brunch outfit ideas?" → create_outfit (complete-look request for a generic occasion)
- "what's the dress code for a gallery opening?" → fashion_question (generic event type, not a specific venue)
venue_dress_code REQUIRES a named place (Carbone, Zuma Miami, Delilah's). No venue name → it is NOT venue_dress_code.

For each intent found, extract relevant parameters:
- seed_item: Specific item being REFERENCED (e.g., "this floral top", "my black jeans", "these jeans")
- seed_category: Expected category of seed item (helps pick right item when multiple visible, e.g., "pants", "top")
- target_category: Category user wants to FIND/recommend (e.g., "pants", "shoes", "top")
- seed_scope: "item" (single piece, default) or "outfit" (whole ensemble)
- occasion: Event type (date, work, casual, formal, party)
- color: Color preference for TARGET items
- style: Style preference for TARGET items (casual, formal, streetwear, cozy)
- season: Season mentioned (winter, summer, fall, spring)
- weather: Weather mentioned (rainy, cold, hot)
- formality_adjustment: For refine_outfit - "more_casual", "more_formal", or null
- selection_index: For select_previous - which suggestion (1=first, 2=second, etc.)
- rejected_category: For reject_item - which item category to reject (e.g., "top", "pants", "shoes")
- item_names: For check_compatibility - list of item names mentioned (e.g., ["navy blazer", "white sneakers"])
- schedule_date: For schedule_outfit/check_schedule - the date mentioned (e.g., "Saturday", "March 15", "next Tuesday"). Return the natural language date string as-is.
- venue_name: For venue_dress_code - the specific venue/restaurant/club/event name (e.g., "Carbone", "Zuma Miami", "The Ned NoMad"). Preserve casing and full name.
- celebrity_name: For celebrity_style - the celebrity or influencer name (e.g., "SGA", "Zendaya", "Rihanna"). Preserve casing.
- item: For shop_for_item - the garment/product phrase to search for (e.g., "navy field jacket", "chelsea boots", "crewneck sweater", "selvedge jeans"). Strip lead-in verbs and budget clauses ("find me a navy field jacket under $300" → "navy field jacket").

IMPORTANT for find_complementary:
- "What pants go with this?" → target_category="pants", seed_scope="item"
- "What goes with this floral top?" → seed_item="floral top", seed_category="top", seed_scope="item"
- "What goes with my black jeans?" → seed_item="black jeans", seed_category="pants", seed_scope="item"
- "What tops match my jeans?" → seed_category="pants", target_category="top", seed_scope="item"
- "Show me pants for this outfit" → target_category="pants", seed_scope="outfit"
- "What shoes go with this whole look?" → target_category="shoes", seed_scope="outfit"
- seed_category helps pick the RIGHT seed when multiple items are visible in frame
- seed_scope="outfit" means combine ALL major garments as seed (not just one item)
- If user says "this/that" with no specific item name, don't extract seed_category (let frame analysis decide)

IMPORTANT (general):
- If user asks "how do I look", "what do you think", "does this work" -> analyze_outfit (general feedback)
- If user says "rate my outfit", "give me a score", "rate this" -> rate_outfit (explicit numerical rating)
- PAST-SESSION RECALL: If the user asks what they wore / what Eura picked / what they did for a past occasion — "what did I wear for that interview", "what about Sarah's wedding", "what did we pick last time", "remember the fit for X", "what did I do for the date last week" — this is a RECALL of a past session, not a schedule query. Route to fashion_question. The coaching prompt receives Tier 2 recalls automatically, so the handler will have the past outfit in context. Do NOT route to check_schedule — that returns calendar state, which is different from wardrobe memory.
- ACTIVE COACHING CONTINUATIONS (when LIVE COACHING CONTEXT appears above and FSM is coaching_*, camera on OR off):
  * "should I swap [anything/the X]?", "would different [shoes/pants/etc] help?", "what about the [X]?", "change the [X]" -> suggest_improvements (improvement request on what they have on or discussed)
  * "more put-together", "a bit more polished", "cleaner", "tighter" (as a reaction to coaching) -> suggest_improvements
  * "don't suggest X", "I told you about X", "not X" (referencing a stated preference) -> suggest_improvements (preference reassertion)
  * "good to go?", "am I good?", "is this right?", "does this work now?", "what would help" -> analyze_outfit (continuation of the current coaching read)
  * Outfit generation, refinement, and rejection routing are not part of the current taxonomy. Treat any "change the top", "build me an outfit", "another option" follow-ups as suggest_improvements or analyze_outfit.
- BUILD-ME-AN-OUTFIT IS FIRST-CLASS. "make me an outfit", "build me a fit", "put together a look", "style me", "what should I wear", "an outfit for a trail run" -> create_outfit. A named-person reference such as "dress me like Zendaya" remains celebrity_style.
- If user shares emotions/personal things -> small_talk (e.g., "I'm nervous", "had a rough day")
- EMOTION WINS OVER IMPLICIT OCCASION: If the user leads with an emotional frame ("feeling X", "I'm nervous/excited/stressed", "had a rough day", "can't believe", "freaking out"), classify as small_talk EVEN IF they also mention an upcoming event or activity. Examples:
  * "feeling nervous about tomorrow's interview" → small_talk
  * "I'm stressed about this wedding" → small_talk
  * "had a rough day at work" → small_talk
  * "just got promoted actually" → small_talk (celebration, not a request)
- PURCHASE REGRET IS A QUESTION, NOT VENTING: if the user reports a PROBLEM with a garment they own or bought — it pills, it's scratchy, it fell apart, it feels cheap, it wasn't worth the money — classify as fashion_question EVEN IF the frame is a statement or a complaint rather than a question. They are asking why it happened; the buying frame is not small talk. This is the complement to EMOTION WINS above: emotion about an EVENT is small_talk, a problem with a GARMENT is a fashion question. Examples:
  * "did I get ripped off" → fashion_question
  * "I bought a cashmere sweater and it pills" → fashion_question
  * "I spent $200 on this and it looks terrible after one wash" → fashion_question
  * "I think this shirt is cheap quality" → fashion_question
  * "I keep buying stuff that falls apart" → fashion_question
  * "this wool feels scratchy, is something wrong with it" → fashion_question
  REQUIRES A PROBLEM. A purchase with no complaint is still small_talk:
  * "just bought a new coat" → small_talk (no problem stated)
  * "I love this jacket I got" → small_talk (positive, not a question)
- If user asks fashion knowledge questions -> fashion_question (e.g., "what matches navy?", "how to wear blazers?")
- "do X and Y go together?", "does X match Y?", "how do X and Y pair?" (specific named items) -> check_compatibility (NOT analyze_outfit or find_complementary)
- CLOSING SIGNALS: If the user is settling on / accepting a look rather than asking for feedback — "I'm going with this", "rolling with it", "I'll do that", "I feel good about this now", "I'm set", "that works, I'm good" — route to general_chat (NOT analyze_outfit). "this/it" here is a decision, not a request to be re-rated.
- suggest_improvements is for feedback on user's OWN photo/outfit
- "what watch should I wear", "which belt", "any jewelry" -> accessory_question (NOT fashion_question — this is about THEIR outfit, not general knowledge)
- "cologne", "perfume", "fragrance", "scent" -> scent_question
- "hair", "grooming", "tuck or untuck", "roll my sleeves" -> grooming_question
- If multiple intents, order by logical execution priority (1 = first)
- Extract all parameters mentioned in the request
- For vague references like "that one", "it", note in params
- Only use unclear if NOTHING fits - it's the absolute last resort

Respond with ONLY valid JSON array, no other text:
[
  {{
    "intent": "intent_name",
    "params": {{"key": "value"}},
    "priority": 1
  }}
]

{f"Recent conversation:{chr(10)}{context_str}{chr(10)}" if context_str else ""}{flow_context_str}{coaching_context_str}
User's message: "{user_input}" """

    try:
        # Call OpenAI with the full classification prompt (taxonomy + user input)
        client = _get_intent_client()
        response = await client.analyze_with_text_async(
            prompt=prompt,
            max_tokens=250,
            temperature=0.2,  # Low temp for more consistent classification
            system_message=system_msg,
        )

        # Parse JSON response — analyze_with_text returns the parsed JSON
        # directly when the response is valid JSON (list or dict), or a dict
        # with a 'response' key containing raw text when it's not.
        if isinstance(response, list):
            # Already parsed as JSON array — use directly
            intents = response
        elif isinstance(response, dict):
            # Handle structured dict outputs (e.g. {"intents": [...]}) before
            # falling back to text extraction from {"response": "..."} wrapper
            if "intents" in response and isinstance(response["intents"], list):
                intents = response["intents"]
            elif "intent" in response and isinstance(response["intent"], str):
                intents = [response]
            else:
                response_text = response.get("response", "[]")

                # Extract JSON from markdown code blocks if present
                if "```json" in response_text:
                    json_match = re.search(r"```json\s*\n(.*?)\n```", response_text, re.DOTALL)
                    if json_match:
                        response_text = json_match.group(1)
                elif "```" in response_text:
                    json_match = re.search(r"```\s*\n(.*?)\n```", response_text, re.DOTALL)
                    if json_match:
                        response_text = json_match.group(1)

                intents = json.loads(response_text.strip())
        else:
            logger.error(f"Unexpected response type: {type(response)}")
            return [{"intent": "unclear", "params": {}, "priority": 1}]

        # Validate structure
        if not isinstance(intents, list):
            logger.error(f"Invalid intent format: {intents}")
            return [{"intent": "unclear", "params": {}, "priority": 1}]

        # Ensure all required fields
        from controller.intent_to_state import MINI_ONLY_INTENTS

        validated_intents = []
        for intent_data in intents:
            if not isinstance(intent_data, dict) or "intent" not in intent_data:
                continue

            intent_name = intent_data.get("intent", "unclear")
            if intent_name == "create_outfit":
                import utils.config as cfg

                if not getattr(cfg, "EURA_CREATE_OUTFIT_ENABLED", True):
                    intent_name = "fashion_question"
            # Defensive: LLM output occasionally returns {"params": null} or
            # {"params": "..."}. Handlers downstream call params.get(...) and
            # would crash on a non-dict. Coerce to {} when the type is wrong
            # so the validation pass guarantees handlers see a dict.
            raw_params = intent_data.get("params")
            params = raw_params if isinstance(raw_params, dict) else {}
            validated_intents.append(
                {
                    "intent": intent_name,
                    "params": params,
                    "priority": intent_data.get("priority", 999),
                    "requires_research": intent_name in RESEARCH_INTENTS,
                    "requires_4o": intent_name not in MINI_ONLY_INTENTS,
                }
            )

        # Sort by priority
        validated_intents.sort(key=lambda x: x["priority"])

        if not validated_intents:
            logger.warning("No valid intents parsed, returning unclear")
            return [{"intent": "unclear", "params": {}, "priority": 1}]

        # 2026-05-26: [PIPELINE] Stage 3 — method=llm (gpt-4o-mini classification).
        logger.info(
            f"[PIPELINE] stage=intent_classify | method=llm | count={len(validated_intents)} | "
            f"intents={[i['intent'] for i in validated_intents]}"
        )
        _record_decision("llm", validated_intents)
        return validated_intents

    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse intent JSON: {e}")
        logger.error(f"Response was: {response_text}")
        return [{"intent": "unclear", "params": {}, "priority": 1}]

    except Exception as e:
        logger.error(f"Intent classification failed: {e}")
        return [{"intent": "unclear", "params": {}, "priority": 1}]


def classify_chat_type(user_input: str) -> str:
    """
    Classify general chat type (greeting, thanks, etc.) without OpenAI.
    Used as fallback for simple conversational patterns.

    IMPORTANT: Only matches SHORT, simple phrases to avoid false positives.
    Complex requests should fall through to OpenAI classification.

    Args:
        user_input: User's message

    Returns:
        Chat type: 'greeting', 'thanks', 'goodbye', 'confirmation', or 'unknown'
    """
    text = user_input.lower().strip()

    # Remove punctuation for comparison
    import string

    text_clean = text.rstrip(string.punctuation)

    # Greetings - exact matches or starts with
    greeting_patterns = [
        "hi",
        "hey",
        "hello",
        "hi mira",
        "hey mira",
        "hello mira",
        "good morning",
        "good afternoon",
        "good evening",
        "sup",
        "what's up",
    ]
    for pattern in greeting_patterns:
        if text_clean == pattern or (len(text_clean) <= 15 and text_clean.startswith(pattern + " ")):
            return "greeting"

    # Thanks - exact matches
    thanks_patterns = ["thanks", "thank you", "thanks mira", "thank you mira", "thx", "ty", "appreciate it"]
    if text_clean in thanks_patterns:
        return "thanks"

    # Goodbyes - exact matches
    goodbye_patterns = ["bye", "goodbye", "see you", "talk later", "gotta go", "bye mira", "see ya"]
    if text_clean in goodbye_patterns:
        return "goodbye"

    # Confirmations - exact matches only
    confirmation_patterns = ["yes", "yeah", "yep", "sure", "ok", "okay", "sounds good", "perfect", "yup"]
    if text_clean in confirmation_patterns:
        return "confirmation"

    return "unknown"
