"""
Live web-search enrichment for the coaching pipeline.

When a user asks about an entity the curated corpus doesn't cover (an uncovered
celebrity, brand, or trend), this module fires a Tavily search *in parallel* with
intent classification and returns article snippets that get injected into the
coaching prompt as a `SOURCED CONTEXT` section.

Design contract (see backend/TAVILY_INTEGRATION_PLAN.md):
  - Additive and fallback-safe. Never raises into the pipeline; on any failure
    the coaching prompt builds exactly as it does today.
  - Two-gate trigger: FIRE on a fast regex entity signal (condition 1);
    INJECT only if the selector surfaced no entity-specific curated entry
    (condition 2, checked at prompt-build time). A curated entry always wins.
  - Optional. If TAVILY_API_KEY is unset or EURA_WEB_ENRICHMENT_ENABLED is off,
    nothing fires.
  - Never on the blocking path. The search runs on a worker thread via
    asyncio.to_thread and is awaited with a bounded budget.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from utils.config import EURA_WEB_ENRICHMENT_ENABLED, TAVILY_API_KEY

logger = logging.getLogger("web_enrichment")

# Search budget from fire to give-up. 4.0s (not 3.0) because cold niche searches
# hit 4.7-5.3s (TAVILY_FILTER_COMPARISON) — exactly the first-ask queries where
# enrichment matters most. The await is late (post intent-classification), so the
# incremental wait at the await point stays small. Tunable per §9b latency results.
ENRICHMENT_DEADLINE_SEC: float = 4.0

# 2026-05-27: Fix 10 — brand queries get an extra 2s. Live testing showed Samuel
# Zelig enrichment dropped at the 4.0s budget, after which Haiku hallucinated a
# "clean tailoring, quiet luxury" description from training data — completely
# wrong (Samuel Zelig is artistic embroidered statement pieces). A 6s response
# with real brand info beats a 4s response with confident misinformation. Trends
# and celebrities keep the tighter 4s budget because Haiku's training data is
# usually adequate there and the enrichment is nice-to-have, not essential.
BRAND_ENRICHMENT_DEADLINE_SEC: float = 6.0

# Advanced search bills 2 credits/call (basic = 1). Used only for cost logging.
ADVANCED_SEARCH_CREDITS: int = 2

# Top-N articles injected into the prompt.
MAX_ARTICLES: int = 3

QueryType = str  # "celebrity" | "brand" | "trend"


@dataclass
class SourcedContext:
    """Carried through context["sourced_context"] into the coaching prompt."""

    query_type: QueryType
    entity: str
    block: str  # pre-formatted article body for the prompt (SOURCE: url\n<text> ...)
    meta: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Condition 1 — trigger detection (fast regex; no LLM, no I/O)
# ---------------------------------------------------------------------------

# Aesthetic/trend terms. Lowercase substring match — these are known terms, so
# matching is high-confidence. Living document: extend as trends emerge.
TREND_KEYWORDS: tuple[str, ...] = (
    "gorpcore",
    "quiet luxury",
    "old money",
    "coastal cowboy",
    "coastal grandma",
    "mob wife",
    "blokecore",
    "techwear",
    "normcore",
    "cottagecore",
    "dark academia",
    "y2k",
    "barbiecore",
    "tomato girl",
    "office siren",
    "indie sleaze",
    "gorp",
    "stealth wealth",
    "ballet flats",
    "opium",
)

# Apostrophe characters STT may emit: straight (U+0027) and curly (U+2019).
# Built from an explicit escape so no ambiguous unicode char sits in the source
# (ruff RUF001). Mirrors the U+2019 convention in
# knowledge_selector._CELEBRITY_QUERY_SIGNALS.
_APOS = "'" + chr(0x2019)  # straight + curly apostrophe (no literal ambiguous char)

# A capitalized proper-noun capture: 1-3 Title-cased tokens. Conservative on
# purpose (start tight, log misses, loosen later). Allows ".", apostrophes, and
# hyphens inside names (A.P.C., O'Connor, Aime). Requires an initial uppercase
# letter so STT lowercase filler ("look like i tried") does not false-fire.
#
# A lowercase connector may sit BETWEEN two capitalised tokens ("Tyler the Creator",
# "Comme des Garcons", "Dries van Noten"). Without it the capture stopped at "Tyler" and
# "How does Tyler the Creator dress" never matched its pattern at all (Round 2, W8).
_NAME_CONNECTOR = r"(?:the|of|de|des|du|da|di|del|la|le|van|von)"
_NAME = rf"[A-Z][\w.{_APOS}\-]+(?:\s+(?:{_NAME_CONNECTOR}\s+){{0,2}}[A-Z][\w.{_APOS}\-]+){{0,2}}"

# Case-insensitive sibling of _NAME for STT-lowercased input. Defined here (before
# the pattern tuples that reference it) so module load order is satisfied. The
# leading negative-lookahead rejects determiner/possessive-led captures ("my dog",
# "the row", "this fit"); precision otherwise leans on the post-filter chain since
# capitalization no longer discriminates proper nouns. Used by _BRAND_STRONG_PATTERNS
# (1-2), _FASHION_FALLBACK_ENTITY_PATTERNS, and (non-greedy variant) the LC defs.
_LC_NAME = (
    rf"(?!(?:my|the|this|that|your|his|her|their|our|a|an|some|any|every|those|these)\s)"
    rf"[\w.{_APOS}\-]+(?:\s+[\w.{_APOS}\-]+){{0,2}}"
)

# Celebrity: "dress/style like X", "X's style/look/vibe", "how does X dress".
# Extends knowledge_selector._CELEBRITY_QUERY_SIGNALS with capturing groups.
_CELEBRITY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"(?:dress|style)\s+(?:like|similar to)\s+(?P<e>{_NAME})"),
    re.compile(rf"(?P<e>{_NAME})[{_APOS}]s\s+(?:style|look|vibe|fit|outfits?|aesthetic|wardrobe)\b"),
    # `How` is case-insensitive: a sentence-initial capital used to sink the whole pattern.
    re.compile(rf"(?i:how)\s+(?:does|do|did|to)\s+(?:i\s+)?(?P<e>{_NAME})\s+dress"),
)

# 2026-05-27: Fix 11 — pronoun/determiner negative lookahead. Live testing showed
# "is that played out" capturing "that" as the entity (then a wasted Tavily call
# for "that played out"). Single source of truth so every capture site shares the
# filter; the leading `\b` ensures we match whole words ("they" vs "their").
_PRONOUN_GUARD = r"(?!(?:that|this|it|they|them|those|these|what|which|who|he|she)\b)"

# Brand assessment/purchase phrasings (strong "is it worth" purchase signal goes
# to brand allowlist; soft "what do you think about" is ambiguous -> exclude-only).
# Also: "should i get/buy/cop X" — Fix 11 shopping signal so e.g. "should i get
# some new balance 990s" pulls the brand+model instead of leaving it to the trend
# regex (which used to capture "that" from the rhetorical follow-up).
# Patterns 1-2 use the case-insensitive _LC_NAME (+ re.I) so STT-lowercased brand
# names ("is jacquemus worth it") capture, mirroring the "should i get X" pattern
# below which already does this. _LC_NAME's leading negative-lookahead blocks
# determiner-led captures ("is the row worth it" → no match), and the branch-3
# post-filters (_NON_ENTITY_TOKENS + length) keep "is it worth it" out.
# KNOWN IMPRECISION: case-sensitive _NAME used to bound the capture for free (it
# only extended over Title-case tokens), so trailing/leading lowercase fillers
# were excluded. Lowercase STT has no case signal, so these frames can over-
# capture filler ("...jacquemus lately" → "jacquemus lately"; "is buying X worth
# it" → "buying X"). The entity still contains the brand and routes to brand
# enrichment (strictly better than the prior coverage_gap → hedge deflection);
# tightening the trailing boundary is deferred precision work (no complete filler
# set exists in _COMMON_ENGLISH_STOP today).
_BRAND_STRONG_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"is\s+(?P<e>{_LC_NAME})\s+worth\s+(?:it|the)", re.I),
    re.compile(rf"what[{_APOS}]?s\s+the\s+deal\s+with\s+(?P<e>{_LC_NAME})", re.I),
    re.compile(
        rf"should\s+i\s+(?:get|buy|cop|grab|snag|pick\s+up)\s+(?:some\s+|a\s+|an\s+|the\s+)?"
        rf"(?P<e>{_NAME}(?:\s+\d+\w*)?)",
        re.I,
    ),
)
_AMBIGUOUS_ENTITY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"what\s+do\s+you\s+think\s+(?:about|of)\s+(?P<e>{_NAME})"),
    re.compile(rf"what[{_APOS}]?s\s+(?P<e>{_NAME})\s+like\b"),
)

# 2026-05-27: Fix 20 — open-ended definition / hearsay patterns. Live bug:
# "What is Samuel Zelig. I heard its a cool brand" → no pattern matched →
# enrichment skipped → Haiku hallucinated "relaxed, well-made basics". The
# existing `_AMBIGUOUS_ENTITY_PATTERNS` only catch trailing qualifiers ("X
# like", "X now"). These three cover the bare forms — "what is X", "who is X",
# "I heard (of/about/that) X" — and use case-sensitive _NAME so the entity
# must be a Proper Noun (avoids "what is fashion?" / "what is the weather?"
# false fires). Prefix verbs stay case-insensitive via `(?i:...)` group.
_BRAND_DEFINITION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"(?i:^what(?:[{_APOS}]?s|\s+is)\s+)(?P<e>{_NAME})\b"),
    re.compile(rf"(?i:^who(?:[{_APOS}]?s|\s+is)\s+)(?P<e>{_NAME})\b"),
    # Note: "I heard" uses \b (word boundary), not ^, so it fires anywhere in
    # the input — covers "Hey, I heard ...", "yo i heard ...", etc. The other
    # two patterns anchor with ^ because "what is" / "who is" mid-sentence
    # tends to introduce a sub-clause rather than the entity of interest.
    re.compile(rf"(?i:\bi\s+heard\s+(?:of\s+|about\s+|that\s+)?)(?P<e>{_NAME})\b"),
)

# Trend lifecycle phrasings that capture an out-of-list aesthetic term.
# The _PRONOUN_GUARD blocks "that"/"this"/"it" from being captured here.
_TREND_PHRASE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"is\s+{_PRONOUN_GUARD}(?P<e>[a-z][\w{_APOS}\- ]{{2,30}}?)\s+(?:still\s+(?:a thing|relevant|in|cool|alive)|dead|over|played out)"
    ),
    re.compile(rf"(?:what\s+is|what[{_APOS}]?s)\s+{_PRONOUN_GUARD}(?P<e>[a-z][\w{_APOS}\- ]{{2,30}}?)\s+now\b"),
    # `\b` anchor is required — without it .search slides past the
    # pronoun guard and captures the suffix ("that trend" → entity="hat").
    re.compile(rf"\b{_PRONOUN_GUARD}(?P<e>[a-z][\w{_APOS}\- ]{{2,30}}?)\s+trend\b"),
)

# 2026-05-27: Fix 1 — fashion-intent fallback for STT-lowercased brand names.
# The existing _NAME pattern requires `[A-Z]` start, so brand names Hume
# transcribes lowercase ("samuel zelig", "bode") never trigger. These patterns
# are case-insensitive AND tightened: require sentence punctuation OR end-of-
# string anchor so they don't bleed into the middle of long sentences, and
# require explicit entity-reference phrase prefixes. A stopword filter
# (_NON_ENTITY_TOKENS) drops pronouns/common phrases that satisfy the prefix
# but aren't real entities ("what about it?" / "what do you think about my fit?").
# Triple safety net: tight prefixes → stopword filter → Tavily editorial
# allowlist + condition 2 (curated entry check at injection time).
# Negative lookahead at the front rejects entity captures that start with a
# possessive/article ("my dog", "the row", "this fit") — the stopword set only
# catches whole-phrase matches, so per-token leading-word filter sits here.
# (_LC_NAME is defined near _NAME above so the earlier _BRAND_STRONG_PATTERNS
# can reference it.)
_FASHION_FALLBACK_ENTITY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"what\s+do\s+you\s+think\s+(?:about|of)\s+(?P<e>{_LC_NAME})\s*[?.!]*\s*$", re.I),
    re.compile(rf"what\s+about\s+(?P<e>{_LC_NAME})\s*[?.!]*\s*$", re.I),
    re.compile(rf"(?:tell\s+me\s+about|heard\s+(?:of|about))\s+(?P<e>{_LC_NAME})\s*[?.!]*\s*$", re.I),
)

# 2026-05-27: Round 8 — lowercase variants of Fix 20 (`what is X` / `who is X`
# / `i heard X`). Voice STT delivers everything lowercase and won't capitalize
# unknown proper nouns, so post-STT this is the PRIMARY path — its precision
# IS the voice-mode enrichment precision. Three design constraints:
#
#   1. \b anchor (not ^): STT prepends filler ("uh what is...", "so what's..."),
#      so leading-token tolerance is required.
#   2. Non-greedy _LC_NAME (`{0,2}?`) plus a boundary lookahead so the
#      capture stops at sentence-end / copula / conjunction / preposition.
#      Without this, "what is samuel zelig i heard..." would greedy-capture
#      "samuel zelig i" instead of "samuel zelig".
#   3. The post-filter chain (run on every fallback match) does the
#      precision work — see the `_looks_like_*` helpers. Capitalization was
#      silently filtering generic-noun candidates on the uppercase path;
#      with caps gone, the exclusion sets carry that load.
_LC_NAME_NG = (
    rf"(?!(?:my|the|this|that|your|his|her|their|our|a|an|some|any|every|those|these"
    rf"|something|anything|nothing|everything|someone|anyone|everyone)\s)"
    rf"[\w.{_APOS}\-]+(?:\s+[\w.{_APOS}\-]+){{0,2}}?"
)
_LC_BOUNDARY = (
    r"(?="
    r"\s*[?.!,;:]"  # sentence punctuation
    r"|\s+(?:"
    r"i|i[’']?ve|i[’']?m"  # first-person follow-up
    r"|and|but|or|so|then|because|though|tho|right|yeah|like"  # conjunctions / fillers
    r"|is|was|are|were|do|does|did|has|have|had|will|would|could|should"  # auxiliaries / copulas
    r"|in|from|at|on|for|with|by|of|to|that|this"  # prepositions
    r")\b"
    r"|\s*$)"
)
_LC_DEFINITION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\bwhat(?:\s+is|[{_APOS}]?s)\s+(?P<e>{_LC_NAME_NG}){_LC_BOUNDARY}", re.I),
    re.compile(rf"\bwho(?:\s+is|[{_APOS}]?s)\s+(?P<e>{_LC_NAME_NG}){_LC_BOUNDARY}", re.I),
    re.compile(rf"\bi\s+heard\s+(?:of\s+|about\s+|that\s+)?(?P<e>{_LC_NAME_NG}){_LC_BOUNDARY}", re.I),
)

# 2026-05-27: Fix 15 — common fashion vocabulary that must never be extracted
# as a brand entity. Live bug: "what do you think of necklaces" produced
# enrichment_fire | type=brand | entity='necklaces' → Tavily timed out at 5s
# → +6.7s of dead latency. Common fashion words pass the entity-shape checks
# (lowercase, multi-word permitted) but are clearly not brands. This set is
# the post-extraction filter — fast frozenset membership, applied uniformly
# across all entity-yielding patterns at the end of detect_enrichment_trigger.
_COMMON_FASHION_WORDS: frozenset[str] = frozenset(
    {
        # Clothing items
        "shirt",
        "shirts",
        "pants",
        "jeans",
        "jacket",
        "jackets",
        "coat",
        "coats",
        "hoodie",
        "hoodies",
        "sweater",
        "sweaters",
        "tee",
        "tees",
        "t-shirt",
        "shorts",
        "blazer",
        "blazers",
        "suit",
        "suits",
        "dress",
        "dresses",
        "vest",
        "vests",
        "cardigan",
        "cardigans",
        "polo",
        "polos",
        "chinos",
        "trousers",
        "joggers",
        "sweatpants",
        "overcoat",
        # Footwear
        "sneakers",
        "boots",
        "shoes",
        "loafers",
        "sandals",
        "slides",
        "mules",
        "oxfords",
        "derbies",
        "chelsea",
        "trainers",
        # Accessories
        "necklace",
        "necklaces",
        "bracelet",
        "bracelets",
        "ring",
        "rings",
        "watch",
        "watches",
        "chain",
        "chains",
        "earring",
        "earrings",
        "belt",
        "belts",
        "hat",
        "hats",
        "cap",
        "caps",
        "scarf",
        "scarves",
        "sunglasses",
        "glasses",
        "bag",
        "bags",
        "wallet",
        "wallets",
        "jewelry",
        "jewellery",
        "piercing",
        "piercings",
        # Fabrics / materials
        "linen",
        "cotton",
        "denim",
        "leather",
        "suede",
        "wool",
        "silk",
        "cashmere",
        "polyester",
        "nylon",
        "canvas",
        "corduroy",
        "flannel",
        "mesh",
        "satin",
        "velvet",
        "tweed",
        "chambray",
        # Style concepts
        "outfit",
        "outfits",
        "style",
        "fashion",
        "look",
        "looks",
        "fit",
        "wardrobe",
        "closet",
        "layering",
        "layers",
        "accessories",
        "streetwear",
        "workwear",
        "athleisure",
        "formalwear",
        "menswear",
        # Generic English that slipped through other guards historically
        "clothes",
        "clothing",
        "piece",
        "pieces",
        "item",
        "items",
    }
)


# 2026-05-27: Fix 17 — common English stop phrases that aren't fashion vocab
# but still get extracted as "brand" entities. Live bug: "what about weather
# wise" → entity='weather wise' → wasted Tavily call. Parallel to
# _COMMON_FASHION_WORDS — same multi-token "all members" logic — but covers
# general English (adverbs, comparison words, conversation fillers) rather
# than clothing/accessory vocab.
_COMMON_ENGLISH_STOP: frozenset[str] = frozenset(
    {
        # Adverbial "X wise" patterns the user inevitably says
        "wise",
        "weather wise",
        "price wise",
        "style wise",
        "quality wise",
        "basically",
        "honestly",
        "actually",
        "literally",
        "probably",
        # 2026-06: intensifier/hedge adverbs that get captured as trend entities
        # via the trend-phrase branch (live bug: "is totally played out" →
        # entity="totally"). Caught here by _looks_like_common_english_phrase.
        "totally",
        "definitely",
        "absolutely",
        "completely",
        "seriously",
        "just",
        "pretty",
        "super",
        "so",
        "still",
        "like",
        "sorta",
        "maybe",
        "also",
        # 2026-06: common color words captured as trend/fallback entities
        # (live bug: Round 1 Theo T2 — "navy" matched as a trend entity →
        # entity="navy", wasted Tavily call). A bare color is not a trend/brand
        # entity; "navy Carhartt jacket" still fires on the brand via the
        # brand/trend branch (the filter only rejects when the WHOLE entity is a
        # stop token). Same mechanism as the intensifier guard above.
        "navy",
        "olive",
        "burgundy",
        "charcoal",
        "cream",
        "rust",
        "sage",
        "tan",
        "slate",
        "ivory",
        "mauve",
        "taupe",
        "khaki",
        "camel",
        "mustard",
        "coral",
        "wine",
        "plum",
        "forest",
        "cobalt",
        # Common adjectives in fashion questions
        "good",
        "bad",
        "best",
        "worst",
        "cheap",
        "expensive",
        "nice",
        "cool",
        "ugly",
        "basic",
        "simple",
        "clean",
        "fresh",
        "fire",
        "mid",
        "solid",
        "hard",
        "soft",
        "heavy",
        "light",
        # Question / conversation words
        "weather",
        "price",
        "cost",
        "budget",
        "money",
        "worth",
        "opinion",
        "thoughts",
        "advice",
        "help",
        "idea",
        "ideas",
        "difference",
        "different",
        "similar",
        "better",
        "worse",
        "today",
        "tomorrow",
        "summer",
        "winter",
        "spring",
        "fall",
        # Round 8 additions — lowercase path is post-STT primary so generic
        # quality adjectives and conversational hedges that the uppercase
        # _NAME never saw (because they're never capitalized in real text)
        # now land in lowercase entity captures. These are the words the
        # probe surfaced.
        "sustainable",
        "ethical",
        "vintage",
        "modern",
        "classic",
        "casual",
        "formal",
        "popular",
        "trendy",
        "hip",
        "stylish",
        "fashionable",
        "right",
        "now",
        "currently",
        "more",
        "less",
        "most",
        "least",
        "very",
        "really",
        "kinda",
        "kind",
        "sort",
        "season",
        "trending",
        "moment",
        # Pronouns / determiners — intentional overlap with _PRONOUN_GUARD
        # (regex-time guard) and _NON_ENTITY_TOKENS (used in pattern 5). This
        # set is the post-extraction safety net for paths the other two miss.
        # Adding a new pronoun? Touch all three.
        "that",
        "this",
        "it",
        "they",
        "them",
        "he",
        "she",
        "we",
        "those",
        "these",
        "something",
        "anything",
        "everything",
        "nothing",
        "someone",
        "anyone",
        "everyone",
    }
)


def _looks_like_common_english_phrase(entity: str) -> bool:
    """True if the entity is a common English stop phrase (adverb, comparison
    word, conversation filler). Mirrors _looks_like_common_fashion_word —
    direct phrase match OR all tokens in the set."""
    s = entity.lower().strip()
    if s in _COMMON_ENGLISH_STOP:
        return True
    tokens = [t for t in re.split(r"\s+", s) if t]
    return all(t in _COMMON_ENGLISH_STOP for t in tokens)


# Step 5 coverage-hedge (Option 1). Substrings that mark a turn as a request for
# SPECIFIC named recommendations — brands, "worth it", which-ones, where-to-buy.
# These are the fabrication-prone asks: when no proper-noun entity resolves
# enrichment (the category-phrase case, e.g. "are japanese denim brands worth
# it"), the model is tempted to free-generate named brands/prices the corpus
# never supplied. Kept on the brand/worth/recommendation axis so generic styling
# turns ("what should I wear") do NOT trip it. Coverage-quality is NOT keyed on
# fired-entry coverage_score — measured Round 4, that proxy ranks the jp_denim
# fabrication turn (max cov ~2.0) ABOVE a genuinely-covered turn (gorpcore ~1.17),
# because it measures keyword overlap, not whether the corpus answers the named
# ask. The discriminating signal is "named-specifics ask + no entity resolved".
_SPECIFICS_ASK_SIGNALS: tuple[str, ...] = (
    "brand",  # brand / brands / branded
    "worth it",
    "worth the",
    "worth buying",
    "worth the money",
    "which one",
    "which ones",
    "recommend",
    "what label",
    "what should i buy",
    "where do i get",
    "where can i get",
    "where do i buy",
)


def _looks_like_specifics_ask(transcript: str) -> bool:
    """True if the turn asks for SPECIFIC named recommendations (brands / worth-it
    / which-ones / where-to-buy). Used to relabel a no-entity enrichment drop as
    `coverage_gap` (Step 5) so the fabrication-prone category-phrase case is
    observable and distinct from a benign no_candidate. Never raises."""
    if not isinstance(transcript, str) or not transcript.strip():
        return False
    lower = transcript.lower()
    return any(sig in lower for sig in _SPECIFICS_ASK_SIGNALS)


def _names_known_brand(transcript: str) -> bool:
    """True if the transcript names a brand_graph-curated brand (case-insensitive,
    word-boundary). Such brands deliberately skip Tavily — their curated take is
    injected via the brand_graph block — so a specifics-ask about them is COVERED,
    not a coverage_gap, even though the trigger resolves no fetch entity. Mirrors
    `_looks_like_known_brand`'s lazy-import + never-raise contract."""
    if not isinstance(transcript, str) or not transcript.strip():
        return False
    try:
        from services.fashion.brand_graph import get_brand_graph

        return bool(get_brand_graph().detect_brands_in_text(transcript))
    except Exception:
        return False


def _looks_like_generic_phrase(entity: str) -> bool:
    """Round 8 — multi-token generic-phrase filter spanning both vocab sets.
    The single-set helpers fail open on phrases like "good fit" (good = stop,
    fit = fashion) or "sustainable fashion" (sustainable = stop, fashion =
    fashion) because each token sits in a different set. This helper checks
    against the UNION of both vocab sets — if every token is generic vocab
    regardless of which set, the phrase is generic.

    Only applies to multi-token phrases; single-token entities use the
    per-set helpers above (which already cover direct membership).
    """
    s = entity.lower().strip()
    if not s:
        return False
    tokens = [t for t in re.split(r"\s+", s) if t]
    if len(tokens) < 2:
        return False
    combined = _COMMON_FASHION_WORDS | _COMMON_ENGLISH_STOP
    return all(t in combined for t in tokens)


def _looks_like_common_fashion_word(entity: str) -> bool:
    """True if the entity (lowercased, whitespace-trimmed) is a generic fashion
    word — accessory, fabric, style concept. Multi-token entities are checked
    word-by-word: any token that's a common fashion word AND no token that's
    not → reject ("leather boots", "summer layering"). Single-word common
    matches are also rejected ("necklaces", "linen").

    Contract: all callers must pass a non-empty string. The detect_enrichment_
    trigger branches all guard with `if entity and ...` before invoking; an
    empty entity is a caller bug, not an input case to handle here.
    """
    s = entity.lower().strip()
    if s in _COMMON_FASHION_WORDS:
        return True
    tokens = [t for t in re.split(r"\s+", s) if t]
    # All-fashion-vocab multiword phrase ("leather boots", "summer layering").
    # `tokens` is non-empty by contract (entity is non-empty post-strip).
    return all(t in _COMMON_FASHION_WORDS for t in tokens)


# Phrases that satisfy the fallback prefixes but aren't real entities. Lowercased
# tokens / short phrases — pronouns, generic outfit references, conversational fillers.
_NON_ENTITY_TOKENS: frozenset[str] = frozenset(
    {
        "this",
        "that",
        "it",
        "the",
        "my",
        "your",
        "his",
        "her",
        "their",
        "our",
        "him",
        "them",
        "us",
        "me",
        "you",
        "myself",
        "yourself",
        "the outfit",
        "my outfit",
        "the fit",
        "my fit",
        "the look",
        "my look",
        "this look",
        "that look",
        "this fit",
        "that fit",
        "this outfit",
        "that outfit",
        "everything",
        "anything",
        "nothing",
        "something",
        "stuff",
        "things",
        "yes",
        "no",
        "maybe",
        "ok",
        "okay",
        "sure",
        "cool",
        # Greeting particles. "Yo, what's up?" matched the lowercase `what is X` pattern as
        # brand 'up' and fired Tavily on the opener of a live voice session (prod 2026-09-10,
        # 3.6s, 4.4k chars injected into small talk). "what's new / good / happening / going on"
        # are the same shape.
        "up",
        "new",
        "good",
        "next",
        "wrong",
        "going",
        "going on",
        "happening",
        "popping",
        "poppin",
        "the move",
        "the plan",
        "the deal",
    }
)

# Round 2 (W8) — an entity made ENTIRELY of garment, colour or attribute vocabulary is a
# question about clothes, not a name. Round 1 measured four such firings as brands ("sleeve
# length", "colors", "shoes though", "worth buying"), each a ~4s Tavily call. ALL tokens must
# be generic, so a real name that merely contains one ("Red Wing", "Stone Island", "Black
# Crows") still passes.
_ATTRIBUTE_NOUNS: frozenset[str] = frozenset(
    {
        "color",
        "colors",
        "colour",
        "colours",
        "length",
        "lengths",
        "fit",
        "fits",
        "sleeve",
        "sleeves",
        "collar",
        "collars",
        "hem",
        "inseam",
        "rise",
        "size",
        "sizes",
        "sizing",
        "cut",
        "cuts",
        "fabric",
        "fabrics",
        "material",
        "materials",
        "texture",
        "pattern",
        "patterns",
        "print",
        "prints",
        "shade",
        "shades",
        "tone",
        "tones",
        "width",
        "lapel",
        "lapels",
        "break",
        "taper",
        "drape",
        "weight",
        "price",
        "quality",
    }
)
# Trailing talk that rides along on a lowercase capture ("shoes though", "worth buying").
_CAPTURE_FILLER: frozenset[str] = frozenset(
    {
        "though",
        "then",
        "really",
        "too",
        "instead",
        "again",
        "anyway",
        "worth",
        "buying",
        "wearing",
        "getting",
        "going",
        "looking",
        "doing",
        "trying",
        "shopping",
        "thinking",
    }
)


def _looks_like_attribute_phrase(entity: str) -> bool:
    """True when every token is garment / colour / attribute vocabulary or capture filler."""
    from services.mart.garment_vocab import COLOR_MODIFIERS, GARMENT_NOUNS

    tokens = [t.strip(".,!?'\"" + chr(0x2019)) for t in entity.lower().split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return False
    generic = GARMENT_NOUNS | COLOR_MODIFIERS | _ATTRIBUTE_NOUNS | _CAPTURE_FILLER | _COMMON_FASHION_WORDS
    return all(t in generic for t in tokens)


def _clean_entity(raw: str) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip().strip(".,!?'\"" + chr(0x2019))).strip()


# 2026-05-27: Round 7 diagnostic — `candidates=` field for stage=enrichment.
# Read-only. Walks every entity-capture pattern WITHOUT applying any filter or
# precedence; returns the raw set of substrings that any branch could have
# captured. detect_enrichment_trigger remains the authority for what actually
# fires; this exists solely to distinguish "no pattern matched at all" from
# "patterns matched but everything was filtered". Behavior-equivalent to a
# no-op when never called.
def _collect_raw_candidates(text: str) -> list[str]:
    if not isinstance(text, str) or not text.strip():
        return []
    raw: list[str] = []
    lower = text.lower()
    try:
        for pat in _CELEBRITY_PATTERNS:
            for m in pat.finditer(text):
                raw.append(_clean_entity(m.group("e")))
        for kw in TREND_KEYWORDS:
            if kw in lower:
                raw.append(kw)
        for pat in _TREND_PHRASE_PATTERNS:
            for m in pat.finditer(lower):
                raw.append(_clean_entity(m.group("e")))
        for pat in _BRAND_STRONG_PATTERNS:
            for m in pat.finditer(text):
                raw.append(_clean_entity(m.group("e")))
        for pat in _AMBIGUOUS_ENTITY_PATTERNS:
            for m in pat.finditer(text):
                raw.append(_clean_entity(m.group("e")))
        for pat in _BRAND_DEFINITION_PATTERNS:
            for m in pat.finditer(text):
                raw.append(_clean_entity(m.group("e")))
        for pat in _FASHION_FALLBACK_ENTITY_PATTERNS:
            for m in pat.finditer(text):
                raw.append(_clean_entity(m.group("e")))
        for pat in _LC_DEFINITION_PATTERNS:
            for m in pat.finditer(text):
                raw.append(_clean_entity(m.group("e")))
    except Exception:
        pass  # Diagnostic must not raise into the caller.
    # Preserve first-seen order, drop duplicates and empties.
    seen: dict[str, None] = {}
    for c in raw:
        if c and c not in seen:
            seen[c] = None
    return list(seen.keys())


# 2026-05-27: Round 7 diagnostic — short token explaining why a candidate
# fails the live filter chain. Mirrors the filter order inside the actual
# patterns in detect_enrichment_trigger so the reported reason matches the
# reason a candidate would actually be dropped. Read-only.
def _explain_drop(entity: str) -> str:
    if not entity:
        return "no_candidate"
    try:
        if _looks_like_known_brand(entity):
            return "curated_covered"
        if _is_curated_trend(entity):
            return "curated_covered"
        if _is_curated_celebrity(entity):
            return "curated_covered"
        if _looks_like_common_fashion_word(entity):
            return "common_fashion_word"
        if _looks_like_common_english_phrase(entity):
            return "stop_phrase"
        if _looks_like_generic_phrase(entity):
            return "generic_phrase"
        if entity.lower() in _NON_ENTITY_TOKENS:
            return "non_entity_token"
    except Exception:
        return "explain_error"
    return "other"


# A8(b) — leading words that mark a captured span as a sentence FRAGMENT, not a
# trend name. "is there that's less still cool" captures "there that's less"; the
# _PRONOUN_GUARD only blocks that/this/it/etc. right after "is", so a "there"-led
# fragment slips through. Real trend names ("old money", "gorpcore", "blokecore")
# never lead with these or contain an apostrophe-s clause.
_FRAGMENT_LEAD_WORDS = frozenset(
    {"there", "here", "that", "this", "it", "they", "them", "those", "these", "well", "so", "just"}
)


def _is_fragment_entity(entity: str) -> bool:
    """True if the captured entity looks like a sentence fragment rather than a
    trend name (leads with a filler/pronoun word, or carries an apostrophe-s
    clause like "that's"/"it's" that no real trend name has)."""
    toks = entity.lower().split()
    if not toks:
        return True
    if toks[0] in _FRAGMENT_LEAD_WORDS:
        return True
    return any(("'s" in t or "’s" in t or "'re" in t) for t in toks)


def detect_enrichment_trigger(transcript: str) -> tuple[QueryType, str] | None:
    """Return (query_type, entity) if an entity/trend query is detected, else None.

    Precedence: celebrity style patterns → trend (keywords/phrasings) → brand
    (strong purchase signal) → ambiguous entity (defaults to celebrity =
    exclude-only, the safest config). Known brands (already in brand_graph) do
    NOT trigger — their curated eura_take wins. Never raises.
    """
    if not isinstance(transcript, str) or not transcript.strip():
        return None
    try:
        text = transcript.strip()
        lower = text.lower()

        # Round 9 — early curated-trend bypass. If a TREND_KEYWORDS term is
        # present AND the corpus already covers it with an entity-specific
        # entry, return None upfront. This prevents downstream brand patterns
        # (LC_DEFINITION etc.) from re-routing the same curated trend as a
        # brand-type Tavily call. Carhartt-style names (in corpus but not in
        # TREND_KEYWORDS) are NOT caught here — they continue to the brand
        # paths and route as expected.
        for kw in TREND_KEYWORDS:
            if kw in lower and _is_curated_trend(kw):
                return None

        # 1. Celebrity style patterns (most specific phrasing).
        for pat in _CELEBRITY_PATTERNS:
            m = pat.search(text)
            if m:
                entity = _clean_entity(m.group("e"))
                if (
                    entity
                    and not _looks_like_known_brand(entity)
                    # Covered celebrity in a "dress like X" query -> skip the fetch that
                    # would be discarded at injection. ONLY on the celebrity branch: the
                    # match is loose (cultural_reference entries name-drop brands like Rick
                    # Owens), so guarding brand/definition branches would falsely suppress
                    # real brand queries. Ambiguous/"who is" phrasings keep their pre-A8
                    # fire-then-discard, which is acceptable and not the Round 1 case.
                    and not _is_curated_celebrity(entity)
                    and not _looks_like_common_fashion_word(entity)
                    and not _looks_like_common_english_phrase(entity)
                    and not _looks_like_generic_phrase(entity)
                ):
                    return ("celebrity", entity)

        # 2. Trend — known keyword anywhere, or a lifecycle phrasing capture.
        # (TREND_KEYWORDS is curated; no fashion-word filter needed there.)
        # Round 9: trends WITH an entity-specific corpus entry are already
        # short-circuited by the early-return above; this loop only reaches
        # keywords that lack curated coverage (which legitimately need Tavily).
        for kw in TREND_KEYWORDS:
            if kw in lower:
                return ("trend", kw)
        for pat in _TREND_PHRASE_PATTERNS:
            m = pat.search(lower)
            if m:
                entity = _clean_entity(m.group("e"))
                # Guard against capturing a person/brand proper noun OR a sentence
                # fragment ("there that's less") here.
                if (
                    entity
                    and len(entity) <= 30
                    and not _is_fragment_entity(entity)
                    and not _looks_like_known_brand(entity)
                    and not _looks_like_common_fashion_word(entity)
                    and not _looks_like_common_english_phrase(entity)
                    and not _looks_like_generic_phrase(entity)
                ):
                    return ("trend", entity)

        # 3. Brand — strong purchase signal → allowlist. Skip if already curated.
        # Patterns 1-2 are case-insensitive (STT-lowercased brands), so the same
        # length + stopword guards used by the lowercase fallback branches (6/7)
        # apply here too — without `_NON_ENTITY_TOKENS`, re.I would let "is it
        # worth it" capture "it".
        for pat in _BRAND_STRONG_PATTERNS:
            m = pat.search(text)
            if m:
                entity = _clean_entity(m.group("e"))
                entity_lower = entity.lower()
                if (
                    entity
                    and 2 <= len(entity) <= 40
                    and entity_lower not in _NON_ENTITY_TOKENS
                    and not _looks_like_attribute_phrase(entity)
                    and not _looks_like_known_brand(entity)
                    and not _looks_like_common_fashion_word(entity)
                    and not _looks_like_common_english_phrase(entity)
                    and not _looks_like_generic_phrase(entity)
                ):
                    return ("brand", entity)

        # 4. Ambiguous "what do you think about X" → exclude-only (celebrity config).
        for pat in _AMBIGUOUS_ENTITY_PATTERNS:
            m = pat.search(text)
            if m:
                entity = _clean_entity(m.group("e"))
                if (
                    entity
                    and not _looks_like_known_brand(entity)
                    and not _looks_like_common_fashion_word(entity)
                    and not _looks_like_common_english_phrase(entity)
                    and not _looks_like_generic_phrase(entity)
                ):
                    return ("celebrity", entity)

        # 5. Brand definition / hearsay (Fix 20, 2026-05-27) — "what is X",
        # "who is X", "I heard X". Routes as "brand"; case-sensitive _NAME
        # so only Proper Nouns extract. Same post-filters as the other
        # branches; the regex order means earlier specific patterns (purchase
        # signal, ambiguous "X like") win first.
        for pat in _BRAND_DEFINITION_PATTERNS:
            m = pat.search(text)
            if m:
                entity = _clean_entity(m.group("e"))
                if (
                    entity
                    and not _looks_like_known_brand(entity)
                    and not _looks_like_common_fashion_word(entity)
                    and not _looks_like_common_english_phrase(entity)
                    and not _looks_like_generic_phrase(entity)
                ):
                    return ("brand", entity)

        # 6. Fashion-intent fallback (Fix 1, 2026-05-27) — lowercase/STT-tolerant
        # entity capture for brand/concept questions the uppercase _NAME pattern
        # missed. Routes as "brand" (uses raw_content + editorial allowlist).
        # Filtered by stopword set + _looks_like_known_brand (curated wins).
        for pat in _FASHION_FALLBACK_ENTITY_PATTERNS:
            m = pat.search(text)
            if m:
                entity = _clean_entity(m.group("e"))
                entity_lower = entity.lower()
                if (
                    entity
                    and 2 <= len(entity) <= 40
                    # Was only on the trend branch; "what about there that's…" lands here too.
                    and not _is_fragment_entity(entity)
                    and entity_lower not in _NON_ENTITY_TOKENS
                    and not _looks_like_attribute_phrase(entity)
                    and not _looks_like_known_brand(entity)
                    and not _looks_like_common_fashion_word(entity)
                    and not _looks_like_common_english_phrase(entity)
                    and not _looks_like_generic_phrase(entity)
                ):
                    return ("brand", entity)

        # 7. Round 8 — lowercase definition/hearsay patterns. Mid-sentence
        # captures via \b anchor + boundary lookahead so STT-lowercased voice
        # input ("uh what is samuel zelig i heard...") extracts. Precision
        # leans entirely on the post-filter chain since capitalization no
        # longer discriminates proper nouns from generic words.
        for pat in _LC_DEFINITION_PATTERNS:
            m = pat.search(text)
            if m:
                entity = _clean_entity(m.group("e"))
                entity_lower = entity.lower()
                if (
                    entity
                    and 2 <= len(entity) <= 40
                    and entity_lower not in _NON_ENTITY_TOKENS
                    and not _looks_like_attribute_phrase(entity)
                    and not _looks_like_known_brand(entity)
                    and not _looks_like_common_fashion_word(entity)
                    and not _looks_like_common_english_phrase(entity)
                    and not _looks_like_generic_phrase(entity)
                ):
                    return ("brand", entity)
    except Exception:
        logger.warning("enrichment trigger detection failed", exc_info=True)
    return None


def _looks_like_known_brand(entity: str) -> bool:
    """True if the entity already resolves in brand_graph (curated → no search)."""
    try:
        from services.fashion.brand_graph import get_brand_graph

        return get_brand_graph().get_brand(entity) is not None
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Orchestration — fire (STEP 0) and await (in _build_coaching_context)
# ---------------------------------------------------------------------------

# Last-turn enrichment routing metrics, mirrored here for read-only diagnostics
# (the MCP harness reads this right after a turn). Written in-place on every exit
# path of fire_web_enrichment via the finally block. Single-turn/serial callers
# only; behavior-preserving (the live coaching path ignores this global).
LAST_ENRICHMENT_METRICS: dict = {}


async def fire_web_enrichment(transcript: str) -> SourcedContext | None:
    """Detect + run the search on a worker thread. Returns None when disabled,
    not triggered, or on any failure. Safe to fire unconditionally each turn —
    it self-gates and never raises.
    """
    # 2026-05-27 Round 7: pipeline observability. Single accumulator dict +
    # outer try/finally so every exit path (flag off, no trigger, Tavily empty,
    # Tavily exception, success) emits one stage=enrichment line. No behavior
    # change: each field is read-only on existing state, the helpers below
    # are pure functions, the finally block only logs.
    _m: dict = {
        "enabled": False,
        "trigger_matched": False,
        "candidates": [],
        "matched_entity": None,
        "drop_reason": None,
        "curated_covered": False,
        "tavily_called": False,
        "tavily_ms": 0,
        "result_chars": 0,
        "stored": False,
    }
    try:
        # Candidates are diagnostic-only; populate up front so even early-
        # return paths (flag off, no trigger) carry the field. detect_
        # enrichment_trigger remains the authority for what actually fires.
        if isinstance(transcript, str):
            _m["candidates"] = _collect_raw_candidates(transcript)

        _m["enabled"] = bool(TAVILY_API_KEY and EURA_WEB_ENRICHMENT_ENABLED)
        if not _m["enabled"]:
            _m["drop_reason"] = "flag_off"
            return None

        trig = detect_enrichment_trigger(transcript)
        _m["trigger_matched"] = trig is not None
        if trig is None:
            # Guard the preview: transcript may be None/non-str; this fn must never raise.
            preview = transcript[:120] if isinstance(transcript, str) else repr(transcript)
            logger.debug("enrichment skipped: no entity signal | transcript=%r", preview)
            # Distinguish "nothing extracted" from "extracted but all filtered".
            if _m["candidates"]:
                _m["drop_reason"] = _explain_drop(_m["candidates"][0])
                if _m["drop_reason"] == "curated_covered":
                    _m["curated_covered"] = True
            else:
                _m["drop_reason"] = "no_candidate"
            # Step 5 coverage-hedge (Option 1): no proper-noun entity resolved
            # enrichment (no_candidate), yet the user asked for SPECIFIC named
            # recommendations — the category-phrase case ("are japanese denim
            # brands worth it") that previously read as a benign no_candidate and
            # let the model free-generate brand names. Relabel to coverage_gap so
            # the signal is observable and distinct. We do NOT fetch (there's no
            # entity to fetch) — the standing GROUNDED-SPECIFICS prompt hedge keeps
            # the turn general. Only relabels the genuine no_candidate case, so
            # curated_covered / common-word drops are untouched.
            #
            # Brand exclusion: a brand_graph-curated brand named in the ask (e.g.
            # "is uniqlo worth it") is COVERED by the injected brand_graph block,
            # even though it deliberately resolves no Tavily entity here. Without
            # this guard the specifics-ask gate mislabeled those as coverage_gap.
            # Skips the relabel so they stay benign no_candidate. (A non-curated
            # brand the trigger missed — e.g. lowercase "jacquemus", absent from
            # the graph — is correctly left as coverage_gap.)
            if (
                _m["drop_reason"] == "no_candidate"
                and _looks_like_specifics_ask(transcript)
                and not _names_known_brand(transcript)
            ):
                _m["drop_reason"] = "coverage_gap"
            return None
        query_type, entity = trig
        _m["matched_entity"] = entity

        try:
            from services.fashion.tavily_search import TavilyFashionSearch

            search = TavilyFashionSearch(api_key=TAVILY_API_KEY)
            method = {
                "celebrity": search.search_celebrity_style,
                "brand": search.search_brand,
                "trend": search.search_trend,
            }[query_type]

            # Fetch exactly the MAX_ARTICLES we use (3), not Tavily's default 5. The latency test
            # (LATENCY_REDUCTION_TEST.md) showed max_results=3 trims cold latency — esp. the tail
            # (max 6.1s vs 11.7s, ≤4s on 11/12 vs 6/8) — with zero quality loss (top-3 unchanged).
            _m["tavily_called"] = True
            results = await asyncio.to_thread(method, entity, max_results=MAX_ARTICLES)

            # Content-field routing by query type (CONTENT_FORMAT_COMPARISON + content diagnostic):
            #   celebrity / trend → `content` (Tavily's cleaned summary; denser, less nav/boilerplate
            #       noise, and Flash surfaces named specifics from it).
            #   brand → `raw_content` (preserves construction/material detail — e.g. Auralee's "own
            #       yarns" / Japanese mills — that the summary flattens for niche brand assessments).
            use_content = query_type != "brand"
            block = search.get_article_content(results, max_articles=MAX_ARTICLES, use_content_field=use_content)
            latency = results.get("latency_seconds", 0.0)
            _m["tavily_ms"] = int((latency or 0.0) * 1000)
            urls = [r.get("url", "") for r in results.get("results", [])[:MAX_ARTICLES]]
            meta = {
                "query": results.get("query", ""),
                "query_type": query_type,
                "entity": entity,
                "latency_seconds": latency,
                "n_results": len(results.get("results", [])),
                "credits": ADVANCED_SEARCH_CREDITS,
                "cache_hit": isinstance(latency, (int, float)) and latency < 0.1,
                "success": bool(results.get("success")),
                "urls": urls,
            }

            if not results.get("success") or not block:
                # 2026-05-26: [PIPELINE] Stage 5 — condition-1 triggered but the search
                # produced nothing usable (no session/user in scope — fired via
                # create_task with only the transcript; correlate via the summary line).
                logger.info(
                    "[PIPELINE] stage=enrichment_fire | triggered=True | usable=False | "
                    "type=%s | entity=%r | latency_ms=%.0f | n_results=%d | cache_hit=%s | success=%s",
                    query_type,
                    entity,
                    (latency or 0.0) * 1000,
                    meta["n_results"],
                    meta["cache_hit"],
                    meta["success"],
                )
                _m["drop_reason"] = "tavily_empty"
                return None

            logger.info(
                "[PIPELINE] stage=enrichment_fire | triggered=True | usable=True | "
                "type=%s | entity=%r | latency_ms=%.0f | n_results=%d | cache_hit=%s | credits=%d",
                query_type,
                entity,
                (latency or 0.0) * 1000,
                meta["n_results"],
                meta["cache_hit"],
                ADVANCED_SEARCH_CREDITS,
            )
            _m["result_chars"] = len(block or "")
            _m["stored"] = True
            return SourcedContext(query_type=query_type, entity=entity, block=block, meta=meta)
        except Exception:
            logger.warning("enrichment search failed | type=%s entity=%r", query_type, entity, exc_info=True)
            _m["drop_reason"] = "tavily_exception"
            return None
    finally:
        # Round 7 instrumentation. Must never raise — wrap the emit in its own
        # try/except even though the format string is fixed; if the dict has
        # been corrupted somehow, the log is the wrong thing to crash on.
        try:
            logger.info(
                "[PIPELINE] stage=enrichment | enabled=%s | trigger_matched=%s | "
                "candidates=%r | matched_entity=%r | drop_reason=%s | "
                "curated_covered=%s | tavily_called=%s | tavily_ms=%d | "
                "result_chars=%d | stored=%s",
                _m["enabled"],
                _m["trigger_matched"],
                _m["candidates"],
                _m["matched_entity"],
                _m["drop_reason"],
                _m["curated_covered"],
                _m["tavily_called"],
                _m["tavily_ms"],
                _m["result_chars"],
                _m["stored"],
            )
        except Exception:
            pass
        # Mirror this turn's routing metrics for read-only diagnostics. In-place
        # update (no `global` needed); never raises into the coaching path.
        try:
            LAST_ENRICHMENT_METRICS.clear()
            LAST_ENRICHMENT_METRICS.update(_m)
        except Exception:
            pass


async def await_web_enrichment(
    task: asyncio.Task | None,
    fired_at: float,
    deadline: float = ENRICHMENT_DEADLINE_SEC,
) -> SourcedContext | None:
    """Await the enrichment task with the remaining budget. Returns None on
    timeout/error. Never raises.

    NOTE: task.cancel() stops the *await* but NOT the underlying work — the
    Tavily HTTP call runs via asyncio.to_thread and completes (and bills)
    regardless. The timeout is a voice-latency bound, not a cost bound.
    """
    if task is None:
        return None
    budget = max(0.0, deadline - (time.monotonic() - fired_at))
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=budget)
    except TimeoutError:
        logger.info("enrichment dropped: exceeded %.1fs budget", deadline)
        task.cancel()
        return None
    except Exception:
        logger.warning("enrichment await failed", exc_info=True)
        if not task.done():
            task.cancel()
        return None


# ---------------------------------------------------------------------------
# Condition 2 — injection gate (called at prompt-build time)
# ---------------------------------------------------------------------------

# Dropped from entity-name matching: too short or too common to identify a person.
_ENTITY_STOPWORDS = {"the", "and", "de", "la", "von", "van", "del", "of", "da", "di"}


def _entry_matches_entity(entry: dict[str, Any], entity: str) -> bool:
    """True if this entry is actually ABOUT the queried entity (not just any
    cultural_reference entry that bled in on a generic keyword like 'style').

    Matches a meaningful part of the entity name (len >= 3, not a stopword)
    against the entry's rule slug or surfaces_when phrases.
    """
    parts = [p for p in re.split(rf"[\s.&${_APOS}]+", entity.lower()) if len(p) >= 3 and p not in _ENTITY_STOPWORDS]
    if not parts:
        return False
    rule = str(entry.get("rule", "")).lower().replace("_", " ")
    surfaces = " ".join(str(s).lower() for s in (entry.get("surfaces_when") or []))
    haystack = f"{rule} {surfaces}"
    return any(p in haystack for p in parts)


# 2026-05-27 Round 9 — entity-specific phrase match for trend curated
# coverage. The full lowercase entity phrase must appear in at least one
# corpus entry's rule slug (underscores → spaces) or in any surfaces_when
# element (substring permitted so "old money" covers "old money aesthetic").
# Tighter than the celebrity loose-token check on purpose: looser semantics
# would re-break the unknown-brand path — "samuel" matching some surfaces_when
# token would mark samuel zelig curated_covered and stop Tavily.
def _trend_phrase_in_entry(entity_lower: str, entry: dict[str, Any]) -> bool:
    """Entity-specific corpus match. Two signals:

    1. Surfaces_when entry equals the entity EXACTLY. Bare substring AND
       leading-prefix matches are both REJECTED — "bode" must not match
       "bode footwear" because the entry's surfaces_when entry "bode
       footwear" is a curation for that specific topic, not bode-the-brand.
       Covered trends all have at least one standalone surfaces_when
       entry (verified across TREND_KEYWORDS in the Step 0 audit).
    2. Rule slug normalized to spaces CONTAINS the entity. Slugs are
       descriptive (`gorpcore_lifecycle_2022`), so substring inside the
       slug is an intentional topical claim — the slug author deliberately
       named the slug around this entity.
    """
    if not entity_lower:
        return False
    rule_norm = str(entry.get("rule", "")).lower().replace("_", " ")
    if entity_lower in rule_norm:
        return True
    for s in entry.get("surfaces_when") or []:
        if str(s).lower().strip() == entity_lower:
            return True
    return False


# 2026-05-27 Round 9 — pre-trigger curated-coverage check. Parallel to
# _looks_like_known_brand (brand_graph authority) but covers trends via the
# corpus. Called from detect_enrichment_trigger BEFORE the Tavily search
# fires, so trends with a founder POV in the corpus skip the expensive call
# entirely. Cached corpus access via knowledge_store; raises swallowed to
# safe-default False because the trigger must never crash on a curated
# lookup failure.
_CURATED_TREND_CACHE: dict[str, bool] = {}


def _is_curated_trend(entity: str) -> bool:
    if not entity or not isinstance(entity, str):
        return False
    e = entity.lower().strip()
    if not e:
        return False
    cached = _CURATED_TREND_CACHE.get(e)
    if cached is not None:
        return cached
    try:
        from services.fashion.knowledge_store import get_entries

        hit = any(_trend_phrase_in_entry(e, entry) for entry in get_entries())
    except Exception:
        hit = False
    _CURATED_TREND_CACHE[e] = hit
    return hit


# 2026-06 (A8) — pre-trigger curated-coverage check for CELEBRITIES, the missing
# third leg next to _looks_like_known_brand (brands) and _is_curated_trend
# (trends). Without it a covered person (e.g. Jacob Elordi, ASAP Rocky) fired a
# Tavily celebrity search that was then discarded at injection (~6-11s wasted).
# Mirrors the injection-time predicate EXACTLY — a cultural_reference entry whose
# rule/surfaces_when matches the entity via the same _entry_matches_entity that
# has_entity_specific_entry uses — so fire-time and injection-time never diverge.
# Cached; raises swallowed to safe-default False (the trigger must never crash).
_CURATED_CELEBRITY_CACHE: dict[str, bool] = {}


def _is_curated_celebrity(entity: str) -> bool:
    if not entity or not isinstance(entity, str):
        return False
    e = entity.lower().strip()
    if not e:
        return False
    cached = _CURATED_CELEBRITY_CACHE.get(e)
    if cached is not None:
        return cached
    try:
        from services.fashion.knowledge_store import get_entries

        hit = any(
            entry.get("domain") == "cultural_reference" and _entry_matches_entity(entry, entity)
            for entry in get_entries()
        )
    except Exception:
        hit = False
    _CURATED_CELEBRITY_CACHE[e] = hit
    return hit


def has_entity_specific_entry(
    sc: SourcedContext,
    selected: list[dict[str, Any]] | None,
    brand_records: list[dict[str, Any]] | None,
) -> bool:
    """True when the curated corpus already covers this entity (curated wins,
    discard the live result). Never raises.

      celebrity → a cultural_reference decode ABOUT this specific person surfaced
                  (entity name matches the entry's rule/surfaces_when — a generic
                  keyword bleed from another celebrity's decode does NOT count, nor
                  does the 'aesthetic_framework' floor entry).
      brand     → the QUERIED brand resolves in brand_graph (an incidental known brand
                  elsewhere in the transcript must not count).
      trend     → a selected entry's rule/surfaces_when keyword-overlaps the entity.
    """
    try:
        selected = selected or []
        brand_records = brand_records or []

        if sc.query_type == "celebrity":
            # Must be a cultural_reference entry ABOUT this person — not just any
            # person-decode that bled in on a generic keyword (the Jenna Ortega bug).
            return any(
                e.get("domain") == "cultural_reference" and _entry_matches_entity(e, sc.entity) for e in selected
            )

        if sc.query_type == "brand":
            # Curated only if the QUERIED brand itself is in the graph. An incidental
            # known brand elsewhere in the transcript (e.g. "is Jacquemus better than
            # Nike?") must NOT discard the uncovered queried brand — same entity-match
            # rule as the celebrity branch. (brand_records reflects the whole transcript.)
            return _looks_like_known_brand(sc.entity)

        if sc.query_type == "trend":
            # Round 9 — phrase match (not loose token OR) so "quiet luxury"
            # doesn't get marked curated just because some entry mentions
            # "luxury". Two scopes:
            #   (a) any selected entry for this turn (injection-time signal,
            #       e.g. the selector chose a quiet-luxury entry)
            #   (b) any corpus entry at all (pre-trigger / catch-all signal —
            #       entity is curated even when selector didn't pick it up)
            entity_lower = sc.entity.lower().strip()
            if not entity_lower:
                return False
            if any(_trend_phrase_in_entry(entity_lower, e) for e in selected):
                return True
            return _is_curated_trend(entity_lower)
    except Exception:
        logger.warning("has_entity_specific_entry check failed", exc_info=True)
    return False
