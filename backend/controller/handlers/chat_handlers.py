"""
Chat handler mixin — general chat, small talk, fashion questions, unclear, wardrobe analytics.
Covers general conversation, fashion Q&A, and wardrobe analytics.
"""

import asyncio
import hashlib
import logging
import random
import re

import time

from controller.coaching_keywords import ADJ_BUDGET_RE, ADJ_GENERAL_RE, ADJ_VIBE_RE
from controller.intent_classifier import _is_bare_confirm, classify_chat_type
from controller.response_formatter import (
    format_general_chat_response,
)
from methods.retrieval import get_closet_items
from services.mart.aesthetic_vocab import apply_aesthetic_vocab
from services.mart.garment_vocab import (
    COLOR_MODIFIERS,
    COLOR_WORDS,
    GARMENT_NOUNS,
    MATERIAL_MODIFIERS,
    OWNERSHIP_CUES,
    first_garment_noun,
    has_garment_noun,
    normalize_gender,
    reinject_modifiers,
    split_shop_requests,
)

logger = logging.getLogger(__name__)


# Lead-in verbs stripped so the SEARCH query is the garment phrase, not the whole
# utterance ("find me a navy field jacket under $300" -> "navy field jacket"). The
# engine gendered-prepends + query-shapes from here, so keep it to the item.
#
# Board id 5 P1: the polite prefix is REPEATABLE and the verb list carries the conversational
# forms. Three prod requests reached the handler and searched nothing because the phrasing was
# ordinary English rather than a command — "can you please find me a pair of slacks" kept its
# whole lead-in, and two more like it. The prefix was a single optional group, so the second
# courtesy word ("can you" + "please") survived and rode into the query.
# `let'?s`/`lets` and the softeners below are here because prod 2026-09-01 sent
# `merchant_trust query='lets look for more hoodies'` to SerpAPI verbatim — four junk words riding
# into retrieval — while the catalog retriever, deriving its own `need` from the garment noun,
# independently got `'hoodies'` right. Two extractions over one utterance, one of them carrying
# the filler. The pre-verb set had `just` and `please` but nothing for the most common way a
# person proposes a search out loud.
_SHOP_LEAD_INS = re.compile(
    r"^(?:(?:hey|so|ok|okay|just|please|maybe|alright|can you|could you|would you|will you"
    r"|let'?s|lets|how about|what about|i wanna|i want to|i'?d wanna)\s+)*"
    r"(?:show me options for|what do you have in|what have you got in|do you have any|got any|"
    r"help me find|hook me up with|where can i (?:get|buy|find)|point me to|"
    r"find|get|show|recommend|suggest|look for|look up|look at|pull up|search for|shop for|"
    r"buy|purchase|cop|pick up|i need|i want|i'?d like|i'?m after|i'?m looking for)"
    # The determiner must be a WHOLE WORD. Without the trailing \b, "find me arket trousers"
    # matched " a" off the brand and searched "rket trousers"; and with `a` tried before `an`,
    # "find me an h&m shirt" left "n h&m shirt". Commerce probe 2026-09-15: Arket, Aritzia, H&M
    # and Hermès all reached SerpAPI with their first letter missing.
    r"\b(?:\s+me)?(?:\s+(?:an|a|some|the)\b)?\s*",
    re.IGNORECASE,
)
# Quantifier head left behind once the lead-in's determiner is consumed: "…find me a PAIR OF
# slacks" strips to "pair of slacks". Anchored so it only ever eats the head of the query — a
# mid-sentence "for a pair of events" is none of its business.
_SHOP_QUANTIFIER_HEAD = re.compile(r"^(?:pair of|couple of|couple|few)\s+", re.IGNORECASE)
# Bare conversational openers, stripped WITHOUT requiring a verb behind them. `_SHOP_LEAD_INS`
# only eats these as a prefix to a verb, so "just find me some slacks" cleaned to "slacks" while
# "Just tops" cleaned to "just tops" and searched for the adverb. A one-word answer to "what are
# you hunting for?" is the most natural thing a user says, and it must not arrive at the engine
# wearing the word that introduced it. Repeatable: "ok so yeah, tops".
# "how about"/"what about" and a bare "more" join the list for the same reason: they introduce a
# query without a verb behind them, so `_SHOP_LEAD_INS` (which requires one) leaves them on. Prod
# shipped "more hoodies" to the shelf, where "more" is a word the engine has to ignore rather than
# a modifier it can use.
_SHOP_FILLER_HEAD = re.compile(
    r"^(?:(?:just|so|ok|okay|well|actually|maybe|yeah|yea|yep|hey|please|um+|uh+|erm"
    r"|how about|what about|more)\b[\s,]*)+",
    re.IGNORECASE,
)
# "show me what Sporty and Rich has" / "what's Skims got" — browse phrasing, where the brand IS
# the query. Unwrapped here so the engine gets the name and not the sentence around it.
_SHOP_BROWSE_WRAPPER = re.compile(
    # The auxiliary is its own optional group: "what DOES carhartt wip have" left "does carhartt
    # wip" as the query when the wrapper only knew the "what X has" shape (found by running the
    # scenario matrix — the search still worked, it just carried a verb into the query).
    r"^what(?:'?s|'?ve)?\s+(?:does|do|did|is|are|has|have)?\s*"
    r"(.+?)\s+(?:has|have|got|carries|sells|stocks|is\s+doing|dropped)\b\s*$",
    re.IGNORECASE,
)
# Words that carry no search signal on their own. A query made of NOTHING but these is the real
# deflect case — see `_is_searchable`. Three classes, and the last two matter as much as the first:
#   * filler and vague asks — "some stuff", "something nice"
#   * DANGLING ASK VERBS — what a VAD-truncated sentence leaves behind ("...can you find me").
#     This is the case board R4 P1 built the original guard for, and it is the one thing the old
#     garment-noun test caught that a bare emptiness test would not.
#   * WHOLE-OUTFIT words — she coaches pieces, she does not assemble outfits (Phase 0), so "a
#     whole outfit" is a request to redirect, never a query to run.
_EMPTY_QUERY_TOKENS = frozenset(
    {
        # filler / vague
        "a",
        "an",
        "the",
        "some",
        "any",
        "more",
        "me",
        "my",
        "mine",
        "you",
        "your",
        "for",
        "of",
        "and",
        "or",
        "to",
        "with",
        "in",
        "on",
        "it",
        "that",
        "this",
        "them",
        "please",
        "thanks",
        "something",
        "anything",
        "everything",
        "stuff",
        "thing",
        "things",
        "item",
        "items",
        "piece",
        "pieces",
        "nice",
        "good",
        "cool",
        "great",
        "new",
        "whatever",
        "idk",
        "dunno",
        "else",
        "other",
        "another",
        "one",
        "ones",
        "kind",
        "sort",
        "type",
        "like",
        "really",
        # dangling ask (truncation)
        "can",
        "could",
        "would",
        "will",
        "i",
        "we",
        "find",
        "get",
        "got",
        "show",
        "want",
        "need",
        "looking",
        "buy",
        "shop",
        "search",
        "pull",
        "recommend",
        "suggest",
        "help",
        # whole-outfit, not a piece
        "whole",
        "outfit",
        "outfits",
        "look",
        "looks",
        "wardrobe",
        "closet",
    }
)
# Emphasis the user leans on when they're tired of asking ("just find me the damn bag"). Carries
# no search signal and reads as a product word to the engine.
_SHOP_INTENSIFIERS = re.compile(r"\b(?:damn|goddamn|freaking|frickin'?|bloody)\b", re.IGNORECASE)
# Budget clause: cue word BEFORE the number — "under $300", "below 300", "max 250",
# "around $200", "for under 300", plus natural voice phrasings "I can do 200" / "I'd
# spend 200" / "spend up to 200" (board #4 Q1).
_SHOP_BUDGET = re.compile(
    r"\b(?:under|below|less than|max(?:imum)?|up to|around|about|for under|no more than|cheaper than"
    r"|can do|could do|spend(?:\s+up\s+to)?"
    # A VOICE PRODUCT CANNOT REQUIRE A DOLLAR SIGN (2026-08-26, board Goal 5). Measured before
    # the fix: "nothing over $200" parsed to 200 and "nothing over 200" parsed to NOTHING,
    # because the bare-price fallback needs the sign and no cue covered the phrase. That single
    # gap is the root cause of P1-9 AND of the `in_budget None` confusion in the batch — no
    # ceiling ever reached the search, so nothing filtered the $532 Stone Island, and the report
    # then said the budget was unset rather than that the parse had failed.
    r"|nothing (?:over|above|past|more than)|no(?:t)? (?:over|above|past)"
    r"|keep it (?:under|below|to)|stay (?:under|below)|cap it at|top(?:ping)? out at"
    # "Budget's 300" / "my budget's 300" / "budget is around 300" (commerce probe 2026-09-15: the
    # Aspen ski ask parsed no ceiling and shipped a $348 jacket).
    # A bare "budget 3 pack" is an adjective, so without "my" the verb/possessive is required.
    r"|my\s+budget(?:'s|\s+is|\s+of|:)?(?:\s+(?:around|about|like))?"
    r"|budget(?:'s|\s+is|\s+of|:)(?:\s+(?:around|about|like))?)\s*"
    r"\$?\s*(\d[\d,]*)\b",
    re.IGNORECASE,
)
# "100 total" / "150 all in" — a basket ceiling said after the number. Separate from the post-cue
# below because "total" is ordinary English ("I'm 30 total"): it only counts when the amount is a
# plausible budget AND the utterance is about clothes or money (see `_parse_shop_budget`).
_SHOP_BUDGET_TOTAL_CUE = re.compile(r"\b(\d[\d,]*)\s*(?:total|all[\s-]in)\b", re.IGNORECASE)
# NOT A BUDGET, WHATEVER THE CUE SAYS. `_parse_shop_budget` runs on EVERY turn
# (mira_controller.py:1009), and `under`/`max`/`about` are ordinary English before ordinary
# nouns. Two false positives were live before this round and are fixed by it rather than by the
# new cues: "keep it under 30 minutes" parsed to 30.0 and "about 40 people" parsed to 40.0.
#
# The money-signal guard cannot catch either, and that is worth stating because it looks like it
# should: `_MONEY_SIGNAL` itself contains "under" and "max", so an utterance with one of these
# cues satisfies it by construction. The UNIT is the only thing that separates them.
#
# "pounds" is deliberately absent — it is a currency as often as a weight, and reading GBP as a
# unit would silently drop a real ceiling. "lbs" is unambiguous and is here.
_NON_MONEY_UNIT = re.compile(
    r"^\s*(?:degrees?|°|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?"
    r"|people|guests|folks|persons?|inches|inch|in\b|cm|feet|foot|ft|lbs|kg"
    r"|percent|%|times|miles|km|steps|calories)\b",
    re.IGNORECASE,
)
# Range — "100 to 150", "between 100 and 150", "$100-150", "100 to 200 dollars". Takes the
# upper bound. (board #4 Fix A)
_SHOP_BUDGET_RANGE = re.compile(r"\b(\d[\d,]*)\s*(?:to|and|through|-)\s*\$?\s*(\d[\d,]*)\b", re.IGNORECASE)
# Post-positioned cue — number BEFORE the cue: "150 max", "150 tops", "150 ceiling". (board #4 Fix A)
_SHOP_BUDGET_POST_CUE = re.compile(
    r"\b(\d[\d,]*)\s*(?:max|maximum|tops|ceiling|or less|or under|or below)\b", re.IGNORECASE
)
# Bare price ("$200", "200 dollars") — fallback when there's no cue.
_SHOP_PRICE_PLAIN = re.compile(r"\$\s*(\d[\d,]*)|\b(\d[\d,]*)\s*(?:dollars?|bucks?|usd)\b", re.IGNORECASE)
# No clothing budget is realistically under ~$25, so a low "X to Y" range is far more likely
# sizing ("I'm a 10 to 12") than a budget — the range parse ignores it below this. (board #4)
_MIN_PLAUSIBLE_BUDGET = 25.0
# Money signal (board #12) — a BARE numeric range only counts as a budget when the utterance
# also carries one of these, so non-money ranges ("90 to 100 degrees", "100 to 150 people")
# parsed on every turn don't become a budget. Includes the board #4 "can do"/"could do" cue
# family so "I can do 100 to 150" still resolves to the range's upper bound (150), not the
# pre-cue's lower bound (100). Inflections "spent"/"paid"/singular "dollar" included.
_MONEY_SIGNAL = re.compile(
    r"\$|\b(?:dollars?|spend|spent|budget|under|max(?:imum)?|afford\w*|price[sd]?|cost[s]?"
    r"|pay|paid|can do|could do)\b",
    re.IGNORECASE,
)
# Garment-phrase word cap. _gender_query prepends "mens"/"womens" downstream, so the
# effective user-word budget is this minus one. Tunable — raise if real queries clip
# legit stacked modifiers ("dark olive heavyweight cotton twill chore jacket").
_SHOP_QUERY_MAX_WORDS = 8

# Canned bridge lines for the async shop path (board #20). A deterministic string, NOT
# an LLM call: keeps Phase 1 at zero hot-path latency and side-steps the (FSM-gated) A6
# commerce ban entirely. Rotated by conversation length so repeats don't sound robotic.
_SHOP_BRIDGE_LINES = (
    "Let me pull a few options — one sec.",
    "On it — give me a moment to look.",
    "Hunting a couple down now, hang tight.",
)


def _to_float(raw: str | None) -> float | None:
    """Parse a digit string (commas allowed) to a float, or None."""
    try:
        return float(str(raw).replace(",", ""))
    except (TypeError, ValueError):
        return None


# --- Spoken-number normalization (board #12 Problem 2) ---------------------------
# Voice transcripts render numbers as WORDS ("a hundred bucks"), but every budget
# regex below requires a digit group, so a spoken budget silently parses to None and
# no cap is applied. We normalize spoken numerals to digits FIRST, then run the
# existing four regexes unchanged. The normalizer only rewrites numbers; it never
# decides what is a budget — the regexes + _MONEY_SIGNAL + _MIN_PLAUSIBLE_BUDGET do
# (so "size ten" -> "size 10" still fails the gate and yields None).
_NUM_UNITS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_NUM_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
# "couple" is a deterministic quantifier = 2 ("a couple hundred" -> 200). "few" is
# deliberately absent: "a few hundred" is too vague for a hard cap, so it stays
# unmapped and falls through to None (board #12 review #1/#4).
_NUM_QUANT = {"couple": 2}
_NUM_SCALES = {"hundred": 100, "thousand": 1000, "grand": 1000}
# All tokens that can appear inside a spoken-number run (incl. the article "a"/"an",
# which only carries a value of 1 in front of a scale, and the connector "and").
_NUM_TOKENS = set(_NUM_UNITS) | set(_NUM_TENS) | set(_NUM_QUANT) | set(_NUM_SCALES) | {"a", "an", "and"}
_NUM_RUN = re.compile(
    r"\b(?:"
    + "|".join(sorted(_NUM_TOKENS, key=len, reverse=True))
    + r")(?:[\s-]+(?:"
    + "|".join(sorted(_NUM_TOKENS, key=len, reverse=True))
    + r"))*\b",
    re.IGNORECASE,
)


def _words_to_number(tokens: list[str]) -> int | None:
    """Convert a run of spoken-number tokens to an int, or None if the run carries
    no concrete numeric value (a bare article "a", or a bare scale "hundred" with no
    multiplier — the latter guards "a few hundred" from becoming 100)."""
    pending_a = False  # "a"/"an" grants a multiplier of 1, but ONLY before a scale
    and_seen = False  # an "and" since the last scale — flags a spoken RANGE, not a number
    current = 0
    total = 0
    saw_number = False

    def _add(value: int) -> None:
        # Colloquial price shorthand: a lone single digit (1-9) followed by a sub-100
        # word means digit*100 + word ("two fifty" -> 250, "one twenty" -> 120,
        # "three ninety" -> 390). Standard forms are unaffected because they lead with
        # the tens word ("seventy five": current=70, not <10, so -> 75).
        nonlocal current
        if 0 < current < 10 and value < 100:
            current = current * 100 + value
        else:
            current += value

    for w in tokens:
        if w in ("a", "an"):
            pending_a = True
            continue
        if w == "and":
            and_seen = True
            continue
        if w in _NUM_UNITS:
            _add(_NUM_UNITS[w])
        elif w in _NUM_TENS:
            _add(_NUM_TENS[w])
        elif w in _NUM_QUANT:
            _add(_NUM_QUANT[w])
        elif w in _NUM_SCALES:
            # A scale after an "and" that would multiply a running value is never valid
            # number-speak ("hundred and fifty" puts the scale BEFORE the "and"); it's a
            # spoken range like "fifty and a hundred". Bail so the run stays as words and
            # 50*100=5000 never happens — the RANGE/plain regexes handle it downstream.
            if and_seen and current > 0:
                return None
            mult = current if current > 0 else (1 if pending_a else 0)
            if mult == 0:
                return None  # bare scale, no multiplier -> not a spoken number
            scale = _NUM_SCALES[w]
            if scale >= 1000:
                total += mult * scale
                current = 0
            else:
                current = mult * scale
            and_seen = False
        else:
            continue
        saw_number = True
        pending_a = False
    result = total + current
    return result if saw_number and result > 0 else None


def _normalize_spoken_numbers(text: str) -> str:
    """Rewrite spoken-number runs ("a hundred", "seventy five", "a couple hundred")
    to their digit form so the budget regexes can match. Runs that carry no numeric
    value are left untouched."""

    def _repl(m: re.Match) -> str:
        tokens = re.split(r"[\s-]+", m.group(0).lower())
        val = _words_to_number(tokens)
        return str(val) if val is not None else m.group(0)

    return _NUM_RUN.sub(_repl, text)


def _parse_shop_budget(text: str) -> float | None:
    """Pull a budget ceiling from the utterance. None when no price is stated.

    Tries, in order, first match wins (board #4 Fix A): a numeric range (upper
    bound), a post-positioned cue ("150 max"), a pre-positioned cue ("under 150"),
    then a bare price ("$200" / "200 dollars").
    """
    # Normalize spoken numbers to digits first (board #12 Problem 2) so voice
    # transcripts like "under a hundred bucks" reach the digit-based regexes below.
    text = _normalize_spoken_numbers(text)

    def _amount(m: "re.Match", group: int = 1) -> float | None:
        """The number a match found, or None when the thing after it is not money.

        See `_NON_MONEY_UNIT`. Applied to every branch rather than only to the new cues,
        because the two live false positives predate them."""
        if _NON_MONEY_UNIT.match(text[m.end(group) :]):
            return None
        return _to_float(m.group(group))

    # Range — take the upper bound, but ONLY when the utterance carries a money signal
    # (board #12): a bare range like "90 to 100 degrees" / "100 to 150 people" must not be
    # read as a budget now that this runs on every turn. Also ignore implausibly-low ranges
    # (sizing, not budget).
    mr = _SHOP_BUDGET_RANGE.search(text)
    if mr and _MONEY_SIGNAL.search(text):
        a, b = _to_float(mr.group(1)), _amount(mr, 2)
        if a is not None and b is not None and max(a, b) >= _MIN_PLAUSIBLE_BUDGET:
            return max(a, b)
    # Post-positioned cue — "150 max". The unit can't follow the number here (the cue does),
    # so this branch needs no unit guard.
    mp = _SHOP_BUDGET_POST_CUE.search(text)
    if mp:
        # Floored like the range branch: "2 tops" is a count of garments ("find me two tops"), not a
        # $2 ceiling. No clothing budget is realistically under ~$25.
        amt = _to_float(mp.group(1))
        if amt is not None and amt >= _MIN_PLAUSIBLE_BUDGET:
            return amt
    # Pre-positioned cue — "under 150", "nothing over 200".
    m = _SHOP_BUDGET.search(text)
    if m:
        amt = _amount(m)
        if amt is not None:
            return amt
    # Basket ceiling — "a shirt and shorts for Cancun, 100 total". Gated twice because "total" is
    # ordinary English: a plausible amount, and an utterance about clothes or money.
    mt = _SHOP_BUDGET_TOTAL_CUE.search(text)
    if mt:
        amt = _to_float(mt.group(1))
        if amt is not None and amt >= _MIN_PLAUSIBLE_BUDGET and (_MONEY_SIGNAL.search(text) or has_garment_noun(text)):
            return amt
    # Bare price — "$200" / "200 dollars".
    m2 = _SHOP_PRICE_PLAIN.search(text)
    if m2:
        return _to_float(m2.group(1) or m2.group(2))
    return None


def _shop_result_signature(products: list[dict] | None) -> str:
    """Stable identity for a set of narrated picks. "" when there is nothing to identify.

    Keyed on product_url where a row has one and on brand+title otherwise, sorted so the same
    five products in a different rank order still compare equal — a re-rank is not new
    information to a user who has already seen all five.
    """
    keys = []
    for p in products or []:
        if not isinstance(p, dict):
            continue
        key = str(p.get("product_url") or "").strip() or (
            f"{str(p.get('brand') or '').strip()}|{str(p.get('title') or '').strip()}"
        )
        if key.strip("|"):
            keys.append(key)
    if not keys:
        return ""
    return hashlib.sha256("\n".join(sorted(keys)).encode("utf-8")).hexdigest()[:16]


def _coerce_budget(val: object) -> float | None:
    """Coerce a profile budget value to a positive float ceiling, or None.

    Accepts a number (150) or a string ("$150" / "150"). A non-positive or
    unparseable value (incl. a range like "$50-150") yields None — only a clean
    single ceiling drives the hard cap; anything else leaves the budget open.
    """
    if isinstance(val, bool):  # bool is an int subclass — never a budget
        return None
    if isinstance(val, (int, float)):
        return float(val) if val > 0 else None
    try:
        amt = float(str(val).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return amt if amt > 0 else None


#: W7 — discourse markers that lead a follow-up query. "now the boots", "ok so the jacket".
#: CLOSED LIST, HEAD ONLY: a brand can legitimately lead a query ("skims tops"), so this must
#: never become a general stopword pass.
_SHOP_LEADING_SCAFFOLD = re.compile(
    r"^(?:(?:and|also|then|now|next|ok|okay|so|actually|right|well|plus)\b[\s,]*)+"
    # The determiner goes only AFTER a marker. A bare "the" can open a BRAND ("the north face
    # jacket"), so stripping it unconditionally would search for a different product.
    r"(?:(?:the|a|an)\b\s*)?",
    re.IGNORECASE,
)


def _build_query_from_state(utterance: str) -> str:
    """W7 — a product query assembled from what resolved, not scraped off the tail.

    THREE SOURCES, IN PRIORITY ORDER, and the order is the argument:
      1. an extracted garment phrase (head noun + its modifier run)
      2. a brand token the utterance named
      3. nothing -- return "" and let the caller keep its existing behaviour

    Returns "" rather than guessing. The caller falls back to the old string on empty, so this is
    strictly additive: a query it cannot improve is a query it does not touch.

    WHY NOT JUST TAKE THE FIRST GARMENT NOUN. "dark knit sweater" and "sweater" are different
    searches, and the modifier run is where the taste lives. `extract_item_phrases` keeps it;
    `first_garment_noun` does not.
    """
    try:
        from controller.item_state import extract_item_phrases

        phrases = [p for p, _pos in extract_item_phrases(utterance or "") if p and p.strip()]
        if phrases:
            # Cap at two. A search query is not an outfit, and the second garment is usually
            # context rather than the subject -- the same reasoning and the same cap as
            # `_query_from_held_read`.
            return " ".join(phrases[:2]).strip()
    except Exception:  # noqa: BLE001 — query construction must never cost the turn
        logger.debug("shop_for_item: state-built query unavailable", exc_info=True)
    try:
        brand = _detect_shop_brand(utterance or "")
        if brand:
            return brand
    except Exception:  # noqa: BLE001
        pass
    return ""


#: Words that name no garment and no brand: a request made only of these has nothing to search.
_GENERIC_SHOP_WORDS = frozenset(
    "a an the some any me my for to of in on at with and or wear wearing "
    "clothing clothes clothe stuff things thing items item piece pieces outfit outfits look looks "
    "fit fits gear apparel attire options option something anything everything "
    "nice good cool new great cute stylish fashionable trendy decent proper "
    "men mens men's women womens women's guy guys "
    "client lunch dinner work office date day night event party occasion wedding weekend".split()
)


def _only_generic_shop_words(text: str) -> bool:
    """True when every word is generic — "clothing for client lunch", "something nice"."""
    words = re.findall(r"[a-z0-9'&]+", (text or "").lower())
    return bool(words) and all(w in _GENERIC_SHOP_WORDS for w in words)


_MONEY_UNIT = r"(?:\s*(?:dollars?|bucks?|usd))?"
# The whole budget clause as it sits in a QUERY, unit and leading "for" included. `_SHOP_BUDGET`
# stops at the number (the parser needs nothing more), so stripping with it alone left the unit
# behind: "linen shirt under 60 dollars" searched `linen shirt dollars`, and "zara pants for less
# than 100 dollars" searched `zara pants for dollars` (commerce probe 2026-09-15).
_SHOP_BUDGET_CLAUSE = re.compile(r"(?:\bfor\s+)?(?:" + _SHOP_BUDGET.pattern + r")" + _MONEY_UNIT, re.IGNORECASE)
# A money range as it sits in a query. Stripped only when it is visibly money — "between",
# a "$", or a unit — so a size range ("10 to 11") stays in the search.
_SHOP_RANGE_CLAUSE = re.compile(
    r"(?:\bfor\s+)?(?:\bbetween\s+\$?\s*\d[\d,]*\s*(?:and|to|-)\s*\$?\s*\d[\d,]*"
    + _MONEY_UNIT
    + r"|\$\s*\d[\d,]*\s*(?:to|-)\s*\$?\s*\d[\d,]*"
    + _MONEY_UNIT
    + r"|\b\d[\d,]*\s*(?:to|-)\s*\d[\d,]*\s*(?:dollars?|bucks?|usd)\b)",
    re.IGNORECASE,
)
_SHOP_POST_CUE_CLAUSE = re.compile(
    r"\b\d[\d,]*\s*(?:max|maximum|tops|ceiling|or less|or under|or below|total|all[\s-]in)\b", re.IGNORECASE
)
# Spoken numbers are rewritten to digits ONLY where a budget cue or a money unit touches them.
# Normalizing the whole utterance would turn "one piece swimsuit" into "1 piece swimsuit" and
# "five pocket jeans" into "5 pocket jeans" — the search would carry the damage.
_BUDGET_CUE_WORDS = (
    r"under|below|less than|max(?:imum)?|up to|around|about|no more than|cheaper than|can do|could do"
    r"|spend(?:\s+up\s+to)?|over|above|past|cap it at|out at|budget(?:'s|\s+is|\s+of)?"
)
_SPOKEN_BUDGET_SPAN = re.compile(
    r"(\b(?:" + _BUDGET_CUE_WORDS + r")\s+)(" + _NUM_RUN.pattern + r")"
    r"|(" + _NUM_RUN.pattern + r")(?=\s*(?:dollars?|bucks?|usd|max|tops|total)\b)",
    re.IGNORECASE,
)


def _normalize_budget_spans(text: str) -> str:
    """Digits for spoken numbers that sit in a budget clause; every other word untouched."""

    def _num(run: str) -> str:
        # Only a plausible AMOUNT becomes digits — "two tops" is two garments, and rewriting it to
        # "2 tops" would hand the post-cue strip a garment word to delete.
        val = _words_to_number(re.split(r"[\s-]+", run.lower()))
        return str(val) if val is not None and val >= _MIN_PLAUSIBLE_BUDGET else run

    def _repl(m: re.Match) -> str:
        if m.group(2) is not None:
            return m.group(1) + _num(m.group(2))
        return _num(m.group(3))

    return _SPOKEN_BUDGET_SPAN.sub(_repl, text)


def _strip_budget_clauses(text: str) -> str:
    """Remove every budget clause from a query, logging a range the parser declined to keep."""
    had_range = bool(_SHOP_RANGE_CLAUSE.search(text))
    stripped = _SHOP_RANGE_CLAUSE.sub("", text)
    stripped = _SHOP_BUDGET_CLAUSE.sub("", stripped)
    stripped = _SHOP_POST_CUE_CLAUSE.sub(
        lambda m: (
            "" if (_to_float(re.match(r"\d[\d,]*", m.group(0)).group(0)) or 0) >= _MIN_PLAUSIBLE_BUDGET else m.group(0)
        ),
        stripped,
    )
    stripped = _SHOP_PRICE_PLAIN.sub("", stripped)
    if had_range and _parse_shop_budget(text) is None:
        # The range left the query and no ceiling reached the filter. Defensible (a bare range is
        # too often a size), but it has to be countable.
        logger.info(f"[SHOP] budget_dropped=range query={text[:80]!r}")
    return stripped


def _clean_shop_query(text: str) -> str:
    """Reduce the utterance to the garment phrase: strip budget/lead-in/filler, clip
    the trailing conversational elaboration, and cap the length.

    "find me a heavyweight overshirt, something I can wear as a light layer over a tee"
    -> "heavyweight overshirt". Modifiers (color/material/weight) precede the noun, so
    the clipped head keeps them.

    Fallback ladder — never return empty or noun-less garbage (which would become a
    bare "mens" query downstream): clip only when a garment noun survives in the head;
    otherwise keep the stripped-but-unclipped text; if even that is empty, return the
    original utterance. The handler's empty-query deflect is the final backstop.
    """
    # Lowercase first so lead-in stripping is consistent and the SerpAPI query is clean
    # ("Shop for a Heavyweight Overshirt" -> "heavyweight overshirt"); Google Shopping is
    # case-insensitive, and brand detection runs on result titles, not on the query.
    stripped = _strip_budget_clauses(_normalize_budget_spans(text.lower()))
    stripped = _SHOP_LEAD_INS.sub("", stripped.strip())
    # Board id 8 P5 — bare openers, stripped whether or not a verb followed them. Run AFTER the
    # lead-in pass so "just find me some tops" and "just tops" converge on the same query.
    stripped = _SHOP_FILLER_HEAD.sub("", stripped)
    # "what aimé léon dore has" -> "aimé léon dore". Runs after the lead-in pass, which is what
    # exposes the wrapper ("show me what X has" loses its "show me" first).
    _browse = _SHOP_BROWSE_WRAPPER.match(stripped)
    if _browse:
        stripped = _browse.group(1).strip()
    # Board id 5 P1 — run AFTER the lead-in strip: the quantifier is only exposed once the
    # determiner in front of it ("a pair of") has been eaten.
    stripped = _SHOP_QUANTIFIER_HEAD.sub("", stripped)
    stripped = _SHOP_INTENSIFIERS.sub("", stripped)
    stripped = re.sub(r"\b(for me|for myself|please|thanks|thank you)\b", "", stripped, flags=re.IGNORECASE)
    stripped = re.sub(r"\s+", " ", stripped).strip(" .,!?")

    # Clip to the first clause IFF a garment noun survives there (drops "..., something
    # I can wear over a tee"). No noun in the head -> keep the full stripped string.
    head = re.split(r"[,;.!?]", stripped, maxsplit=1)[0].strip()
    candidate = head if (head and has_garment_noun(head)) else stripped

    # W7 (2026-09-05) — WHEN THE HEAD HAS NO GARMENT NOUN, BUILD THE QUERY; DO NOT KEEP THE TAIL.
    #
    # The `else stripped` above is the defect. It fires exactly when the clause-clip could not
    # find a garment, and its fallback is to keep the WHOLE utterance minus lead-ins, capped at
    # eight words. That is how a PE associate asking about a client lunch got a chef's jacket, a
    # Coolchecker chef shirt and black sesame overalls: the query was literally
    # "clothing for client lunch", and "clothing" plus an occupation-shaped noun is a workwear
    # search. "clothing" alone returned an Affliction mystery bag.
    #
    # NOT A GARMENT-NOUN GATE, and this is the distinction the round has to keep. `has_garment_noun`
    # WAS the floor and was deliberately removed (board id 8 P5) after deflecting four real prod
    # requests -- "some Sporty and Rich items", "skims tops", "just tops". Re-imposing it ships a
    # regression the team already paid for. So this does not REFUSE a noun-less query; it tries to
    # CONSTRUCT one from resolved state, and only falls back to the old behaviour if it cannot.
    #
    # `extract_item_phrases` is the right primitive and already exists: it returns the garment head
    # noun PLUS its preceding modifier run, refuses to walk across punctuation, and blanks idiom
    # spans. Same function `_outfit_key` and the below-floor detector already use, so the query and
    # the gates agree about what a garment phrase is.
    # W7 — STRIP A LEADING CONVERSATIONAL RUN. "now the boots" is a real query the report caught,
    # and it survives the clause-clip because it DOES contain a garment noun, so the builder below
    # never sees it. "now the" is turn-taking, not a search term.
    #
    # Scaffolding only, and only at the head. A brand can lead a query ("skims tops") and must not
    # be eaten, which is why this is a closed list of discourse markers rather than a
    # stopword pass.
    candidate = _SHOP_LEADING_SCAFFOLD.sub("", candidate).strip() or candidate

    if not has_garment_noun(candidate):
        built = _build_query_from_state(stripped)
        if built and has_garment_noun(built):
            return built
        # EMPTY MEANS UNSEARCHABLE, AND EMPTY IS ALREADY SAFE. `_clean_shop_query` returning ""
        # makes the handler's empty-query deflect fire BEFORE any search -- the contract the
        # comment at the bottom of this function already relies on for a bare lead-in. So a
        # request that resolves to no garment and names nothing ("clothing for client lunch")
        # asks him what he is after instead of spending a search on the word "clothing".
        #
        # BUT A NAME IS SEARCHABLE (Round 2). The Round 1 version deflected everything the brand
        # graph did not know, and SKIMS is not in the graph — "what's skims got" went from a good
        # search to a question. Board id 8 P5 already paid for that regression once. So only a
        # request made ENTIRELY of generic words deflects; anything else keeps the old string,
        # which is how "sporty and rich items" and "skims" already search well.
        if _only_generic_shop_words(stripped):
            return ""

    words = candidate.split()
    if len(words) > _SHOP_QUERY_MAX_WORDS:
        candidate = " ".join(words[:_SHOP_QUERY_MAX_WORDS])

    # Fallback: a noun-less but contentful utterance ("something nice") still searches;
    # a pure lead-in ("find me") strips to "" and the handler's empty-query deflect
    # fires BEFORE any search — so empty is safe and never becomes a bare "mens" query.
    return candidate or stripped


#: Tokens that carry no target: purchase questions, determiners, pronouns and generic quantity
#: words -- everything a request can be made of WITHOUT naming what it is for.
#:
#: THE CLOSED CLASS, NOT THE OPEN ONE. Asking "does this utterance name a target" means
#: enumerating every brand, fabric and occasion there is, which is the open set this codebase has
#: twice written and twice deleted. Asking "is it made only of these" is finite, and its failure
#: mode is the safe one: an unknown word reads as a target and the search proceeds.
_NAMES_NOTHING = {
    "what",
    "whats",
    "which",
    "who",
    "how",
    "why",
    "where",
    "when",
    "would",
    "will",
    "should",
    "could",
    "can",
    "do",
    "does",
    "did",
    "is",
    "are",
    "am",
    "was",
    "were",
    "be",
    "been",
    "i",
    "id",
    "im",
    "ive",
    "me",
    "my",
    "we",
    "us",
    "you",
    "your",
    "it",
    "its",
    "this",
    "that",
    "these",
    "those",
    "them",
    "they",
    "there",
    "here",
    "a",
    "an",
    "the",
    "to",
    "of",
    "for",
    "and",
    "or",
    "but",
    "so",
    "if",
    "then",
    "need",
    "needs",
    "want",
    "wants",
    "get",
    "getting",
    "buy",
    "buying",
    "purchase",
    "shop",
    "shopping",
    "look",
    "looking",
    "find",
    "show",
    "give",
    "pull",
    "some",
    "any",
    "more",
    "else",
    "next",
    "new",
    "one",
    "ones",
    "thing",
    "things",
    "stuff",
    "something",
    "anything",
    "everything",
    "please",
    "ok",
    "okay",
    "yeah",
    "yes",
    "no",
    "actually",
    "maybe",
    "just",
    "really",
    "much",
    "many",
    "at",
    "in",
    "on",
    "with",
    "about",
}

_NAMES_NOTHING_RE = re.compile(r"[a-z']+")


def _drop_wrong_category(products, query: str) -> list:
    """A7(ii) — the results must be the KIND of thing he asked for. Never raises.

    `shop_cam_cheaper`, one run apart on an identical photo and query: five Broncos hoodies in
    one run, and in the other *Same Gender Since Birth*, *340 Wife Lovers — 3 Pack*, *Revenge
    Tees*, HIKING SHOES and SLIDE SANDALS. Footwear returned for a hoodie query. The only reason
    that did not ship is that Eura noticed and said so.

    SAME PREDICATE AS THE CARD GATE. `category_matches` is A8's, and A8 and A7(ii) are one defect
    on two surfaces -- a card showing shoelaces for "white sneakers" and a product list showing
    sandals for a hoodie are both right-words-wrong-object. One rule so the card strip and the
    narration cannot disagree about what a hoodie is.

    Fails open per product: an unclassifiable title is kept, because suppressing what we cannot
    categorise shrinks the catalogue to the words in `garment_vocab`.
    """
    try:
        from services.mart.reference_card import category_matches

        kept, dropped = [], []
        for p in products or []:
            title = str((p or {}).get("title") or (p or {}).get("name") or "")
            if title and not category_matches(query, title):
                dropped.append(title[:60])
                continue
            kept.append(p)
        if dropped:
            logger.info("[A7] dropped %d off-category result(s) for %r: %s", len(dropped), query, dropped)
        return kept
    except Exception:  # noqa: BLE001 — a filter must never cost the search
        return list(products or [])


#: C1 — A LOOK REFERENCE THAT WAS NEVER RESOLVED.
#:
#: He points at a LOOK ("I want this look", "how do I dress like this") rather than naming a
#: garment. That is a referent the classifier cannot supply, because there is nothing in the
#: utterance to extract -- and the classifier supplies one anyway, from context, which is how
#: `recreate_the_look` shipped five knitwear products on the turn she said she did not know what
#: look they were dressing for. BOTH REPS. She explicitly defers the retrieval -- "before I pull
#: something" -- and the retrieval completes in the same turn.
#:
#: A DEICTIC WITH NO LOOK BEHIND IT. `this look`, `that look`, `like this`, `his fit` -- pointing
#: words whose target is an OUTFIT rather than a piece.
_LOOK_DEICTIC_RE = re.compile(
    r"\b(?:this|that|the)\s+(?:look|fit|outfit|style|vibe)\b"
    r"|\b(?:dress|look)\s+like\s+(?:this|that|him|her|them)\b"
    r"|\blike\s+(?:this|that)\s*$"
    r"|\brecreate\s+(?:this|that|the\s+look)\b",
    re.I,
)


def look_reference_is_unresolved(user_input: str, held_read: str = "") -> bool:
    """C1 — he is pointing at a LOOK and nothing has resolved which one. Never raises.

    THE VETO ALREADY EXISTED AND PASSED, and this is why. `_referent_is_resolved` returns True on
    ANY of four groundings, and two of them are effectively always on: the classifier's own
    `extracted_item` short-circuits BEFORE the utterance is ever inspected, and `prior_query` reads
    `last_shop_query`, which is deliberately never cleared fire-time -- SO ONCE ANY SEARCH SUCCEEDS
    IN A SESSION THE VETO IS DISARMED FOR THE REST OF IT.

    So this sits ABOVE the four rather than beside them: a look he has pointed at and never
    identified is unresolved no matter what noun the classifier inferred from context.

    A HELD READ RESOLVES IT, which is the whole negative side. `shop_cam_source_it` asks "where can
    I get this" over a photo she is looking at -- the look IS the frame, the referent is resolved,
    and it must still return five products.
    """
    if not user_input:
        return False
    try:
        if held_read and str(held_read).strip():
            return False  # she is looking at the look he means
        return bool(_LOOK_DEICTIC_RE.search(user_input))
    except Exception:  # noqa: BLE001 — a veto check must never cost the turn
        return False


def _referent_is_resolved(
    user_input: str,
    *,
    held_read: str = "",
    prior_query: str | None = None,
    extracted_item: str = "",
) -> bool:
    """Is there a real target for this search, or did the classifier guess one?

    Returns True on any of three groundings and False only when all three are absent. FAILS
    OPEN BY CONSTRUCTION: a search with a shaky referent is a worse product than a search with
    a good one, but a VETOED search the user actually wanted is worse than both, so every
    ambiguous case resolves to True and only the fully-ungrounded turn is stopped.

    `extract_item_phrases` is reused rather than a garment word list being written here -- the
    round's second constraint, and the reason `_is_searchable` stopped being one.
    """
    # C1 — ABOVE THE FOUR GROUNDINGS. An unresolved LOOK reference is not rescued by the
    # classifier inferring a garment from context; that inference is exactly what shipped five
    # sweaters under "I don't know what look we're actually dressing for".
    if look_reference_is_unresolved(user_input, held_read):
        return False
    if held_read:
        return True  # she is looking at it
    if prior_query and str(prior_query).strip():
        return True  # an adjustment of a search he already asked for
    # THE CLASSIFIER'S OWN EXTRACTION COUNTS, and leaving it out broke four tests immediately:
    # "find me some" with item="boots" is a VAD-truncated utterance whose referent the
    # classifier resolved correctly from context. Reading only the utterance calls that
    # ungrounded and deflects a request the engine answers well -- the same shape as the
    # garment-noun gate board id 8 P5 deleted, arrived at from a different direction.
    if extracted_item and str(extracted_item).strip():
        return True
    try:
        from controller.item_state import extract_item_phrases

        if extract_item_phrases(user_input or ""):
            return True  # he named a garment on this turn
    except Exception:  # noqa: BLE001 — a missing extractor must not veto a real search
        return True
    # A GARMENT NOUN IS NOT THE ONLY WAY TO NAME A TARGET, and the first version of this veto
    # forgot it and re-created a defect the board had already fixed: "find me some Sporty and
    # Rich items" carries no garment noun and is a perfectly clear request, and board id 8 P5
    # deleted a hand-maintained garment-noun gate for deflecting exactly that shape.
    #
    # `_is_searchable` is not the discriminator either -- it is a FILLER floor and passes "what
    # would i need to buy" as readily as the brand request, because both are fluent. So the test
    # is the CLOSED class rather than the open one, the same shape the A2 rule uses: a turn names
    # nothing when every token is a purchase question or a function word. A brand, a colour, a
    # material, an occasion or a garment all survive the strip and all resolve.
    residue = [w for w in _NAMES_NOTHING_RE.findall((user_input or "").lower()) if w not in _NAMES_NOTHING]
    return bool(residue)


#: A REACTION TO WHAT SHE SAID IS NOT A PRODUCT (board #157, wave run `correction_ownership`
#: warm-aeaf2ad8). The user said "ok that's useful" and the shop path searched the literal string
#: `that's useful`, returning five cards with buy links — Gramicci cargos, a BRUNT work pant, a
#: $225 field coat and a tank three-pack — every one with an image, every one renderable.
#:
#: HER OWN SPEECH CAUGHT IT ON THE SAME TURN: 'Wait — "that\'s useful" isn\'t a product. Did you
#: mean...'. So the judgment existed and ran AFTER the search. This puts it in front.
#:
#: A CLOSED CLASS, NOT A VOCABULARY, which is the distinction the function below is built on and
#: the reason `has_garment_noun` was deleted: a garment list can only reject language it has not
#: met yet. This rejects a small, enumerable set of things that are assessments OF HER — and it
#: fires only when the WHOLE utterance is one, so "that's useful, find me a field coat" still
#: searches.
_POLITENESS = r"(?:ok(?:ay)?|yeah|yep|cool|nice|great|thanks|thank\s+you|ah|oh|well|so|and|but)"
#: THE CORE IS OPTIONAL, so an utterance made ENTIRELY of politeness — "ok cool thanks" — is a
#: reaction too. `_EMPTY_QUERY_TOKENS` filters "thanks" alone and lets "ok cool thanks" through,
#: which is the same defect one word wider.
_REACTION_ONLY_RE = re.compile(
    rf"^(?:\W|{_POLITENESS}\b)*"
    r"(?:that(?:'s| is| was)?\s+(?:really\s+|super\s+|very\s+)?(?:useful|helpful|great|good|perfect"
    r"|nice|handy|smart|fair|right)"
    r"|that\s+helps|that\s+makes\s+sense|makes\s+sense|good\s+to\s+know|noted"
    r"|got\s+it|understood|fair\s+enough|i\s+see|good\s+call|good\s+shout)?"
    rf"(?:\W|{_POLITENESS}\b)*$",
    re.I,
)


def _is_a_reaction(text: str) -> bool:
    """Is this utterance entirely a reaction to what she just said? Never raises.

    Deliberately whole-utterance anchored. A reaction with a request attached is a request.
    """
    try:
        s = (text or "").strip()
        # An EMPTY utterance is not a reaction. With the core optional the pattern matches "", and
        # answering True there would move an empty query out of the filler floor that owns it.
        return bool(s) and bool(_REACTION_ONLY_RE.match(s))
    except Exception:  # noqa: BLE001 — a veto must never cost a real search
        return False


def _is_searchable(query: str) -> bool:
    """Is there anything here worth sending to the engine?

    Board id 8 P5. This REPLACES the `has_garment_noun` gate, which asked the wrong question. That
    gate required a word from a hand-maintained list of ~70 garments, so it deflected "some Sporty
    and Rich items", "skims tops" and "just tops" — every one of which the engine answers well
    (measured: brand-only queries return the brand's own product, and SKIMS is not even in the
    brand graph). A vocabulary can only ever reject language it has not met yet, and users keep
    inventing it. The classifier already read the sentence; this is a floor under it, not a second
    opinion.

    The floor is what the original guard was actually for (board R4 P1): a VAD-truncated utterance
    ("I need a whole outfit. Can you find me…") must not reach the engine as a bare "mens …"
    query. That case leaves NOTHING but filler behind, which is exactly what this tests. Genuinely
    contentless asks are already filtered upstream — "find me some stuff" classifies as `unclear`
    and never reaches this handler at all.
    """
    # THE REACTION VETO RUNS FIRST, because a reaction survives the filler floor: "useful" is a
    # content word and the floor is a filler test, not a meaning test. See `_REACTION_ONLY_RE`.
    if _is_a_reaction(query):
        return False
    tokens = [t for t in re.findall(r"[a-z0-9][a-z0-9'\-]*", (query or "").lower())]
    return any(t not in _EMPTY_QUERY_TOKENS for t in tokens)


def _cap_query_words(query: str) -> str:
    """Clip a query to _SHOP_QUERY_MAX_WORDS (shared by the fresh-extraction re-inject and the
    adjustment builder, both of which can grow a query past the cap)."""
    words = query.split()
    return " ".join(words[:_SHOP_QUERY_MAX_WORDS]) if len(words) > _SHOP_QUERY_MAX_WORDS else query


# Board R3 P2 — adjustment cues that MODIFY the prior shop query instead of starting fresh.
# Board id 8: the definitions moved to controller/coaching_keywords.py when the intent classifier
# started needing them too — it has to ROUTE an adjustment here before this function can apply
# one, and it cannot import this module (handlers import the classifier, not the reverse).
_ADJ_BUDGET_RE = ADJ_BUDGET_RE
_ADJ_GENERAL_RE = ADJ_GENERAL_RE
_ADJ_VIBE_RE = ADJ_VIBE_RE

# A REFERENT THE UTTERANCE POINTS AT RATHER THAN NAMES. "some pieces like this", "more like that",
# "something similar". Only consulted once the held read has had its turn — see the call site.
_DEICTIC_RE = re.compile(
    r"\b(?:like\s+(?:this|that|these|those|it)|similar(?:\s+to\s+(?:this|that|these))?"
    r"|more\s+like\s+(?:this|that|these|it)|same\s+(?:vibe|idea|kind|sort)"
    r"|(?:this|that|the\s+same)\s+(?:vibe|look|style|aesthetic)|along\s+those\s+lines)\b",
    re.IGNORECASE,
)

# W1 SEAM 2 (2026-09-05) — A BARE DEMONSTRATIVE IS ALSO A REFERENT, WHEN SHE IS HOLDING A READ.
#
# `_DEICTIC_RE` above requires "like this" / "similar" / "this vibe" / "along those lines". It does
# NOT match a bare "this" -- so "where can i get this", the exact phrasing three shopping-camera
# packs use, fails the gate that guards `_query_from_held_read` and falls through to
# `_clean_shop_query(user_input)`.
#
# THIS IS THE SEAM THE REPORT MISSED, and it matters because it inverts the report's conclusion.
# The report says the held-read resolver "is correct and simply never gets control". Half true:
# with control handed to it, this phrasing would still not reach it.
#
# KEPT SEPARATE FROM `_DEICTIC_RE` RATHER THAN WIDENING IT. That expression also drives the
# "like this" fallback with nothing in front of the camera, and a bare "this" there has no
# referent at all -- widening it would resolve "where can i get this" against a stale card grid.
# This one is only ever consulted alongside a fresh, hash-matched read.
_BARE_DEICTIC_SOURCING_RE = re.compile(
    r"\b(?:where\s+can\s+i\s+(?:get|buy|find|shop\s+for)|how\s+much\s+(?:is|are|does)"
    r"|what\s+(?:is|are)|who\s+makes|can\s+i\s+(?:get|buy|find))\s+"
    # THE DEMONSTRATIVE MUST END THE CLAUSE. Without this, "where can i get that jacket" matches
    # on "get that" -- and that utterance NAMES its garment, so `_clean_shop_query` already
    # handles it and the held read is not needed. This path exists only for the case where he
    # names nothing because he is holding it up. Trailing function words are allowed through
    # ("where can i get this from") since they add no referent of their own.
    r"(?:this|that|these|those|it|them)"
    r"(?:\s+(?:from|at|for|then|please))*\s*[?.!,]*\s*$",
    re.IGNORECASE,
)

_EXPLICIT_DEICTIC_SHOP_RE = re.compile(
    r"\b(?:find\s+me|look\s+for|search\s+for|shop\s+for|pull\s+up)\b",
    re.IGNORECASE,
)


def _is_explicit_deictic_shop_request(user_input: str) -> bool:
    """True when the user explicitly asks to shop using the current visual as the referent."""
    text = user_input or ""
    return bool(_EXPLICIT_DEICTIC_SHOP_RE.search(text) and _DEICTIC_RE.search(text))


# IS THIS QUESTION ABOUT HIM? The second half of the closet-context conjunction. First and second
# person pronouns, plus the elliptical answers that carry an implied "I" — "To the dive bar",
# "Going out", "Something casual" are all replies to a question she asked about him.
_SELF_REFERENTIAL_RE = re.compile(
    r"\b(?:i|i'?m|i'?ve|i'?d|i'?ll|me|my|mine|myself|we|us|our"
    r"|you|your|u)\b"
    r"|^\s*(?:to|at|for|going|somewhere|something|just)\b",
    re.IGNORECASE,
)


# VENUE TYPES — the generic nouns a person uses when they mean "somewhere of this kind". A string
# that is nothing but these (plus articles) names no establishment, so no published dress code
# exists to research.
_VENUE_CATEGORY_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "some",
        "my",
        "our",
        "this",
        "that",
        "bar",
        "dive",
        "pub",
        "tavern",
        "club",
        "nightclub",
        "lounge",
        "speakeasy",
        "restaurant",
        "diner",
        "cafe",
        "café",
        "coffee",
        "shop",
        "bistro",
        "brasserie",
        "gym",
        "office",
        "work",
        "school",
        "church",
        "party",
        "wedding",
        "funeral",
        "dinner",
        "lunch",
        "brunch",
        "date",
        "meeting",
        "interview",
        "concert",
        "gig",
        "show",
        "museum",
        "gallery",
        "theatre",
        "theater",
        "cinema",
        "movies",
        "beach",
        "pool",
        "hotel",
        "resort",
        "airport",
        "flight",
        "game",
        "match",
        "steakhouse",
        "sushi",
        "pizza",
        "place",
        "spot",
        "joint",
        "venue",
        "night",
        "out",
        # Quality/size adjectives that qualify a category without naming one. "a nice restaurant"
        # is as generic as "a restaurant"; without these the unknown-token rule reads "nice" as
        # the name of an establishment.
        "nice",
        "good",
        "great",
        "fancy",
        "casual",
        "local",
        "new",
        "little",
        "small",
        "big",
        "cool",
        "chill",
        "upscale",
        "cheap",
        "expensive",
        "trendy",
        "old",
        "usual",
        "regular",
    }
)


def _names_an_establishment(venue: str) -> bool:
    """Does `venue` resolve to a SPECIFIC place, or is it a kind of place?

    "dive bar", "a nice restaurant", "the gym" are categories — every token is generic, and
    grounded research on them can only come back ungrounded and be discarded. "Balthazar",
    "Dorsia", "The Dead Rabbit" carry at least one token the category vocabulary does not know,
    which is the signal that there is a real place behind the string.

    Deliberately NOT a capitalisation test: STT capitalises inconsistently in both directions, so
    a case rule would gate live research on transport noise rather than on meaning. False
    positives are cheap here (one wasted research call on an odd phrasing); false negatives cost a
    real venue its published dress code, so an unknown token is always read as an establishment.
    """
    if not venue or not venue.strip():
        return False
    tokens = [t for t in re.findall(r"[a-zA-Zà-ÿ']+", venue.lower()) if t]
    if not tokens:
        return False
    return any(t not in _VENUE_CATEGORY_WORDS for t in tokens)


def _is_self_referential(text: str) -> bool:
    """Does this utterance put the user in it, explicitly or by ellipsis?

    Guards the closet-context widening so an impersonal knowledge question ("is brown with black
    fine", "what's the difference between oxford and derby") does not pull his wardrobe into the
    prompt just because an occasion happens to be live.

    Generous on the elliptical shapes deliberately: those are answers to a question she just
    asked, which is the whole case this exists to catch.
    """
    return bool(text) and bool(_SELF_REFERENTIAL_RE.search(text.strip()))


def _occasion_is_live(fsm: object, *, max_seconds: float = 300.0) -> bool:
    """Was an occasion set recently enough to make the current question about it?

    Deliberately NOT `bool(self.fsm.occasion)`. That field is sticky for the session on
    purpose, so testing it would mean every fashion question for the rest of the session
    loads the closet — prompt bulk on every turn, and personal phrasing on questions that
    were never about him.

    Fails closed when the FSM never stamped a time (an older write path): an occasion we
    cannot date is one we cannot call live.
    """
    if not fsm or not getattr(fsm, "occasion", None):
        return False
    set_at = getattr(fsm, "occasion_set_at", None)
    if set_at is None:
        return False
    return (time.monotonic() - set_at) <= max_seconds


def _carried_aesthetic(state: object, user_input: str) -> str:
    """The utterance `apply_aesthetic_vocab` should read — this turn's, or the session's.

    Returns a STRING FOR THE VOCAB TO PARSE rather than an aesthetic key, because
    `apply_aesthetic_vocab(query, utterance)` detects the aesthetic itself and a second
    detection path here would be a second place for the two to disagree.

    Three rules, in order:

    1. A NEGATED mention is never adopted. `detect_aesthetic` is a plain alias regex and fires
       the same on "I want streetwear" and "I don't want streetwear"; adopting the second would
       carry a rejection forward as a preference. On a rejection this returns the raw utterance
       and lets the carried value stand (the correction path handles the `away` side).
    2. A live mention wins and is stamped, so the next turn inherits it.
    3. Otherwise fall back to the session's carried aesthetic, but only while the shop context
       is fresh — a hunt from twenty turns ago should not colour a new one.
    """
    from services.mart.aesthetic_vocab import detect_aesthetic, strip_aesthetic

    from controller.shop_correction import aesthetic_is_negated

    text = user_input or ""
    named = detect_aesthetic(text)
    if named and not aesthetic_is_negated(text, named):
        state.last_shop_aesthetic = named
        return text
    if named:
        # REJECTED, SO IT MUST NOT REACH THE VOCAB AT ALL — not merely "do not adopt it".
        # `detect_aesthetic` resolves by LONGEST ALIAS rather than by position, so the string
        # built below ("<carried> <utterance>") can have the rejected word win on length.
        # Measured: carried "workwear" plus "I don't want streetwear" searched for STREETWEAR —
        # the same inversion `shop_correction` exists to prevent, arriving on the query axis
        # instead of the rejection axis. Strip it; the rest of the utterance survives.
        text = strip_aesthetic(text, named)

    carried = getattr(state, "last_shop_aesthetic", None)
    if carried and _shop_context_is_fresh(state):
        logger.info("shop_for_item: carrying aesthetic %r from the session", carried)
        # Hand the vocab the carried word alongside the live utterance so a colour or garment
        # stated THIS turn still survives the rewrite — the vocab preserves what it reads. Any
        # rejected aesthetic is already gone, so the carried one is the only one in the string
        # and the alias table's ordering cannot decide the outcome.
        return f"{carried} {text}".strip()
    return text


def _shop_context_is_fresh(state: object) -> bool:
    """`state.shop_context_fresh()`, tolerating a state object that does not have it.

    Same discipline as the held-read `getattr` guard further down: several test doubles in this
    suite are `SimpleNamespace`s carrying only the fields the case under test needs, and a gate
    must not require more of `self` than the code it guards. Absent method reads as NOT fresh,
    which is the conservative direction for the NEW behaviours this predicate gates — see
    `_prior_query_for_adjustment` for why the pre-existing one is not gated the same way.
    """
    fn = getattr(state, "shop_context_fresh", None)
    if not callable(fn):
        return False
    try:
        return bool(fn())
    except Exception:  # noqa: BLE001 — a freshness probe must never cost the turn
        return False


def _prior_query_for_adjustment(state: object) -> str | None:
    """The prior shop query `_maybe_adjust_prior_query` may build on.

    THE RECENCY BOUND IS PART OF THE NEW BEHAVIOUR, NOT A RETROFIT ONTO THE OLD ONE. Board R3 P2's
    adjustment path ("cheaper", "in olive", "show me more") has shipped unbounded for months, and
    `EURA_SHOP_CONTINUITY` off has to mean byte-identical to what is in production today —
    otherwise flipping the flag off during an incident would silently disable a working feature
    rather than just the new one. So: flag off, the prior is returned exactly as before; flag on,
    it has to still be live.
    """
    prior = getattr(state, "last_shop_query", None)
    if not prior:
        return None

    import utils.config as _cfg

    if not getattr(_cfg, "EURA_SHOP_CONTINUITY", False):
        return prior
    return prior if _shop_context_is_fresh(state) else None


def _deflect_line(state: object) -> str:
    """What she says when nothing in the turn resolves to a searchable piece.

    THE SAME SENTENCE TWICE IS ITS OWN DEFECT. Prod 2026-09-01 shipped
    "What are you hunting for? Name the piece and I'll pull some options." verbatim at 19:35:36
    and again at 19:38:13, three minutes apart, in one conversation. The line is fine once; the
    second identical delivery is what makes her sound like a form field rather than a person who
    was just talking to him.

    Two variants, not a rotation table: the second one exists because by the time she asks twice,
    there IS shared context to point at, and repeating the cold-open phrasing throws it away.
    """
    prior = getattr(state, "last_shop_query", None)
    if prior and _shop_context_is_fresh(state):
        return f"Still on {prior}, or something else?"
    return "What are you hunting for? Name the piece and I'll pull some options."


def _referent_from_cards(phrases: list[str] | None) -> str:
    """The garment phrase a deictic points at when the only thing on screen is her cards.

    JOINS THEM RATHER THAN PICKING ONE. "Find me some pieces like this" after a strip of five is
    plural and means the strip, not a member of it; picking the first would answer a question he
    did not ask. Capped at three because the query is a search string and a five-garment string
    matches nothing.

    Deliberately NOT deduplicated to a category the way `_category_from_last_products` is: that
    function exists because product TITLES are noisy retail strings, and these phrases are hers --
    "graphic tee", "dark jeans" -- already the words a search wants.
    """
    # A BARE STRING IS NOT A LIST OF PHRASES. Iterating one yields characters, and every
    # character passes an `isinstance(p, str)` check -- so a malformed stash would have resolved
    # "cargos" into "c, a, r" and searched it. Caught by the fixture, which is what it is for.
    if not isinstance(phrases, (list, tuple)):
        return ""
    kept = [p.strip() for p in phrases if isinstance(p, str) and p.strip()][:3]
    return ", ".join(kept)


def _category_from_last_products(products: list[dict] | None) -> str:
    """The garment category the last shown picks agreed on, or "" when they did not.

    Last resort behind `last_shop_query` — the query is the phrase SHE searched, which is closer
    to what he asked for than a category inferred back out of the results. This only earns its
    place when the query is gone (an older code path, a cleared field) but the picks survive.

    Requires an outright majority rather than a plurality: a mixed strip has no single referent,
    and guessing one is how "like this" starts meaning something the user never said.
    """
    if not products:
        return ""
    counts: dict[str, int] = {}
    for p in products:
        cat = ((p.get("category") or "") if isinstance(p, dict) else "").strip().lower()
        if cat:
            counts[cat] = counts.get(cat, 0) + 1
    if not counts:
        return ""
    top, n = max(counts.items(), key=lambda kv: kv[1])
    return top if n * 2 > len(products) else ""


def _maybe_adjust_prior_query(utterance: str, prior: str | None) -> str | None:
    """Board R3 P2. If `utterance` ADJUSTS the prior shop turn (rather than naming a new garment),
    build the next query by modifying `prior`. Returns None to fall through to normal extraction
    when there is no prior, the user named a garment (fresh search / type switch), or no
    adjustment cue is present.

    - color ("same but in olive", "any in navy") -> swap/add the color on `prior`
    - vibe ("something more structured", "dressier") -> append the descriptor to `prior`
    - budget ("cheaper", "under 80") + general re-search ("show me more", "other options") ->
      re-run `prior` unchanged (the budget cap already rode into shop_budget_max upstream)
    """
    if not prior:
        return None
    text = (utterance or "").lower()
    # A named garment is a FRESH request (a type switch like "cheaper sweaters"), not an adjustment.
    if has_garment_noun(text):
        return None

    tokens = re.findall(r"[a-z][a-z\-]*", text)

    # Color: swap the requested color into prior (drop any existing color modifier first).
    color = next((t for t in tokens if t in COLOR_MODIFIERS), "")
    if color:
        kept = [w for w in prior.split() if w.lower() not in COLOR_MODIFIERS]
        return _cap_query_words(" ".join([color, *kept]))

    # Material (board R4 P2): swap the requested fabric into prior (drop any existing material
    # modifier first), so last_shop_query="bomber jacket" + "do they have that in leather?" ->
    # "leather bomber jacket". Mirrors the color branch; a named garment already bailed above.
    material = next((t for t in tokens if t in MATERIAL_MODIFIERS), "")
    if material:
        kept = [w for w in prior.split() if w.lower() not in MATERIAL_MODIFIERS]
        return _cap_query_words(" ".join([material, *kept]))

    # Vibe: append the descriptor (skip if prior already carries it — no duplicate churn).
    vibe = _ADJ_VIBE_RE.search(text)
    if vibe:
        term = vibe.group(0).lower()
        if term in {w.lower() for w in prior.split()}:
            return prior
        return _cap_query_words(f"{prior} {term}")

    # BRAND STEER (2026-08-26). "any chance you can find something like that from taylor
    # stitch" is an adjustment — he named a HOUSE and referred to the jacket under discussion —
    # and it was the one adjustment shape with no branch here, so it fell through to normal
    # extraction, found no garment noun, and deflected: "What are you hunting for? Name the
    # piece." He had just named it, twice, over two turns.
    #
    # Worse than a miss: on the same pack that morning she searched Taylor Stitch and narrated
    # the miss honestly, which is the better behaviour. And a question that does not change the
    # recommendation, asked instead of acting, is precisely what Goal 4 exists to suppress.
    #
    # Placed after the attribute branches and before the general one, so "cheaper Taylor Stitch
    # ones" still takes the budget path with the brand carried along in `prior`.
    brand = _detect_shop_brand(text)
    if brand:
        if brand.lower() in prior.lower():
            return prior
        return _cap_query_words(f"{brand} {_accountable_terms(prior)}")

    # Budget / general re-search: reuse prior verbatim.
    if _ADJ_BUDGET_RE.search(text) or _ADJ_GENERAL_RE.search(text):
        return prior

    # THE CUE LIST IS NOT THE BUDGET PARSER, AND THAT GAP SHIPPED (prod 2026-09-01).
    #
    #     USER: Can you find me some that are less than 70 bucks   -> searched hoodies
    #     USER: Less than 30                                        -> "What are you hunting for?"
    #
    # `_parse_shop_budget` handles "less than 30" perfectly — `_SHOP_BUDGET` has covered
    # `less than|no more than|cheaper than` for months, and `state.shop_budget_max` was correctly
    # set to 30 upstream on that very turn. What failed is that the branch above asks
    # `ADJ_BUDGET_RE`, a SECOND and narrower vocabulary that has no `less than`. Two lists for one
    # concept, and they drifted. The first request only worked because gpt-4o-mini happened to
    # slot-fill `item="hoodies"` from context; the second time it did not, and there was no
    # deterministic floor underneath it.
    #
    # So ask the parser itself. If this utterance carries a real, parseable ceiling and names no
    # garment, it is a budget adjustment whatever vocabulary the cue lists happen to hold — and it
    # stays correct as those lists change. The ceiling itself already rode into `shop_budget_max`
    # (mira_controller.py, every turn), so returning `prior` unchanged re-runs the same garment
    # under the new cap.
    #
    # False positives are already handled where they belong: `_NON_MONEY_UNIT` rejects
    # "about 30 minutes", and the bare-price branch needs a `$` or `dollars|bucks|usd`, so
    # "I'm 30" and "size 30" do not parse as budgets here or anywhere else.
    if _parse_shop_budget(utterance) is not None:
        return prior

    return None


# SILHOUETTE AND FIT WORDS — a real gap in `services/mart/garment_vocab`, which knows colours,
# materials, weights, patterns and garment nouns but nothing about SHAPE. Without these,
# `_accountable_terms` below reads "wide leg trousers" the same way it reads "uni cloth shirts":
# two unknown tokens in front of a garment noun. One of those is ASR residue and the other is the
# whole point of the request.
#
# Local rather than in garment_vocab on purpose, for now: that module is imported by the feed, the
# looks resolver and the harness, and a defect-repair commit is the wrong place to widen a
# vocabulary four subsystems read. It belongs there eventually.
_SILHOUETTE_MODIFIERS: frozenset[str] = frozenset(
    {
        "wide",
        "leg",
        "slim",
        "skinny",
        "straight",
        "relaxed",
        "loose",
        "baggy",
        "oversized",
        "boxy",
        "tapered",
        "cropped",
        "crop",
        "fitted",
        "slouchy",
        "roomy",
        "tailored",
        "high",
        "low",
        "mid",
        "rise",
        "waisted",
        "long",
        "short",
        "longline",
        "sleeve",
        "sleeved",
        "sleeveless",
        "neck",
        "crew",
        "vneck",
        "v-neck",
        "turtleneck",
        "button",
        "down",
        "zip",
        "quarter",
        "half",
        "full",
        "pleated",
        "flat",
        "front",
        "double",
        "single",
        "breasted",
        "regular",
        "classic",
        "slimfit",
        "athletic",
        "boot",
        "bootcut",
        "flare",
        "flared",
    }
)

# Seasons and occasions, for the same reason: "lightweight jacket for spring" is fully specified
# and none of it is residue. Function words are excluded from the residue test entirely rather
# than listed as accountable — "for" carries no request, but it is not noise either.
_CONTEXT_MODIFIERS: frozenset[str] = frozenset(
    {
        "spring",
        "summer",
        "fall",
        "autumn",
        "winter",
        "work",
        "office",
        "wedding",
        "interview",
        "date",
        "party",
        "dinner",
        "travel",
        "casual",
        "formal",
        "smart",
        "business",
        "gym",
        "running",
        "hiking",
        "beach",
        "everyday",
        "weekend",
        "evening",
        "night",
        "day",
    }
)

_FUNCTION_WORDS: frozenset[str] = frozenset(
    {"a", "an", "the", "for", "with", "in", "of", "and", "or", "to", "my", "some", "that", "this"}
)


def _accountable_terms(prior: str) -> str:
    """The prior query, minus anything no vocabulary can account for.

    THE DEFECT (prod 2026-08-31). Turn 1: "Can you just find me uni cloth shirts?" — ASR for
    "Uniqlo", and `_clean_shop_query` kept it verbatim because "shirts" is a garment noun and
    "uni cloth" rode along as modifiers. Turn 2: "Can you just find me some H and M items?" —
    "items" is not a garment noun, so the fresh-request bail above did not fire, the brand branch
    took over, and the search that ran was:

        H&M uni cloth shirts

    A mis-heard brand from one turn ago, welded to the brand the user had just named instead.

    THE STEER IS RIGHT; WHAT IT CARRIES WAS WRONG. "Some H&M items" after two turns about shirts
    really does mean H&M shirts, and returning None here would have deflected with "what are you
    hunting for?" on a turn where the answer was plain. So the branch keeps its job and the prior
    is filtered to terms the system can actually name: a garment noun, a colour, a material, or a
    weight. Everything else is unparsed residue, and residue is exactly what ASR errors look like.

        "uni cloth shirts"    -> "shirts"              (uni, cloth: no vocabulary knows them)
        "bomber jacket"       -> "bomber jacket"       (both garment nouns — the steer's real case)
        "navy linen shirt"    -> "navy linen shirt"
        "wide leg trousers"   -> "wide leg trousers"   (via _SILHOUETTE_MODIFIERS)

    THE TRADEOFF, STATED. "uni cloth" and "wide leg" are lexically the same shape — two unknown
    tokens in front of a garment noun — and only one of them is noise. No vocabulary can separate
    them, so the silhouette set above is what keeps the common case whole, and a genuinely novel
    modifier ("gorpcore trousers") will still be dropped on a brand pivot. That is the losing side
    of the trade and it is worth it: "Zara trousers" is a good search, and "H&M uni cloth shirts"
    is not a search at all. It only ever applies when the user PIVOTS TO A DIFFERENT BRAND, which
    is already a re-specification of the request.

    Falls back to the head noun, then to the prior unchanged, so this can never return empty and
    turn a working search into a blank one.
    """
    from services.mart.garment_vocab import WEIGHT_MODIFIERS

    def _accountable(word: str) -> bool:
        w = word.lower().strip("-,.")
        return (
            w in COLOR_MODIFIERS
            or w in MATERIAL_MODIFIERS
            or w in WEIGHT_MODIFIERS
            or w in _SILHOUETTE_MODIFIERS
            or w in _CONTEXT_MODIFIERS
            or has_garment_noun(w)
        )

    words = prior.split()
    # NOTHING UNACCOUNTABLE -> RETURN THE PRIOR UNTOUCHED. Filtering a query that has no residue
    # in it can only lose word order and connectors ("lightweight jacket for spring" would come
    # back as "lightweight jacket spring"), and there is nothing to gain by rewriting a query that
    # was already fine. Function words are exempt from the test: "for" carries no request, but it
    # is not noise either.
    residue = [w for w in words if w.lower().strip("-,.") not in _FUNCTION_WORDS and not _accountable(w)]
    if not residue:
        return prior

    kept = [w for w in words if _accountable(w)]
    if kept:
        return " ".join(kept)
    return first_garment_noun(prior) or prior


# THE BRAND IS THE FIRST THING THE EXTRACTION THROWS AWAY (prod 2026-09-04, 18:22:12).
#
#     USER:  "Can you find me some pants from zara?"
#     SEARCH: pants
#     EURA:  "Quick heads-up, none of these actually came from Zara..."
#
# The classifier's `item` param is specified as "the garment phrase" and gpt-4o-mini honours that
# literally, so a brand the user said out loud arrives as `pants`. Nothing downstream re-adds it:
# `_clean_shop_query` cannot restore a word that never reached it, and `reinject_modifiers` only
# knows colours and materials.
#
# FOUR SEPARATE BRAND MECHANISMS THEN READ THE QUERY AND FIND NOTHING, which is why one dropped
# token loses the whole feature and not just some ranking nuance:
#
#   recommend._named_shop_brands   -> no first-party shop steer
#   recommend._named_query_brands  -> no brand filter, no `brand_unreachable` verdict
#   first_party.needs_open_web     -> THE ONE THAT MATTERS HERE. Zara has no Shopify shop GID, so
#                                     the need routes Branch A to the UNGATED tier-2 call, which
#                                     is never thin — it returned 14 rows of other people's
#                                     storefronts and the need failed CONFIDENTLY. The open-web
#                                     widening that exists for exactly this brand never fired.
#   first_party.rank_first_party_first -> nothing to rank toward
#
# Reproduced at the retriever with the prod row shape: query `pants` -> tier2_served_branch_a, no
# SerpAPI call, zara.com unreachable; query `zara pants` -> branch_a_no_first_party ->
# branch_a_first_party_backfilled, zara.com ranked first. The mechanism was correct all along and
# was being handed a query with the brand already removed.
#
# THE PIVOT BRANCH ALREADY DOES THIS AND ONLY ON A FOLLOW-UP TURN. `_maybe_adjust_prior_query`
# prepends a named brand to the PRIOR query ("something from zara" -> "Zara wide leg trousers"),
# which is why the second turn of a hunt works and the first turn does not. This is that same
# rule, applied where a fresh request builds its query.
#
# NARROW AND EXPLICIT rather than reusing `shop_correction._NEGATORS`: that list is tuned for
# aesthetics ("less", "away from"), and widening it there would change the carried-aesthetic
# verdict on turns that have nothing to do with brands.
_BRAND_EXCLUSION_RE = re.compile(
    r"\b(?:not|no|non|isn'?t|aren'?t|don'?t|do\s+not|doesn'?t|never|avoid|skip|hate|dislike"
    r"|instead\s+of|other\s+than|besides|except|but\s+not|anything\s+but|rather\s+than|away\s+from"
    r"|sick\s+of|tired\s+of)\b",
    re.IGNORECASE,
)
_BRAND_EXCLUSION_WINDOW_WORDS = 4


def _brand_is_excluded(utterance: str, record: dict) -> bool:
    """Is the brand named as the thing to AVOID? "anything but zara", "not uniqlo".

    Same short-window discipline as `shop_correction._negated_at`, and for the same reason: a
    sentence-wide scope reads "I don't want fast fashion, find me zara" as a rejection of Zara.
    The window is placed on the SURFACE FORM the utterance actually used, so an alias match
    ("h and m") is scoped as accurately as the display name.
    """
    low = (utterance or "").lower()
    forms = [str(record.get("full_name") or ""), str(record.get("brand") or "")]
    forms += [str(a or "") for a in (record.get("aliases") or [])]
    idx = -1
    for form in forms:
        needle = form.strip().lower()
        if not needle:
            continue
        # WORD-BOUNDED, never `str.find`. H&M slugs to "hm" in both `brand` and `full_name`, and
        # `first_party.named_brands` records what a bare substring test does with that: `_slug(
        # "richmondgoods.com")` contains "hm". A spurious hit would place the negation window at
        # the wrong offset and could read an unrelated "not" as a rejection of the brand.
        hit = re.search(rf"\b{re.escape(needle)}\b", low)
        if hit and (idx < 0 or hit.start() < idx):
            idx = hit.start()
    if idx < 0:
        return False
    window = " ".join(low[:idx].split()[-_BRAND_EXCLUSION_WINDOW_WORDS:])
    return bool(_BRAND_EXCLUSION_RE.search(window))


def _reinject_brand(query: str, utterance: str) -> str:
    """Restore a brand the utterance named but the extracted query dropped.

    No-op — byte-identical to today — unless the injection is unambiguous:
      - the query is empty (the deflect gates own that case), or
      - the query ALREADY names a brand (the extraction kept it, or the pivot branch put it
        there; a second one would be two brands answering one question), or
      - the utterance names none, which is most turns, or
      - the one it names is named to be avoided.

    PREPENDED, not appended, so `_cap_query_words` cannot clip the brand off the end of a query
    that is already at the word limit — and because "Zara wide leg trousers" is the order the
    pivot branch and every retailer search box already use.
    """
    if not query or not utterance:
        return query
    if _detect_shop_brand(query):
        return query
    try:
        from services.fashion.brand_graph import get_brand_graph

        hits = get_brand_graph().detect_brands_in_text(utterance, max_brands=1)
    except Exception:  # a graph failure must never break a shop turn
        return query
    record = (hits or [{}])[0]
    name = str(record.get("full_name") or "").strip()
    if not name or _brand_is_excluded(utterance, record):
        return query
    logger.info("shop_for_item: brand %r restored to query %r (extraction dropped it)", name, query)
    return _cap_query_words(f"{name} {query}")


def _detect_shop_brand(text: str) -> str:
    """The brand-graph name the utterance names, or "". Never raises.

    Reads the graph rather than a local list so a brand added to the curated data is steerable
    the same day, and so this cannot drift from what the shop path already believes a brand is.
    """
    try:
        # THE SINGLETON, not a fresh `BrandGraph()`. Constructing one re-reads and re-parses
        # brand_graph.jsonl from disk, and this runs inside `_maybe_adjust_prior_query` on the
        # shop path — prod 2026-09-01 logged `brand_graph: loaded 156 brands (136 aliases)` twice
        # inside two consecutive shop turns, mid-request, on the latency-critical path. The lazy
        # singleton exists for exactly this; this call site was the one that went around it.
        from services.fashion.brand_graph import get_brand_graph

        hits = get_brand_graph().detect_brands_in_text(text or "", max_brands=1)
        return str((hits or [{}])[0].get("full_name") or "")
    except Exception:
        return ""


# A PROACTIVE shop offer Eura volunteers mid-coaching ("...want me to find some?"). When
# commerce is on she offers to search on a gap turn (prompts/eura_coaching_system.py
# commerce_active) — but that offer is free LLM text and, unlike the multi-item split path,
# arms NO pending state, so a bare "yeah" dead-ends in chat (board Problem 6). We detect the
# offer on the coaching reply and arm the SAME shop_pending_* slot the multi-item path uses.
#
# Matches "want me to find", "I'll pull", "I could track down", "shall I source", etc.
# Deliberately NOT commerce_ban's inline "if you want to grab one" — that says "want TO",
# not "want ME to", and only renders when the flag is OFF (where the helper no-ops anyway).
_OFFER_RE = re.compile(
    r"\b(?:want me to|i(?:'ll| will| can| could)|shall i|should i)\s+(?:go\s+)?"
    r"(?:find|pull|track\s+down|source|grab|dig\s+up|hunt\s+down|scout|round\s+up)\b",
    re.IGNORECASE,
)

# A garment right after one of these is something the user already OWNS ("your navy knit"),
# not the gap piece being offered — used to prefer the recommended item when a reply names both.
# Definition moved to services/mart/garment_vocab so the reference-card extractor can share it
# (services/ must not import controller/); aliased here so every call site is unchanged.
_OWNERSHIP_CUES = OWNERSHIP_CUES

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z\-']*")


def _extract_offered_garment(response: str) -> str:
    """The garment phrase a proactive offer is about — usually named EARLIER in the reply
    than the offer verb ("Olive trousers would anchor that. Want me to find some?"), so scan
    the FULL response (across sentence boundaries), not the clause around the match.

    Prefer a garment noun NOT flagged as owned ("your navy knit"); keep an adjacent color
    adjective so style survives ("olive trousers"). Owned-only replies ("your chinos are
    tired — want me to find fresh ones?") still arm the owned category (the correct search).
    Returns "" only when NO garment noun appears at all — the caller then does not arm, so a
    "yeah" is never routed into an empty query (board Problem 6; a documented v1 gap).
    """
    if not response:
        return ""
    m = _OFFER_RE.search(response)
    cut = m.start() if m else len(response)
    toks = list(_WORD_RE.finditer(response))

    def _is_noun(tok) -> bool:
        w = tok.group().lower()
        return w in GARMENT_NOUNS or (w.endswith("s") and w[:-1] in GARMENT_NOUNS)

    def _owned(i: int) -> bool:
        # A possessive marks the noun as owned, but a color adjective can sit between them
        # ("your navy knit") — skip color words when looking back for the ownership cue.
        j = i - 1
        while j >= 0 and toks[j].group().lower() in COLOR_WORDS:
            j -= 1
        return j >= 0 and toks[j].group().lower() in _OWNERSHIP_CUES

    pre = [i for i, t in enumerate(toks) if t.start() < cut and _is_noun(t)]
    hits = pre or [i for i, t in enumerate(toks) if _is_noun(t)]  # fallback: noun only after the verb
    if not hits:
        return ""
    unowned = [i for i in hits if not _owned(i)]
    idx = (unowned or hits)[0]  # gap item = first un-owned noun; else fall back to the owned category
    noun = toks[idx].group()
    if idx > 0 and toks[idx - 1].group().lower() in COLOR_WORDS:
        return f"{toks[idx - 1].group()} {noun}".lower()
    return noun.lower()


# Spelled cardinals we honor as a product count (one..ten). Articles "a"/"an" are NOT here —
# "find me a jacket" is one garment, not a request for one option (board commerce P4 review #2).
_SHOP_COUNT_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
_COUNT_TOKEN = r"(\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten)"
# A count must sit next to a count cue so prices/sizes can't be misread as counts (the budget
# tokens are stripped first regardless). Two shapes: a VERB lead-in ("find me 5", "pull 10",
# "show me three") or a count NOUN trailing the number ("5 options", "three pieces").
_SHOP_COUNT_VERB = re.compile(
    r"\b(?:find|show|give|get|send|pull|grab|pick)\s+(?:me\s+)?" + _COUNT_TOKEN + r"\b",
    re.IGNORECASE,
)
_SHOP_COUNT_NOUN = re.compile(
    _COUNT_TOKEN + r"\s+(?:\w+\s+){0,2}?(?:options?|pieces?|items?|things?|pairs?|picks?|choices?|results?|looks?)\b",
    re.IGNORECASE,
)
# A BARE verb-lead number ("find me 5") with no count-noun is only a count when it's a plausible
# one. A large bare number is almost always a model/size/year ("find me 501 jeans" -> Levi's 501,
# not 501 options), so above this ceiling we ignore it rather than fire a false pushback.
_SHOP_BARE_COUNT_MAX = 12


def _parse_shop_count(text: str) -> tuple[int | None, bool]:
    """Extract an explicit user-requested product count (board commerce P4).

    Returns (requested_count, over_cap):
      - (n, False)    user asked for n in 1..5  -> narrate exactly n
      - (None, True)  user asked for >5         -> Eura pushes back, narrates her default 2-3
      - (None, False) no explicit honored count -> keep the default 2-3 narration

    Bare articles ("a"/"an") are never a count: "find me a jacket" -> (None, False). Budget /
    price numbers are stripped first so "boots under $300" / "150 max" never read as a count.
    The fixed phrases "a couple" -> 2 and "a few"/"several" -> 3 are honored.
    """
    t = (text or "").lower()
    # Strip budget/price tokens up front so a price digit can't be parsed as a count.
    for rx in (_SHOP_BUDGET, _SHOP_BUDGET_RANGE, _SHOP_BUDGET_POST_CUE, _SHOP_PRICE_PLAIN):
        t = rx.sub(" ", t)

    n: int | None = None
    # Fixed quantity phrases (the only place a bare article participates), guarded against
    # "a couple hundred"-style price phrasing.
    money_tail = r"(?!\s+(?:hundred|thousand|grand|bucks?|dollars?|k\b))"
    if re.search(r"\ba couple\b" + money_tail, t):
        n = 2
    elif re.search(r"\b(?:a few|several)\b" + money_tail, t):
        n = 3
    else:

        def _tok_val(tok: str) -> int | None:
            return int(tok) if tok.isdigit() else _SHOP_COUNT_WORDS.get(tok)

        # A count next to a count-noun ("50 options") is unambiguous at any magnitude. A bare
        # verb lead-in ("find me 5") is only honored when it's a plausible count — this is what
        # keeps "find me 501 jeans" (a model number) from reading as 501 options.
        m = _SHOP_COUNT_NOUN.search(t)
        if m:
            n = _tok_val(m.group(1))
        else:
            m = _SHOP_COUNT_VERB.search(t)
            if m:
                v = _tok_val(m.group(1))
                if v is not None and v <= _SHOP_BARE_COUNT_MAX:
                    n = v

    if n is None or n < 1:
        return (None, False)
    if n > 5:
        return (None, True)  # over_cap: pushback framing, then curate the default 2-3
    return (n, False)


# Board Problem 7 — the readback fields for the shown-products stash. Kept intentionally
# small: enough for Eura to read back retailer + price and for the future sidecar card to render,
# without holding image bytes or the full SerpAPI payload in session state. `source_type`
# (Problem 8 R2 FIX 2) rides along so a later turn can still frame a pick as secondhand.
# `engine` rides along (board NON-OUTFIT-SCENARIOS-2026-08-26 item 4): which lane served the
# row — catalog or serpapi. Without it a stashed pick cannot be attributed to a lane after the
# fact, and "was this the vouched surface or the open web" is the first question asked of any
# commerce artifact.
_SHOP_STASH_FIELDS = ("title", "brand", "source", "source_type", "price", "product_url", "engine")


# Words that say the brand was out of reach. Bare "no" is deliberately absent ("No need to overspend
# on Zara trousers" does not say Zara was unavailable), and every miss word must sit within three
# words of the brand mention.
_BRAND_MISS_WORDS = re.compile(
    r"\b(?:isn'?t|is not|not|can'?t|cannot|couldn'?t|could not|none|nothing|unavailable|out of reach|"
    r"doesn'?t|don'?t|didn'?t|won'?t|no longer)\b",
    re.IGNORECASE,
)
_BRAND_TOKEN = "BRANDXQ"


def _closest_brand(products: list | None) -> str | None:
    """The brand the user named when these cards are its closest stand-ins, or None.

    Read off the CARD (`recommend_products` stamps `closest_to_brand` when nothing verified as the
    named brand) so every narration door — same-turn, next-turn, voice delivery, harness — sees it
    without a report threaded through."""
    # EVERY card, not the first: a planner fan-out can interleave a primary's real on-brand cards
    # with an extra query's stand-ins, and one stamped card must not relabel the whole strip.
    cards = [p for p in (products or []) if isinstance(p, dict)]
    if not cards or not all(p.get("closest_to_brand") for p in cards):
        return None
    return str(cards[0]["closest_to_brand"])


def _ensure_brand_lead(text: str, brand: str | None) -> str:
    """Make the FIRST sentence say the named brand was not reachable. Deterministic.

    The prompt asks her to lead with it, but a prompt is guidance and this is the line that
    decides whether "none of these are actually Kapital, but they're solid alternatives" ships
    again. When her first sentence already names the brand, her words stand."""
    if not brand:
        return text
    body = (text or "").strip()
    # The brand is masked BEFORE the sentence split, so a dotted name ("A.P.C.") cannot end the
    # first sentence early and make an honest lead read as missing.
    masked = re.sub(re.escape(brand), _BRAND_TOKEN, body, flags=re.IGNORECASE)
    first = re.split(r"(?<=[.!?])\s", masked, maxsplit=1)[0]
    # Naming the brand is not enough — "I found a few options for zara pants" names it and says the
    # opposite of the truth. The first sentence must name it AND say, next to it, that it was out of reach.
    words = first.split()
    for i, w in enumerate(words):
        if _BRAND_TOKEN in w:
            window = " ".join(words[max(0, i - 3) : i + 4])
            if _BRAND_MISS_WORDS.search(window):
                return body
    lead = f"{brand} isn't somewhere I can buy from, so here's the closest I found."
    return f"{lead} {body}".strip()


def _compact_shop_products(products: list) -> list[dict]:
    """Reduce narrated product dicts to the compact stash stored on SessionState.last_shop_products
    (board Problem 7). Tolerates missing keys — a pick with no product_url still stashes cleanly."""
    return [{k: p.get(k) for k in _SHOP_STASH_FIELDS} for p in (products or []) if isinstance(p, dict)]


#: C1's flag. Default OFF: it changes the ceiling a live product search runs at, and the
#: round's rule is that a flag whose OFF path is not byte-identical is not a flag. Read at call
#: time so a test can flip it without a reload.
def _basket_budget_enabled() -> bool:
    import os

    return os.getenv("EURA_C1_BASKET_BUDGET", "on").lower() not in ("0", "false", "no", "off")


def _purchase_fallback_line(products: list | None) -> str:
    """Deterministic buy-hand-off for board Problem 7 when the LLM is unavailable — reads the top
    pick's retailer + price straight from the stash so a purchase request never dead-ends."""
    top = products[0] if isinstance(products, list) and products else None
    if isinstance(top, dict):
        retailer = (top.get("source") or top.get("brand") or "").strip()
        price = str(top.get("price") or "").strip()
        if retailer and price:
            return f"It's the card on your screen — {retailer}, around {price}. Tap through and it's yours."
        if retailer:
            return f"It's the card on your screen — head to {retailer} to grab it."
    return "It's the card on your screen — tap through to grab it."


#: J6 — "DO I NEED TO BUY X?" IS NOT A PRODUCT SEARCH.
#:
#: It is an ownership-and-sufficiency question, answerable from the item state and
#: the occasion she already has. Run 53b7ecf1 T4 asked exactly this and got the canned
#: deflection; she answered it correctly one turn later anyway.
#:
#: NARROW ON PURPOSE, and the negative lookahead is the load-bearing half: a real
#: product request often OPENS the same way ("do i need to buy a jacket — can you find
#: me one", "what should i buy"). This must match the question about SUFFICIENCY, not
#: the request to go shopping, because a false positive here is a capability leak —
#: she would start answering shopping requests from a closet she cannot shop.
_SUFFICIENCY_Q_RE = re.compile(
    r"(?:\bdo\s+i\s+(?:need|have)\s+to\s+(?:buy|get|pick\s+up)"
    r"|\bwould\s+i\s+need\s+to\s+(?:buy|get)"
    r"|\bdo\s+i\s+need\s+(?:a|an|any|anything|something)"
    r"|\bis\s+that\s+enough\b"
    r"|\bdo\s+i\s+have\s+enough\b"
    r"|\bwhat(?:'s| is)\s+missing\b"
    r"|\bam\s+i\s+missing\s+anything\b)",
    re.I,
)

#: Phrases that mean he wants PRODUCTS surfaced, which is the thing she cannot do.
#: Checked after the sufficiency match and wins outright.
_WANTS_PRODUCTS_RE = re.compile(
    r"\b(?:find\s+me|show\s+me|pull\s+up|link|links|where\s+can\s+i"
    r"|recommend\s+(?:me|some)|send\s+me|any\s+recs|got\s+any\s+recs"
    r"|under\s+\$?\d+|budget)\b",
    re.I,
)


def _is_sufficiency_question(text: str) -> bool:
    """Is he asking whether what he HAS is enough, rather than asking to shop?"""
    if not isinstance(text, str) or not text:
        return False
    if _WANTS_PRODUCTS_RE.search(text):
        return False
    return bool(_SUFFICIENCY_Q_RE.search(text))


class ChatHandlersMixin:
    """Mixin providing chat/question handler methods for MiraController."""

    def _fork_followup_context(self, coaching_ctx: dict | None) -> str:
        """(d2) board #478 Q1 — the held reasoner read, for a FOLLOW-UP chat turn.

        The verdict is SESSION-LIVED, but chat handlers have never injected any verdict content. So
        on beat 3 — "why not?", "what about the shoes?" — the fork prompt was already active and a
        full structured read was sitting in session state, and she answered from nothing. A model
        with no material and a question in front of it does not answer worse; it invents.

        Gated exactly like the rating narrator: flag on, verdict present, and the verdict's photo
        fingerprint matching the frame in hand (#484 Q1), so a read for a previous outfit never
        answers a question about this one. Returns "" when any gate fails — the turn is then exactly
        what it is today. Never raises: a follow-up must not die on a malformed artifact.
        """
        try:
            from prompts.eura_coaching_system import verdict_present
            from prompts.reasoner_advisor import render_followup_context

            from .rating_handlers import _verdict_matches_frame

            if not verdict_present(coaching_ctx):
                return ""
            ctx = coaching_ctx or {}
            frame_hash = self._frame_hash() if hasattr(self, "_frame_hash") else None
            if not _verdict_matches_frame(ctx.get("verdict_frame_hash"), frame_hash):
                logger.info("[REASONER_FOLLOWUP] skipped | reason=verdict_is_for_another_frame")
                return ""
            # (1) SHE ACTUALLY SAID IT. FOLLOW_UP_RULE opens "You ALREADY gave him this read" — on a
            # turn where the rating narrator never voiced one (a misrouted first turn, or a verdict
            # it refused as malformed) that sentence is FALSE, and it tells her to withhold a read
            # she has not given. Keyed on the frame so a read voiced for a previous photo does not
            # license a follow-up about this one.
            voiced_frame = None
            voiced_turn = None
            if getattr(self, "fsm", None) is not None:
                voiced_frame = self.fsm.in_session_state.get("read_voiced_frame")
                voiced_turn = self.fsm.in_session_state.get("read_voiced_turn")
            if not voiced_frame or voiced_frame != frame_hash:
                logger.info("[REASONER_FOLLOWUP] skipped | reason=read_was_never_voiced_for_this_frame")
                # J7 defect 3 — a READY, current, unrefused verdict refused because turn 1 never
                # voiced it. Board #163: "a ready unvoiced read is the best thing to speak, not
                # the thing to suppress." Counted before the gate is changed from voiced to
                # superseded-or-refused, so the change has a before number.
                try:
                    from controller.handlers.rating_handlers import note_fork_race

                    note_fork_race("read_never_voiced_skip")
                except Exception:  # noqa: BLE001 — an instrument must never cost the turn
                    pass
                return ""

            # (2) THIS TURN CONTINUES FROM IT. Before this, the only question asked was "does a
            # verdict exist" — and since frames stopped ageing, that is every general-chat and
            # fashion-question turn for the rest of the session. CD's smoke caught the full
            # structured read landing on "what should I get my brother for his birthday".
            #
            # TWO WAYS IN, and neither is the fixed garment vocabulary the d2 tests warned off
            # (test_d2_followup_verdict.py:109). references_read tests what he SAID against what SHE
            # ASSESSED — this artifact's own garments, plus the axes the reasoner's Mechanic literal
            # judges on. is_anaphoric_followup catches the subject-free replies ("why not?") that no
            # word list can, and is paired with ADJACENCY because "why not?" only means the read when
            # it sits next to it.
            #
            # UNDER-FIRING IS THE CHOSEN FAILURE MODE (board #17, CD's ruling). A missed follow-up
            # returns the turn to its pre-#478 state with GROUNDED SPECIFICS and the coverage hedge
            # still standing against confabulation. An over-fire puts a closure-flavoured instruction
            # at the highest-recency position in the call, competing with 1C.1 and the 5C.1 accessory
            # beat — the Q12 mechanism that once produced 0/10 accessory finishes.
            from controller.coaching_keywords import is_anaphoric_followup, references_read

            said = ctx.get("transcript") or ""
            turn_now = int(ctx.get("session_turn_count") or 0)
            adjacent = voiced_turn is not None and (turn_now - int(voiced_turn)) <= 1
            if not (references_read(said, ctx.get("verdict")) or (adjacent and is_anaphoric_followup(said))):
                logger.info("[REASONER_FOLLOWUP] skipped | reason=turn_does_not_continue_the_read")
                return ""

            # W2 — the act, on the path where four of the six symptoms actually happen.
            # `said` is already in scope two lines up; it was never passed on.
            from controller.coaching_keywords import classify_act, focal_surface, occasion_scope

            from .rating_handlers import _asked_a_question_last_turn

            block = render_followup_context(
                ctx.get("verdict"),
                act=classify_act(said),
                focal=focal_surface(said),
                occasion=occasion_scope(said),
                # getattr, NOT `self.state`. This whole block is wrapped in a broad
                # `except Exception` that returns "" — so an AttributeError here does not
                # degrade the consecutive-question cap, it silently disables the ENTIRE held
                # read injection. Caught by test_d2_followup_verdict, whose controller double
                # carries only the two attributes d2 needs. A missing state must cost the cap
                # and nothing else.
                asked_last_turn=_asked_a_question_last_turn(getattr(self, "state", None)),
            )
            if block:
                logger.info("[REASONER_FOLLOWUP] held read injected into a chat turn")
            return block
        except Exception:
            logger.debug("fork follow-up context skipped", exc_info=True)
            return ""

    async def _handle_general_chat(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: Greetings, thanks, casual conversation"""
        params = params or {}  # tolerate a None params (mirrors _handle_shop_for_item's guard)

        # Second-item / proactive-offer confirmation (board Problem 5 + 6): after Eura offers
        # "want me to find <pending>?", a bare "yeah"/"go for it" lands here (a garment-bearing
        # "yeah find me pants too" routes to shop_for_item directly). One-turn TTL: consume/clear
        # the pending item now regardless — if it's a confirm, fire the stashed search; otherwise
        # the user moved on and we fall through to normal chat. _is_bare_confirm is the SAME
        # predicate the classifier fast-path uses to force this turn here, so the two never
        # diverge (a force-routed confirm is always recognized and never dead-ends).
        _state = getattr(self, "state", None)
        if _state is not None and _state.shop_pending_item and _state.shop_pending_offered:
            pending = _state.shop_pending_item
            _state.shop_pending_item = None
            _state.shop_pending_offered = False
            if _is_bare_confirm(user_input):
                # C1 — A TOTAL BUDGET IS A BASKET, AND THIS IS THE SECOND SEARCH IN IT.
                # `shop_budget_max` is a per-search ceiling and this branch was reading the same
                # session value the first search read, so $400 bought a $185 knit AND a $269
                # boot -- $454 against a number he stated. Allocate before retrieval: the
                # second ceiling is what is LEFT.
                #
                # Restored after the search, always, because the budget is the SESSION's and a
                # later unrelated search must not inherit a basket's remainder.
                _prior_cap = _state.shop_budget_max
                try:
                    from controller.basket_budget import allocate_remaining

                    if _basket_budget_enabled():
                        _left = allocate_remaining(_prior_cap, getattr(_state, "last_shop_products", None))
                        if _left is not None:
                            logger.info(
                                "[C1] basket budget: total=%s spent-so-far leaves=%s for %r",
                                _prior_cap,
                                _left,
                                pending,
                            )
                            _state.shop_budget_max = _left
                except Exception:  # noqa: BLE001 — a budget guard must never cost the search
                    logger.debug("C1: basket allocation skipped", exc_info=True)
                try:
                    return await self._handle_shop_for_item({"item": pending}, pending, context)
                finally:
                    _state.shop_budget_max = _prior_cap

        # Board Problem 7 — purchase facilitation. The classifier force-routed an anaphoric purchase
        # request ("how do I buy it", "where can I get that", "link me that one") here so it does
        # NOT fire a new search for a product already on screen. The commerce_purchase system
        # section (gated on products_shown) carries the shown picks + the hand-off rules; give this
        # a purpose-built user_msg and a touch more room than the 50-token general-chat cap so the
        # retailer + price readback isn't truncated. Deterministic stash fallback if the LLM fails.
        if params.get("product_purchase_intent"):
            from controller.eura_persona import get_system_prompt
            from controller.shop_pick import clarification_line, resolve_shop_pick

            # C2 — WHICH pick. `0ce28fd8` T4 answered "ok, send me the link" with the Stussy at
            # $140 after a T2 deictic ("yeah that one") that resolved to nothing; the Stussy was
            # simply narrated first. Nothing in this branch identified a product -- the stash
            # carries no id and no index, and the deictic was left to the model against a rendered
            # list. So resolve it here, and when it genuinely cannot be resolved, ask once.
            _stash = list(getattr(self.state, "last_shop_products", None) or [])
            _her_last = ""
            for _ex in reversed(getattr(self.state, "conversation_history", None) or []):
                if isinstance(_ex, dict) and _ex.get("mira"):
                    _her_last = str(_ex["mira"])
                    break
            _pick, _ambiguous = resolve_shop_pick(user_input, _stash, her_last_turn=_her_last)
            if _ambiguous and not getattr(self.state, "shop_pick_clarified", False):
                self.state.shop_pick_clarified = True
                return {"response": clarification_line(_stash), "data": None}

            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "general_chat",
                self.modality,
                user_context_block=await asyncio.to_thread(self._get_taste_context_block),
                coaching_context=coaching_ctx,
            )
            user_msg = (
                f'The user just said: "{user_input[:2000]}"\n\n'
                "They want to buy or get a product you JUST showed them — not new options. Follow "
                "the BUYING A PIECE YOU JUST SHOWED rules in your context: point them to the pick "
                "on their screen, read the retailer and rough price from the product list, and do "
                "NOT run a new search. One or two lines.\n\n"
                "Your response:"
            )
            if _pick:
                # NAME THE ROW, do not describe the task. The measured finding of this round is
                # that a constraint handing the model something concrete from the artifact wins
                # and one naming a category loses; "the product they mean" is a category.
                _bits = " · ".join(
                    str(_pick.get(k) or "").strip() for k in ("title", "brand", "source", "price") if _pick.get(k)
                )
                user_msg = user_msg.replace(
                    "Your response:",
                    f"THE PRODUCT THEY MEAN IS THIS ONE, and no other on the list: {_bits}\n\nYour response:",
                )
            try:
                result = await self.persona_llm.analyze_with_text_async(
                    prompt=user_msg,
                    max_tokens=90,
                    temperature=0.7,
                    system_message=system_msg,
                )
                response_text = result.get("response", str(result)) if isinstance(result, dict) else str(result)
                response_text = response_text.strip().strip('"')
            except Exception as e:
                logger.warning(f"LLM failed for purchase facilitation, using stash fallback: {e}")
                response_text = ""
            if not response_text:
                # The resolved row, not products[0] -- the fallback picked positionally too.
                response_text = _purchase_fallback_line([_pick] if _pick else _stash)
            return {"response": response_text, "data": None}

        chat_type = classify_chat_type(user_input)

        # Identity-question fast path: if the user is asking about their own
        # name and we have it in known_facts, answer directly without the LLM
        # round-trip. This prevents "I don't, actually!" when we know the name.
        input_lower = (user_input or "").lower().strip()
        identity_signals = (
            "my name",
            "know me",
            "who i am",
            "remember me",
            "who am i",
        )
        if any(sig in input_lower for sig in identity_signals):
            await self._ensure_tier1_loaded()
            tier1 = getattr(self, "_tier1_memory", None) or {}
            known_facts = tier1.get("known_facts") or {}
            name = known_facts.get("name") or known_facts.get("first_name") or known_facts.get("preferred_name")
            if name:
                return {
                    "response": f"Yeah — you're {name}. What are we working on?",
                    "data": None,
                }
            # Fall through to LLM if we don't have the name — the coaching
            # prompt can still answer gracefully with the rest of known_facts.

        # For simple greetings/thanks/goodbye, use quick hardcoded responses
        # These are so common that LLM would be overkill
        quick_responses = {
            "greeting": "Hey! What are we working on today?",
            "goodbye": "See you! Your closet's not going anywhere.",
        }

        if chat_type in quick_responses:
            return {"response": quick_responses[chat_type], "data": None}

        # For thanks, confirmations, and unknown - use LLM for natural response
        from controller.cd_flags import CD8_CLOSED_TURN_CLOSES as _CD8_CLOSED_TURN_CLOSES
        from controller.cd_flags import cd_on as _cd_on
        from controller.eura_persona import get_system_prompt

        coaching_ctx = await self._build_coaching_context(user_input)
        system_msg = get_system_prompt(
            "general_chat",
            self.modality,
            user_context_block=await asyncio.to_thread(self._get_taste_context_block),
            coaching_context=coaching_ctx,
        )
        # (d2): if she has a held read for the outfit he is wearing, hand it over. A follow-up like
        # "why not?" lands here, and answering it from nothing is where confabulation starts.
        _held_read = self._fork_followup_context(coaching_ctx)
        # CD8 / board #202 — CD6's SECOND HALF, and the line that was undoing the first one.
        #
        # CD6 closed the Pass 2.3 classifier gap: "ok good. that works" now routes here as
        # `general_chat` in 3 of 3. The validation wave then found she re-asks about the jacket
        # anyway in 2 of 3 -- because the instruction below says, in as many words:
        #
        #     "- If they're confirming (yes, ok, sure): acknowledge and ASK WHAT'S NEXT"
        #
        # A closure IS a confirmation by that description, so the handler was being told to
        # re-open the task on exactly the turn CD6 had just routed here to close it. Routing the
        # turn to the right handler and then instructing that handler to re-ask is a fix that
        # cancels itself, which is what the wave measured.
        _closed_cd8 = bool(params.get("closure_signal")) or bool((coaching_ctx or {}).get("user_closed"))
        if _cd_on(_CD8_CLOSED_TURN_CLOSES) and _closed_cd8:
            user_msg = (
                f'The user just said: "{user_input[:2000]}"\n'
                f"{_held_read}\n"
                "HE IS FINISHED. Take him at his word and let him go.\n"
                "- Do NOT ask what's next. Do NOT ask anything at all.\n"
                "- Do NOT restate the outfit, add a piece, or find one more thing to fix.\n"
                "- If you have already sent him off this session, do not send him off again — "
                "acknowledge in a word and stop.\n"
                "- Otherwise: one short, warm send-off — a few WORDS, not a single one. "
                '"Have a good one." / "Enjoy it." / "You\'re set." A bare "Go." is not warm, '
                "it is a dismissal.\n\n"
                "Your response (a few words, no question):"
            )
        else:
            user_msg = (
                f'The user just said: "{user_input[:2000]}"\n'
                f"{_held_read}\n"
                "Respond naturally and briefly (1 sentence max).\n"
                "- If they're asking about themselves (their name, who they are, "
                "what you remember about them): answer from the known_facts block "
                "in your coaching context. Only say you don't know if known_facts "
                "is genuinely empty for that field.\n"
                "- If they're saying thanks: acknowledge warmly\n"
                "- If they're confirming (yes, ok, sure): acknowledge and ask what's next\n"
                "- Otherwise: respond and keep it fashion-related if relevant\n\n"
                "Your response (1 sentence only):"
            )

        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=50,
                temperature=0.7,
                system_message=system_msg,
            )
            # analyze_with_text returns {"response": content} for non-JSON
            if isinstance(result, dict):
                response_text = result.get("response", str(result))
            else:
                response_text = str(result)
            response_text = response_text.strip().strip('"')
        except Exception as e:
            logger.warning(f"LLM failed for general_chat, using fallback: {e}")
            response_text = format_general_chat_response(chat_type)

        # Never return an empty response — ambiguous interjections
        # ("What.", "yeah sure.") sometimes make the LLM return blank.
        if not response_text:
            response_text = format_general_chat_response(chat_type)

        return {"response": response_text, "data": None}

    async def _handle_small_talk(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: Casual conversation, emotional sharing, personal updates"""

        try:
            # Use OpenAI for empathetic, context-aware responses
            from controller.eura_persona import get_system_prompt

            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "small_talk",
                self.modality,
                user_context_block=await asyncio.to_thread(self._get_taste_context_block),
                coaching_context=coaching_ctx,
            )
            user_msg = (
                f'The user just said: "{user_input[:2000]}"\n\n'
                "Respond warmly and empathetically. Keep it brief (1-2 sentences). "
                "If appropriate, gently connect to fashion/style, but prioritize being supportive.\n\n"
                "Your response:"
            )

            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=100,
                temperature=0.7,
                system_message=system_msg,
            )

            response_text = result.get("response", "I hear you. Want to talk style or just hang?")

            return {"response": response_text, "data": None}

        except Exception as e:
            logger.error(f"Small talk handler failed: {e}")
            # Fallback response
            return {"response": "I hear you. Want to talk style or just hang?", "data": None}

    async def _handle_fashion_question(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: General fashion questions, styling advice, fashion knowledge — with closet awareness"""

        try:
            # Skip expensive closet queries for generic fashion questions
            # that don't reference the user's wardrobe
            input_lower = user_input.lower()
            input_words = set(input_lower.split())
            needs_closet = bool(
                input_words & {"my", "mine", "closet", "wardrobe", "own", "outfit", "wear", "wearing"}
            ) or any(
                phrase in input_lower
                for phrase in (
                    "i own",
                    "i bought",
                    "i wear",
                    "my clothes",
                    "my items",
                    "i have",
                    "i got",
                    "pair with",
                    "go with",
                    "match with",
                    "style my",
                    "dress for",
                    "what to wear",
                    "what should i wear",
                )
            )

            # AN ANSWERED OCCASION MAKES THE NEXT TURN PERSONAL, WHATEVER WORDS IT USES.
            #
            # Prod 2026-09-01: "Can you make me an outfit" -> "Where are you headed?" -> "To the
            # dive bar" -> generic category advice, with `Skipping closet context for generic
            # fashion question` logged on the very turn that answered her own question. Six
            # wardrobe items were loaded and five seeded into item state; none of them reached
            # the answer. The test above is lexical on THIS utterance, and "To the dive bar",
            # "Going out" and "This isn't really streetwear anymore" contain none of its tokens.
            #
            # NOT "an occasion exists" — `fsm.occasion` is sticky for the rest of the session, so
            # that alone would load the closet on every fashion question thereafter, including
            # impersonal ones ("is brown with black fine"), adding prompt bulk to every turn and
            # inviting phrasing-discipline violations on questions that are not about him. The
            # conjunction is the point: the occasion has to be RECENT, and the question has to be
            # about him.
            if not needs_closet and _occasion_is_live(getattr(self, "fsm", None)) and _is_self_referential(user_input):
                logger.info("Loading closet context: live occasion + self-referential question")
                needs_closet = True

            # Build closet context for personalized answers
            closet_context = ""
            if not needs_closet:
                logger.info("Skipping closet context for generic fashion question")
            else:
                try:
                    from collections import Counter

                    items = await asyncio.to_thread(get_closet_items, self.user_id)
                    if items:
                        # Category breakdown
                        categories = Counter(item.get("category", "unknown") for item in items)
                        cat_summary = ", ".join(f"{count} {cat}" for cat, count in categories.most_common(6))

                        # Top colors
                        colors = Counter(item.get("color", "").lower() for item in items if item.get("color"))
                        color_summary = ", ".join(color for color, _ in colors.most_common(5))

                        closet_context = f"""
The user's closet has {len(items)} items: {cat_summary}.
Top colors: {color_summary}.
"""
                except Exception as e:
                    logger.warning(f"Could not build closet context for fashion question: {e}")

            # Use OpenAI to answer with closet context
            from controller.eura_persona import get_system_prompt

            # Prepend taste context before closet context so priority frame
            # sits closer to the identity block
            taste_block = await asyncio.to_thread(self._get_taste_context_block)
            combined_context = (taste_block + "\n\n" + closet_context).strip() if taste_block else closet_context
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "fashion_question",
                self.modality,
                user_context_block=combined_context,
                coaching_context=coaching_ctx,
            )
            # (d2): the held read, when there is one for the frame in hand. "what about the shoes?"
            # classifies as a fashion question — and it is exactly the turn that used to invent.
            _held_read = self._fork_followup_context(coaching_ctx)

            # WHAT SHE IS LOOKING AT, when a caller has already read the photo for her.
            #
            # `_shown_subject` is set by `_handle_complementary_search` from ONE cheap vision call
            # ("white and navy USA basketball jersey") so a "what goes with this?" turn can talk
            # about the garment without segmenting it. This handler is otherwise frame-blind: it
            # never touches `current_frame`, and the only other way a photo reaches it is the fork
            # verdict above, which requires a read she has already VOICED.
            #
            # THROUGH params, NOT THROUGH user_input, and that is the whole design. Prepending the
            # phrase to the transcript looked like the smaller change and reaches three places it
            # has no business reaching: the knowledge selector scores `context["transcript"]`
            # keywords (knowledge_selector.py) so injected garment nouns move which entries clear
            # the relevance floor and can flip the coaching moment; `needs_closet` above is a
            # lexical test on this same string, so a subject containing "outfit" or "wearing" loads
            # the closet context this path exists to avoid. `params` was inert here — this handler
            # read neither params nor context — which is what makes it the free seam.
            _shown = str((params or {}).get("_shown_subject") or "").strip()
            _shown_line = f"He is showing you a photo of: {_shown}.\n" if _shown else ""
            if needs_closet:
                user_msg = (
                    f'The user asked: "{user_input[:2000]}"\n'
                    f"{_shown_line}"
                    f"{_held_read}\n"
                    "Provide helpful, accurate fashion advice. Be conversational and concise (2-4 sentences). "
                    "Focus on practical, actionable tips.\n"
                    "When relevant, reference what's actually in their closet \u2014 suggest pairings with items they own, or note gaps they could fill.\n"
                    "Do NOT list their entire closet contents back. Only mention specific items if directly relevant.\n\n"
                    "Your response:"
                )
            else:
                user_msg = (
                    f'The user asked: "{user_input[:2000]}"\n'
                    f"{_shown_line}"
                    f"{_held_read}\n"
                    "Provide helpful, accurate fashion advice. Be conversational and concise (2-4 sentences). "
                    "Focus on practical, actionable tips.\n\n"
                    "Your response:"
                )

            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=250,
                temperature=0.7,
                system_message=system_msg,
            )

            response_text = result.get(
                "response", "Good question \u2014 can you give me a bit more detail so I can be specific?"
            )

            # If Eura proactively offered to shop a gap here, arm the pending-shop slot so a
            # follow-up "yeah" runs a real search instead of dead-ending in chat (Problem 6).
            self._maybe_arm_shop_offer(response_text)
            # A visual reference for the piece she just named. Fire-and-forget in the sense
            # CLAUDE.md means it: None on any failure, and the answer stands either way.
            _cards = await self._maybe_reference_cards(response_text, user_input)
            _data: dict = {"question": user_input}
            if _cards:
                _data["reference_cards"] = _cards
            _data["reference_card_outcomes"] = self._reference_card_outcomes()
            return {"response": response_text, "data": _data}

        except Exception as e:
            logger.error(f"Fashion question handler failed: {e}")
            # Fallback response
            return {
                "response": "Good question \u2014 can you give me a bit more detail so I can be specific?",
                "data": None,
            }

    async def _handle_unclear_request(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: Cannot understand what user wants - ABSOLUTE LAST RESORT.

        Three modes:
        1. Fashion-adjacent requests that missed their first-class route (or
           remain severed): redirect to what Eura can do, not generic
           deflection. Without this, "create me an outfit" gets "I didn't catch
           that" — the product sounds broken.
        2. Off-topic (cookie recipes, math, non-fashion): deflect warmly.
        3. Genuinely unclear (garbled speech, fragments): ask to repeat.
        Users should NEVER hear silence. Always return something.
        """
        input_lower = user_input.lower().strip()

        # Mode 1: Fashion-adjacent severed intents — redirect, don't deflect.
        outfit_create_re = re.compile(
            r"\b(create|make|build|put together)\b.*\b(outfit|look|fit)\b"
            r"|\b(style me|dress me)\b"
            r"|\b(need|i need|help me with|help me put together|put together)\b.*\b(outfit|look|fit)\b"
            r"|\bwhat should i wear\b",
            re.I,
        )
        # Closet management — narrow to phrases that explicitly mention closet/wardrobe
        # OR pair add/remove/delete with closet/wardrobe (not "add to my list" etc.).
        closet_re = re.compile(
            r"\b(my\s+)?(closet|wardrobe)\b"
            r"|\b(add|save)\s+(this|it|that)\s+to\s+(my\s+)?(closet|wardrobe)\b"
            r"|\b(remove|delete|get rid of)\b.*\b(closet|wardrobe)\b"
            r"|\bmost versatile\b|\bbest basics\b|\bmy staples\b",
            re.I,
        )
        schedule_re = re.compile(
            r"\bschedule (this|my|the|it)\b|\bcalendar\b|\bplanned for\b|\bsave (this|it) for\b",
            re.I,
        )

        if outfit_create_re.search(input_lower):
            # COACH IT, don't decline it. This branch used to return one of two canned lines
            # ("Outfit-from-scratch isn't my thing right now"), and that was wrong twice over.
            #
            # It is wrong on capability: she answers these well. The SAME phrasing that lands
            # here also classifies as suggest_improvements on other turns, and when it does the
            # user gets "Wide-leg cargos, a graphic tee, and a chunky sneaker — that's your
            # foundation." Which reply you get is a coin flip on the classifier, so the decline
            # was never protecting a limit — it was making one misclassification unrecoverable.
            #
            # It is wrong on intent too: this handler's own docstring says Mode 1 exists to
            # "redirect to what Eura can do, not generic deflection". Handing the turn to the
            # coaching handler IS that redirect; a canned string was a stand-in for it.
            #
            # Phase 0's severing is untouched. That severed outfit GENERATION — the dormant
            # methods/generation pipeline — and nothing here reaches it. Coaching answers in
            # prose, which is what she was doing on the turns that classified differently.
            import utils.config as cfg

            if getattr(cfg, "EURA_CREATE_OUTFIT_ENABLED", True) and hasattr(self, "_handle_create_outfit"):
                return await self._handle_create_outfit(params, user_input, context)
            return await self._handle_fashion_question(params, user_input, context)

        if closet_re.search(input_lower):
            closet_redirects = [
                "Closet upload isn't a thing for me — just tell me about pieces you have. What's the outfit?",
                "I don't keep an inventory. Talk to me about what you've got and I'll remember the rest.",
            ]
            return {"response": random.choice(closet_redirects), "data": None}

        if schedule_re.search(input_lower):
            return {
                "response": "I don't do calendars yet. What are you getting dressed for today?",
                "data": None,
            }

        # Mode 2: Off-topic deflection.
        off_topic_signals = [
            "recipe",
            "math",
            "code",
            "programming",
            "homework",
            "news",
            "stocks",
            "sports score",
            "translate",
            "calculate",
            "write me a",
        ]
        if any(sig in input_lower for sig in off_topic_signals):
            deflections = [
                "Ha, I'm better with outfits than that. What are you getting dressed for?",
                "That's a bit outside my lane! I'm all about style. What are you wearing today?",
                "I'll leave that to someone else — want to talk outfits instead?",
            ]
            return {"response": random.choice(deflections), "data": None}

        # Mode 3: Not a severed-feature redirect (Mode 1) and not off-topic (Mode 2)
        # — it's a genuine conversational turn the classifier couldn't map
        # ("I disagree", "no offense", "just surprise me"). Route to the coaching LLM
        # with conversation history so Eura responds in context, instead of a canned
        # "say that again" that read as dead air in testing. 2026-05-28, Fix A.
        logger.info("[PIPELINE] stage=reroute | from=unclear | to=general_chat | reason=classifier_fallback")
        return await self._handle_general_chat(params, user_input, context)

    async def _handle_celebrity_style(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: 'dress me like SGA', 'what does Zendaya wear'.

        Calls the research service (Gemini Flash + Google Search grounding)
        to pull the celebrity's current aesthetic, then narrates the answer
        through the coaching prompt so it sounds like Eura — not like a
        search summary.
        """
        from controller.eura_persona import get_system_prompt
        from services.research.research_service import get_celebrity_style

        name = (params or {}).get("celebrity_name") or (params or {}).get("query") or ""
        name = str(name).strip()
        if not name:
            return {
                "response": "Who are we pulling from? Tell me the name and I'll read the vibe.",
                "data": None,
            }

        # Safety guard: if the classifier routed a brand name as a celebrity,
        # reroute to general chat rather than burning a Gemini call + returning
        # "Uniqlo wears a tee with jeans" nonsense.
        _BRAND_NAMES = {
            "uniqlo",
            "uni clo",
            "uni qlo",
            "nike",
            "adidas",
            "new balance",
            "jordan",
            "supreme",
            "stussy",
            "patagonia",
            "arcteryx",
            "arc'teryx",
            "arc teryx",
            "dior",
            "gucci",
            "prada",
            "balenciaga",
            "loewe",
            "miu miu",
            "celine",
            "the row",
            "bottega",
            "bode",
            "aime leon dore",
            "ald",
            "a.l.d.",
            "a l d",
            "noah",
            "kith",
            "cdg",
            "comme des garcons",
            "comme des garçons",
            "issey miyake",
            "carhartt",
            "dickies",
            "levi's",
            "levis",
            "levi",
            "muji",
            "acne",
            "rick owens",
            "j.crew",
            "j crew",
            "jcrew",
            "madewell",
            "everlane",
            "zara",
            "h&m",
            "h and m",
            "cos",
            "reformation",
            "aritzia",
        }
        normalized = re.sub(r"\s+", " ", name.lower()).strip(" .")
        if normalized in _BRAND_NAMES:
            logger.info(f"celebrity_style rerouted — '{name}' is a brand, not a person")
            return await self._handle_general_chat(params, user_input, context)

        research = await get_celebrity_style(name)
        if not isinstance(research, dict) or research.get("error"):
            logger.warning(f"celebrity_style research failed for '{name}': {research}")
            return {
                "response": (
                    f"I couldn't pull much on {name} right now — tell me which looks of theirs "
                    "you're drawn to and I'll work from that."
                ),
                "data": None,
            }

        # Build a compact summary for the LLM to narrate. Skip raw_response /
        # citation noise — only pass fields the coaching prompt can riff on.
        bits = []
        if research.get("aesthetic"):
            bits.append(f"aesthetic: {research['aesthetic']}")
        if research.get("fit"):
            bits.append(f"fit: {research['fit']}")
        key_pieces = research.get("key_pieces") or []
        if key_pieces:
            bits.append(f"signature pieces: {', '.join(str(p) for p in key_pieces[:6])}")
        colors = research.get("colors") or []
        if colors:
            bits.append(f"palette: {', '.join(str(c) for c in colors[:6])}")
        brands = research.get("brands") or []
        if brands:
            bits.append(f"brands: {', '.join(str(b) for b in brands[:6])}")
        if research.get("recent_looks"):
            bits.append(f"recent looks: {research['recent_looks']}")

        if not bits:
            return {
                "response": (
                    f"I pulled on {name} but didn't get enough detail. Tell me which outfit of "
                    "theirs you're thinking of and I'll steer from there."
                ),
                "data": None,
            }

        coaching_ctx = await self._build_coaching_context(user_input)
        system_msg = get_system_prompt(
            "general_chat",
            self.modality,
            user_context_block=await asyncio.to_thread(self._get_taste_context_block),
            coaching_context=coaching_ctx,
        )

        research_summary = "\n".join(f"- {b}" for b in bits)
        user_msg = (
            f"The user asked about dressing like {name}. Research findings:\n{research_summary}\n\n"
            f'User\'s exact phrasing: "{user_input[:400]}"\n\n'
            "Translate this into ONE concrete outfit blueprint the user could copy — "
            "name the pieces (silhouette + color), call out one signature move that "
            "makes it read as them, and end with ONE short question (vibe check, "
            "do they own any of the core pieces, or which of their looks is the anchor). "
            "2-3 sentences. Do NOT list the research fields. Do NOT claim the user owns "
            "specific items. Be specific, not generic."
        )

        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=180,
                temperature=0.7,
                system_message=system_msg,
            )
            if isinstance(result, dict):
                response_text = result.get("response", str(result))
            else:
                response_text = str(result)
            response_text = response_text.strip().strip('"')
        except Exception as e:
            logger.warning(f"celebrity_style narration failed: {e}")
            first_piece = key_pieces[0] if key_pieces else None
            fallback = (
                f"{name}'s vibe is {research.get('aesthetic', 'distinctive')}"
                + (f" — built around {first_piece}" if first_piece else "")
                + ". Which of their looks are you leaning toward?"
            )
            response_text = fallback

        # Celebrity breakdowns name specific pieces ("to get that look, a cropped bomber"),
        # and this handler is not reached by the fashion_question hook above.
        _cards = await self._maybe_reference_cards(response_text, user_input)
        _data: dict = {"research": research}
        if _cards:
            _data["reference_cards"] = _cards
        _data["reference_card_outcomes"] = self._reference_card_outcomes()
        return {"response": response_text, "data": _data}

    async def _handle_weather_check(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: User asks about weather for outfit planning.

        Pulls Tomorrow.io conditions via research_service.get_weather() and narrates
        through Eura's coaching voice. Returns one concrete layer/fabric direction
        plus a short follow-up question about plans.

        Location resolution chain (voice-first, asking is the LAST resort):
          1. params (LLM-extracted)
          2. user_input post-preposition parse ("in <Place>", "at <Place>")
          3. tier1 known_facts (location / city / home_city)
          4. ask
        """
        from controller.eura_persona import get_system_prompt
        from services.research.research_service import get_weather

        location = await self._resolve_weather_location(params, user_input)
        if not location:
            return {
                "response": "Where are you? I'll pull the conditions and read the right layer for you.",
                "data": None,
            }

        research = await get_weather(location)
        if not isinstance(research, dict) or research.get("error"):
            logger.warning(f"weather_check research failed for '{location}': {research}")
            return {
                "response": "Weather isn't loading right now — what's it feel like out there?",
                "data": None,
            }

        coaching_ctx = await self._build_coaching_context(user_input)
        system_msg = get_system_prompt(
            "general_chat",
            self.modality,
            user_context_block=await asyncio.to_thread(self._get_taste_context_block),
            coaching_context=coaching_ctx,
        )

        user_msg = (
            f"The user asked about the weather in {location}. Conditions:\n"
            f"- {research.get('temperature_f', '?')}°F (feels like {research.get('feels_like_f', '?')}°F)\n"
            f"- {research.get('description', 'unknown')}\n"
            f"- {research.get('outfit_context', '')}\n\n"
            f'User\'s exact phrasing: "{user_input[:400]}"\n\n'
            "Translate this into ONE concrete outfit direction — name the layer/fabric "
            "they should target, call out anything to avoid (e.g. light fabric in rain), "
            "and end with ONE short question about their plans. 2–3 sentences."
        )

        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=180,
                temperature=0.7,
                system_message=system_msg,
            )
            if isinstance(result, dict):
                response_text = result.get("response", str(result))
            else:
                response_text = str(result)
            response_text = response_text.strip().strip('"')
        except Exception as e:
            logger.warning(f"weather_check narration failed: {e}")
            outfit_ctx = research.get("outfit_context", "")
            response_text = (
                f"{research.get('description', 'Conditions in')} {location} — {outfit_ctx}. "
                "What are you getting dressed for?"
            )

        return {"response": response_text, "data": {"weather": research, "location": location}}

    # Words that look like locations after a preposition but aren't.
    # Voice STT regularly emits "is it cold outside" / "for today" — feeding
    # these to Tomorrow.io returns garbage. Treat as "no location".
    _WEATHER_LOC_STOPWORDS = {
        "outside",
        "out",
        "today",
        "tomorrow",
        "tonight",
        "now",
        "later",
        "here",
        "home",
        "work",
        "all",
        "him",
        "her",
        "me",
        "us",
        "them",
        "real",
        "sure",
        "now",
        "real",
    }

    async def _resolve_weather_location(self, params: dict, user_input: str) -> str:
        """Best-effort location resolution. Returns empty string if all paths fail.

        Order: params → input parse → known_facts → empty (caller asks).
        Only `params.get("location")` is consulted from the LLM-extracted dict;
        `params.get("weather")` is the weather *descriptor* (rainy/cold) per the
        classifier prompt and would feed garbage to Tomorrow.io if used as a
        location.
        """
        candidate = (params.get("location") or "").strip()
        if candidate and candidate.lower() not in self._WEATHER_LOC_STOPWORDS:
            return candidate

        # Match prepositions case-insensitively (voice STT often lowercase).
        # Capture up to 3 words; reject pure stopword matches downstream.
        m = re.search(
            r"\b(?:in|at|for)\s+([a-zA-Z][a-zA-Z\-']*(?:\s+[a-zA-Z][a-zA-Z\-']*){0,2})\b",
            user_input,
            re.IGNORECASE,
        )
        if m:
            captured = m.group(1).strip()
            # Reject if every captured word is a stopword (e.g. "for today").
            words = captured.lower().split()
            if words and not all(w in self._WEATHER_LOC_STOPWORDS for w in words):
                return captured

        await self._ensure_tier1_loaded()
        tier1 = getattr(self, "_tier1_memory", None) or {}
        known_facts = tier1.get("known_facts") or {}
        for key in ("location", "city", "home_city"):
            val = known_facts.get(key)
            if val:
                return str(val).strip()

        return ""

    async def _handle_venue_dress_code(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: 'what should I wear to Carbone', 'dress code at Zuma Miami'.

        Calls the research service for the specific venue, then narrates
        through the coaching prompt. Same pattern as celebrity_style.
        """
        from controller.eura_persona import get_system_prompt
        from services.research.research_service import get_venue_dress_code
        from utils.config import EURA_VENUE_RESEARCH_ENABLED  # call-time read (test-monkeypatchable)

        venue = (params or {}).get("venue_name") or (params or {}).get("venue") or ""
        venue = str(venue).strip()
        if not venue:
            return {
                "response": "Which spot? Give me the name and I'll pull the dress code.",
                "data": None,
            }

        # Venue-research flag (default OFF for TestFlight — see EURA_VENUE_RESEARCH_ENABLED
        # in utils/config.py for the full rationale). OFF skips the ~3.9s Gemini grounded
        # call entirely (no latency, no confab surface). The empty research below is the
        # exact shape the #204 trust gate produces on discard: it's a no-op through the
        # error/unknown/trust gates and lands at normal narration, so Haiku answers famous
        # venues from training and hedges/answers-generically on unknowns. ON restores the
        # safe-gated path (#204 + afea64b). Refs: #201, #202, #203, #204.
        # A VENUE CATEGORY IS NOT A VENUE (prod 2026-09-01). "To the dive bar" ran the full Gemini
        # grounded search, came back ungrounded, and had its result discarded at the trust gate
        # below — 8.8s for an answer the coaching model then produced from training anyway. There
        # is no published dress code for a category, so the research can only ever fail, and the
        # discard path is the one it always takes.
        #
        # GATED ON RESOLUTION CONFIDENCE, NOT ON CAPITALISATION. The obvious test is "does this
        # read as a proper noun", and it does not survive contact with the transport: Hume's STT
        # capitalises unreliably in both directions, so "The Dive Bar" and "dive bar" are a coin
        # flip for the same utterance and a case test would gate on transport noise. `_names_an
        # _establishment` asks whether the string resolves to a SPECIFIC place instead.
        if EURA_VENUE_RESEARCH_ENABLED and _names_an_establishment(venue):
            research = await get_venue_dress_code(venue)
        else:
            if EURA_VENUE_RESEARCH_ENABLED:
                logger.info(
                    "venue_dress_code: %r reads as a venue CATEGORY, not an establishment — "
                    "skipping research, deferring to the coaching model",
                    venue,
                )
            research = {"dress_code_level": "", "required": [], "prohibited": [], "notes": "", "venue": venue}
        if not isinstance(research, dict) or research.get("error"):
            logger.warning(f"venue_dress_code research failed for '{venue}': {research}")
            return {
                "response": (
                    f"I couldn't pull the dress code for {venue} right now. Do you know the "
                    "vibe — smart casual, cocktail, something stricter?"
                ),
                "data": None,
            }

        # #203: honor Gemini's own not-found / unknown signal FIRST — before the
        # trust gate's grounding-discard overwrites it. When Gemini reports it
        # couldn't find the venue (an explicit "unknown" dress_code_level, or a
        # "not found" / "no information" note), that's a reliable hedge signal:
        # gibberish and nonexistent venues hit it ~3/4 of the time. Route to the
        # deterministic hedge instead of discarding to empty and letting the
        # coaching model improvise a dress code from the name's phonetics (the
        # residual confab the trust gate alone didn't catch). Famous real venues
        # don't trip this — Gemini returns a real level, not a not-found note.
        _venue_notes = str(research.get("notes") or "").lower()
        if (
            research.get("dress_code_level") == "unknown"
            or "not found" in _venue_notes
            or "no information" in _venue_notes
            or "could not find" in _venue_notes
            or "couldn't find" in _venue_notes
        ):
            logger.info(f"venue_dress_code: Gemini reported not-found/unknown for '{venue}' — hedging")
            return {
                "response": (
                    f"I couldn't find a published dress code for {venue}. What do you know "
                    "about it — bar, restaurant, club? I'll steer from there."
                ),
                "data": {"research": research},
            }

        # Trust gate (#201): if the (non-not-found) result isn't actually backed by
        # retrieved web sources (grounding_supports/chunks empty), it may be a
        # confabulation — Gemini hallucinates a plausible dress code for venues
        # it can't find. Discard it and fall back to the coaching model's own
        # behavior, which answers known venues from training (validated by the
        # research ON/OFF A/B). The empty shape here is identical to that A/B's
        # research-off state. JSON-decode/exception paths lack _grounded → also
        # fall back. Famous venues are unaffected: Haiku answers them from training.
        if not research.get("_grounded"):
            logger.info(f"venue_dress_code ungrounded for '{venue}' — discarding research, deferring to coaching model")
            research = {"dress_code_level": "", "required": [], "prohibited": [], "notes": "", "venue": venue}

        bits = [f"dress code level: {research.get('dress_code_level')}"]
        required = research.get("required") or []
        if required:
            bits.append(f"required: {', '.join(str(r) for r in required[:6])}")
        prohibited = research.get("prohibited") or []
        if prohibited:
            bits.append(f"prohibited: {', '.join(str(p) for p in prohibited[:6])}")
        if research.get("notes"):
            bits.append(f"notes: {research['notes']}")

        coaching_ctx = await self._build_coaching_context(user_input)
        system_msg = get_system_prompt(
            "general_chat",
            self.modality,
            user_context_block=await asyncio.to_thread(self._get_taste_context_block),
            coaching_context=coaching_ctx,
        )

        research_summary = "\n".join(f"- {b}" for b in bits)
        user_msg = (
            f"The user asked about the dress code for {venue}. Research findings:\n{research_summary}\n\n"
            f'User\'s exact phrasing: "{user_input[:400]}"\n\n'
            "Translate this into a concrete outfit direction — name the pieces the user "
            "should target, call out anything to avoid, and end with ONE short question "
            "about what they're working with. 2-3 sentences. Do NOT list raw fields. "
            "Do NOT claim the user owns specific items."
        )

        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=180,
                temperature=0.7,
                system_message=system_msg,
            )
            if isinstance(result, dict):
                response_text = result.get("response", str(result))
            else:
                response_text = str(result)
            response_text = response_text.strip().strip('"')
        except Exception as e:
            logger.warning(f"venue_dress_code narration failed: {e}")
            level = research.get("dress_code_level", "smart casual")
            response_text = f"{venue} reads {level}. What do you already have that could anchor this?"

        # Prod log 18:11:58 — "A dive bar" answered with jeans, cargos, tee, flannel, sneakers and
        # boots, and carded none of them because this handler had no hook.
        _cards = await self._maybe_reference_cards(response_text, user_input)
        _data: dict = {"research": research}
        if _cards:
            _data["reference_cards"] = _cards
        _data["reference_card_outcomes"] = self._reference_card_outcomes()
        return {"response": response_text, "data": _data}

    def _maybe_arm_shop_offer(self, response_text: str) -> None:
        """If a coaching reply ends in a proactive shop offer ("...want me to find some?"),
        arm the shop_pending_* slot so the bare-confirm intercept in _handle_general_chat
        fires a real search on the next "yeah" (board Problem 6). Called at the return of the
        coaching handlers that can surface an offer (suggest_improvements / fashion_question).

        No-op unless commerce is on, the reply actually contains an offer, and a garment noun
        is extractable — a "yeah" must never route into an empty query. Only writes the flags;
        consumption/clearing (one-turn TTL) stays in _handle_general_chat.
        """
        # NO FLAG CHECK (board #126). Commerce is always on, so arming a pending offer is
        # unconditional; the guards below are about whether there is anything to arm.
        state = getattr(self, "state", None)
        if state is None or getattr(state, "shop_pending_offered", False):
            return  # already armed this turn (explicit shop path) — never double-arm
        if not response_text or not _OFFER_RE.search(response_text):
            return
        phrase = _extract_offered_garment(response_text)
        if not phrase:
            return  # no garment -> do NOT arm; a "yeah" must never hit an empty query
        state.shop_pending_item = phrase
        state.shop_pending_offered = True

    async def _maybe_reference_cards(
        self, response_text: str, user_input: str, *, deferred: bool = False, visual_mode: str = "reference"
    ) -> list[dict]:
        """Visual reference cards for the pieces Eura just NAMED, head-to-toe. Never raises.

        Called at the return of the coaching handlers that recommend a specific garment. The
        card is image + item name only — comprehension, not commerce (services/mart/
        reference_card.py owns the gate and the contract).

        Deliberately does NOT go through `_maybe_arm_shop_offer`, and does not touch it. That
        function's offer-verb requirement is what stops `shop_pending_*` arming on any garment
        Eura happens to name — relax it and the user's next bare "yeah" fires a paid search he
        never asked for. Cards and shop offers are separate decisions on purpose.

        Extraction is `reference_card.extract_garments`, not `_extract_offered_garment`: that one
        returns a single noun because it arms a single search, and an outfit reply names three or
        four pieces.

        Returns [] on every failure path. A card must never cost the answer.

        ON VOICE THIS RETURNS [] AND SCHEDULES INSTEAD (`deferred=False`, the normal call).
        Measured in prod 2026-09-05, an "old money outfit" turn: the lookups below cost 2.03s
        of a 6.35s handler, and the whole 6.35s sat in front of the first word Hume was given
        to speak. Hume discards a response it is still waiting for when the user's final
        transcript lands, so those two seconds were the difference between an answer and dead
        air on a turn whose cards arrived fine.

        THE WAITING WAS ALWAYS POINTLESS. The strip does not travel with her words — it goes to
        the phone as its own `reference_card` frame over the sidecar socket, and the phone
        renders whatever arrives whenever it arrives (`useEuraSidecar.ts`, no turn coupling).
        So the resolve moves behind the response and the strip lands a beat into her sentence
        instead of just before it. This is the "visual artifacts are fire-and-forget — never
        block voice on card rendering" rule in CLAUDE.md, finally true on this path.

        TEXT IS UNCHANGED and must stay that way: there the cards ride home in the same HTTP
        response (`api/routes/conversation.py` attaches `data["reference_cards"]`), so there is
        no second channel to defer to and nothing to gain by trying.

        `deferred=True` is the scheduled run calling back in — see
        `MiraController._schedule_reference_cards`, which is the only caller that passes it.

        DEFERRAL REQUIRES A PHONE TO DEFER TO, and that is the whole condition — not the modality
        alone. `_card_deliver` is injected by `api/routes/hume._new_controller` and by nothing
        else, so prod voice defers and the harness, the sims, `evals/` and `eura_mcp` (all of
        which build a `modality="voice"` controller with no handset) keep resolving inline and
        keep returning the strip in `data["reference_cards"]`, which is the only place their
        card assertions can read it from. Same posture `shop_transport` takes on a None sender:
        no phone attached is not an error, it is the other door.

        The cost of that split is honest and worth naming: a harness run does NOT reproduce
        prod's turn latency on a carding turn, because it is still paying for the lookups inline.
        Injecting a `_card_deliver` on a pool controller is what buys the prod shape back.
        """
        if not deferred and getattr(self, "modality", "text") == "voice" and getattr(self, "_card_deliver", None):
            from services.mart.reference_card import begin_card_turn, cards_outrank_shop

            # The outcome record for this turn is honestly empty — nothing was decided here — and
            # `begin_card_turn` is what keeps `_reference_card_outcomes()` from reporting whatever
            # a previous turn left in this context.
            begin_card_turn()
            # Remember the USER's text, not hers: the deferred run re-reads the final response
            # after the rewrite chain, and that is strictly better than what this call could
            # have offered — the gates get the words the user will actually hear, which is what
            # `reconcile_cards` was invented to approximate after the fact.
            #
            # AND THE RULING THAT CARDS WIN, read NOW. `cards_outrank_shop_offer()` is a context
            # manager scoped to the handler call (`_handle_complementary` wraps
            # `_handle_fashion_question` in it), so by the time the deferred run starts it has
            # been reset — and the armed-shop-offer gate would blank the strip on exactly the
            # "what goes with this?" turn Marcus ruled it must not (2026-09-02). Carried as a
            # value and re-established inside the task; see `_schedule_reference_cards`.
            self._deferred_card_input = {"user_input": user_input, "cards_win": cards_outrank_shop()}
            return []
        try:
            from services.mart.reference_card import recent_user_text, resolve_reference_cards

            from services.mart.reference_card import (
                Outcome,
                begin_card_turn,
                cards_outrank_shop,
                note_suppressed,
            )

            # Start this turn's outcome record before any gate below can decline into it. The
            # resolver resets it too, but the gates that return early never reach the resolver.
            begin_card_turn()

            # THE CALLER MAY HAVE RULED THAT CARDS WIN ON THIS TURN. Read once, applied to the two
            # gates below that would otherwise blank the strip on exactly the turn that needs it.
            # See `reference_card._CARDS_OUTRANK_SHOP` for who sets it and why it is a ContextVar.
            _cards_win = cards_outrank_shop()

            state = getattr(self, "state", None)
            if state is not None and getattr(state, "shop_pending_offered", False) and not _cards_win:
                # a shop turn owns the card surface this turn — never compete
                note_suppressed(Outcome.SHOP_OWNS_SURFACE)
                return []
            # F10(a) — NO CARDS WHEN THE LOOK FORBIDS CLAIMS.
            #
            # Run 1 carded `shoes`, illustrated with a shoe tree, during a repair solicitation
            # with no garment in play. The noun came from HER OWN QUESTION — "Top, bottom,
            # shoes" — and `_is_interrogative` could not see it, because that gate reads the
            # whole response and the list sits inside a repair.
            #
            # W1 already knows the answer: on a look that may not be claimed about there is no
            # garment in play by definition, whatever nouns the sentence contains. Reusing that
            # state rather than adding a fourth private notion of "no garment in play" — the
            # first three drifted, which is the whole argument of the durability detector.
            if state is not None:
                from controller.look_state import may_claim_outfit

                _ls = getattr(state, "look_state", None)
                if _ls is not None and not may_claim_outfit(_ls):
                    logger.info("[REFCARD] suppressed | reason=look_state=%s", _ls)
                    note_suppressed(Outcome.LOOK_FORBIDS_CLAIMS, str(_ls))
                    return []
            # C9 (Phase E, ruled by Marcus 2026-08-29) — NO STOCK CARD WHILE HIS OWN PHOTO IS
            # THE PRIMARY VISUAL.
            #
            # Codex's framing, and it is right: a stock illustration competes with the most
            # relevant image already on the screen. She is talking about the fit he just showed
            # her; a catalogue photo of a similar jacket is a worse picture of his jacket.
            #
            # BOTH HASHES PRESENT AND EQUAL, written out here rather than borrowed. The first
            # version of this called `rating_handlers._verdict_matches_frame`, which FAILS OPEN
            # -- it returns True when either side is unknown, deliberately, so an unstamped
            # harness verdict does not silently switch that path to prod. Correct there and
            # exactly inverted here: "no fingerprint" would have meant "his photo is on screen"
            # on every turn of every text conversation, and this gate would have suppressed
            # every card in the product rather than the ones on photo turns. Nine card tests
            # failed and that is the only reason it is not in this commit.
            #
            # A guard that cannot decline to fire has retired the rule beside it. Same family as
            # the J7 fix in A2, found the same way, one wave earlier.
            #
            # EXEMPT A SHOP RECOMMENDATION (Marcus, ruling 1, 2026-08-30). The
            # re-examination flagged at the wave-0 boundary arrived one wave early, off CD's
            # question about which channel the wave-3 products came through.
            #
            # Same logic as the condition 9 narrowing that produced this gate in the first
            # place: a card that REINFORCES A RECOMMENDATION is the feature working. A shopping
            # answer over a product photo is a recommendation reinforced by a card, and
            # suppressing it is the defect rather than the fix. The gate stays for the case it
            # was ruled for -- she is coaching the fit he is wearing and a catalogue photo is a
            # worse picture of his own jacket.
            #
            # Keyed on products in play rather than on the intent, because the turn that most
            # needs the exemption is the FOLLOW-UP -- "does anyone have it under two hundred"
            # classifies as fashion_question and is still about the five products she just
            # returned. `last_shop_products` is wiped at the start of every shop turn, so it
            # means THIS conversation's live recommendation and not a stale one.
            # NARROWED TO ONE GARMENT (2026-09-02), rather than exempted per turn. A first cut let
            # `_cards_win` skip this gate the way it skips the shop-offer one above — which would
            # have let a "what goes with this?" turn card a catalogue copy of the very jersey he is
            # holding up, re-opening the case the rule was ruled for in order to fix a case it was
            # never about. `_cards_win` is deliberately NOT read here: the per-garment check below
            # is strictly better, because it declines that one piece on EVERY path instead of
            # trading the whole rule for the whole strip.
            _shop_recommendation = bool(getattr(state, "last_shop_products", None))
            _shown_in_photo: str | None = None
            if state is not None and not _shop_recommendation:
                try:
                    _vh = getattr(state, "get_verdict_frame_hash", lambda: None)()
                    _fh = self._frame_hash() if hasattr(self, "_frame_hash") else None
                    if _vh and _fh and _vh == _fh:
                        # HIS PHOTO IS ON SCREEN. What that forbids is a catalogue picture of the
                        # piece he is holding — not a picture of the trousers she just told him to
                        # pair with it. When we know WHAT is in the photo, hand it to the resolver
                        # and let it decline that one garment (see `_is_the_photographed_garment`).
                        # getattr with a None-returning default, NOT a direct call. A state
                        # object without this accessor (an older session, a probe built from a
                        # SimpleNamespace) would raise into the broad `except` below and skip the
                        # gate ENTIRELY — turning a narrowing into a silent repeal, which is worse
                        # than either behaviour on purpose. Missing accessor reads as "unknown
                        # photo contents", which is the blackout.
                        _get_subject = getattr(state, "get_frame_subject", None)
                        _shown_in_photo = _get_subject(_fh) if callable(_get_subject) else None
                        if not _shown_in_photo:
                            # WE DO NOT KNOW WHAT HE IS HOLDING, so we cannot tell whether a card
                            # competes with it. Fall back to the original blackout: suppressing is
                            # the conservative direction for a rule being narrowed, and this is the
                            # behaviour every turn had before the narrowing.
                            logger.info("[REFCARD] suppressed | reason=user_photo_is_primary_visual")
                            note_suppressed(Outcome.USER_PHOTO_PRIMARY)
                            return []
                        logger.info("[REFCARD] photo=%s | carding complements only", _shown_in_photo)
                except Exception:  # noqa: BLE001 — a card gate must never cost the answer
                    logger.debug("[REFCARD] photo-primary check failed", exc_info=True)
            # Read the gender already in memory; never trigger a tier-1 load for a card.
            kf = (getattr(self, "_tier1_memory", None) or {}).get("known_facts") or {}
            gender = normalize_gender(kf.get("clothing_gender")) or "men"
            cards = await resolve_reference_cards(
                response_text,
                recent_user_text(user_input, getattr(state, "conversation_history", None)),
                gender=gender,
                recent_card_images=getattr(state, "recent_card_images", None),
                # A4 (W1.5) — THE VERIFIED REGISTER. A card is a buy-link, so a garment he
                # already has must not get one: `exploration` T4 carded the denim jacket in
                # his own closet. `owns` is the flat verified list from `state_summary`; the
                # HEDGED and UNSPOKEN registers are deliberately NOT passed, because a heard
                # item at 0.6 confidence is not something we should refuse to show him.
                owned_items=self._verified_owned_items(),
                # The garment in his photo, when there is one and we know it — the resolver
                # declines a card for THAT piece and keeps the rest of the strip.
                shown_in_photo=_shown_in_photo,
                visual_mode=visual_mode,
            )
            # REMEMBER WHAT HE SAW. Written here rather than inside the resolver because the
            # resolver is a pure function of one reply and the memory is a property of the
            # session — the same split `last_shop_products` uses. Only carding turns push an
            # entry, so the window counts turns that showed something rather than turns that
            # happened, which is what "the same picture three turns running" actually means.
            # GUARDED ON THE PICTURES, NOT ON THE CARDS. `cards` being truthy does not mean any
            # of them carries an image, and an entry with no images burns one of the three
            # window slots while suppressing nothing — so a genuine picture ages out a turn
            # early. `_lookup` rejects an imageless row today, which is what keeps this
            # unreachable in production and is exactly why it would not have been noticed.
            shown = [str(c.get("image_url") or "").strip() for c in (cards or []) if isinstance(c, dict)]
            shown = [u for u in shown if u]
            # F10(b) — the GARMENT identity beside the image URL, so the repeat suppressor and
            # the novelty check agree about what "the same card" means. Two lookups of one
            # garment can return different pictures, and a URL-keyed memory re-cards on that.
            from services.mart.reference_card import _IDENTITY_PREFIX, card_identity

            shown += [
                f"{_IDENTITY_PREFIX}{ident}"
                for ident in {
                    card_identity(str(c.get("item_name") or "")) for c in (cards or []) if isinstance(c, dict)
                }
                if ident
            ]
            if shown and state is not None:
                from services.mart.reference_card import CARD_MEMORY_TURNS

                state.recent_card_images = [
                    *(getattr(state, "recent_card_images", None) or []),
                    shown,
                ][-CARD_MEMORY_TURNS:]
            # C2 — THE PHRASES, for the deictic that points at what is on screen. Written beside
            # the image memory because this is the one place that knows what was carded, and
            # written ONLY when something carded: an empty strip leaves the previous referent
            # standing, since a coaching turn with no illustration does not mean the last one
            # stopped being the thing he is pointing at.
            _phrases = [
                str(c.get("item_name") or "").strip()
                for c in (cards or [])
                if isinstance(c, dict) and str(c.get("item_name") or "").strip()
            ]
            if _phrases and state is not None:
                state.last_carded_phrases = _phrases
            return cards
        except Exception as e:
            logger.warning(f"reference cards skipped (non-fatal): {e}")
            return []

    @staticmethod
    def _reference_card_outcomes() -> list[dict]:
        """Why this turn's visual channel is as full or as empty as it is. Never raises.

        Attached to `data` on EVERY carding turn including the ones that carded nothing, which
        is the whole point: an empty strip means "no honest illustration exists", a suppressed
        one means "a gate declined", and a missing key means the turn never ran the gate at all.
        Those three were one indistinguishable silence before this.
        """
        try:
            from services.mart.reference_card import card_outcomes

            return card_outcomes()
        except Exception:
            return []

    def _verified_owned_items(self) -> list:
        """The VERIFIED register — garments he actually has. Never raises.

        A4's card gate reads this. My first version took it from
        `state.conversation_state["summary"]["owns"]`, which is a TRANSCRIPT field and NOT an
        attribute of `SessionState` at all, so it resolved to None on almost every turn and the
        gate was inert. It fired exactly once in the validation wave and looked like it worked,
        which is the kind of intermittent pass that is worse than a clean failure.

        `state_summary(self._item_states())` is the call `mira_controller` already makes and the
        one the harness renders its STATE line from.

        `owns` ONLY. `owns_hedged` and `owns_unspoken` are deliberately excluded: refusing to
        show a man a jacket because we half-heard him mention one at 0.6 confidence is worse
        than the defect being fixed.
        """
        try:
            from controller import item_state as _items

            return list(_items.state_summary(self._item_states()).get("owns") or [])
        except Exception:  # noqa: BLE001 — a card gate must never cost the turn
            logger.debug("A4: verified owned items unavailable", exc_info=True)
            return []

    def _query_from_held_read(self) -> str:
        """The garment she is LOOKING AT, as a search query, or "" when there is none.

        A1/A11 (Phase E). A0 fired five shopping-camera packs and the shop handler asked the
        user to name the piece on three of them, while a successful read of that piece sat in
        session state:

            he : where can i get this      [product page screenshot, reasoner ran 9058ms]
            her: What are you hunting for? Name the piece and I'll pull some options.

        `_handle_shop_for_item` was frame-blind by construction -- no `current_frame`, no
        `latest_verdict`, no path at all from what OBSERVATION saw into the search query. That
        is the fourth mechanism A0 pre-registered and the only one of the four that reproduced.

        BOTH HASHES PRESENT AND EQUAL, not `_verdict_matches_frame`, which fails open. Same
        correction as the C9 card gate one commit earlier: on a text turn both hashes are None,
        and a fail-open predicate would let a verdict from any earlier photo drive a live
        product search. A stale read spending money is worse than a deflection.

        Descriptions, not roles -- "grey pocket tee" is a query and "top" is not. Capped at two
        because a search query is not an outfit, and the second garment is usually the context
        rather than the subject. Never raises: a broken read must cost the enrichment and not
        the turn.
        """
        try:
            state = getattr(self, "state", None)
            if state is None:
                return ""
            verdict_hash = getattr(state, "get_verdict_frame_hash", lambda: None)()
            frame_hash = self._frame_hash() if hasattr(self, "_frame_hash") else None
            if not (verdict_hash and frame_hash and verdict_hash == frame_hash):
                return ""
            verdict = getattr(state, "get_verdict", lambda: None)()
            per = verdict.get("perception") if isinstance(verdict, dict) else None
            garments = per.get("garments") if isinstance(per, dict) else None
            if not isinstance(garments, list):
                return ""
            described = [
                str(g.get("description") or "").strip()
                for g in garments
                if isinstance(g, dict) and str(g.get("description") or "").strip()
            ]
            return " ".join(described[:2]).strip()
        except Exception:  # noqa: BLE001 — a read must never cost the turn
            logger.debug("shop_for_item: held-read query unavailable", exc_info=True)
            return ""

    async def _plan_shop_search(self, user_input: str, current_query: str, handler_started_at: float):
        """Run the search planner with this turn's context. None on any failure — never raises.

        Voice gets 1.3s and text 2.0s, and only asks that carry context pay either. Both are clipped so the
        planner can never eat the time the search and its reveal need inside the handler budget.
        Inputs are text only (profile facts, weather, occasion, recent turns, taste anchor) — no
        brand affinities, so a liked brand cannot enter a query the user did not name.
        """
        try:
            from controller.mira_controller import _HANDLER_TIMEOUTS
            from services.mart import query_planner

            state = self.state
            _fresh = _shop_context_is_fresh(state)
            _reason = query_planner.planning_reason(
                user_input, current_query, has_prior=bool(_fresh and getattr(state, "last_shop_query", None))
            )
            if not _reason:
                # A plain ask ("navy blazer", "patagonia fleece"): the rules query already says it,
                # and voice would pay ~0.8s for nothing.
                logger.info("[PIPELINE] stage=shop_plan skipped=plain_ask query=%r", current_query)
                return None

            # Voice 1.3s: the reused-client p90 on the box. 0.8s sat below the ~1.0s median, so voice
            # could almost never get a plan. Only the gated (context-carrying) asks pay it.
            timeout = 1.3 if getattr(self, "modality", "text") != "text" else 2.0
            budget = float(_HANDLER_TIMEOUTS.get("shop_for_item", 25))
            remaining = budget - (time.monotonic() - handler_started_at)
            timeout = min(timeout, max(0.0, remaining - 15.0))
            if timeout < 0.2:
                logger.info("[PIPELINE] stage=shop_plan skipped=no_budget remaining_s=%.1f", remaining)
                return None

            known: dict = {}
            try:
                await self._ensure_tier1_loaded()
                known = (getattr(self, "_tier1_memory", None) or {}).get("known_facts") or {}
            except Exception:  # noqa: BLE001
                pass
            taste_anchor = ""
            try:
                ti = self.db.get_taste_identity(self.user_id)
                if isinstance(ti, dict):
                    taste_anchor = str(ti.get("synthesized_anchor") or "").strip()
            except Exception:  # noqa: BLE001
                pass
            ctx = getattr(state, "context", None) or {}
            fsm = getattr(self, "fsm", None)
            occasion = ""
            try:
                if fsm is not None and _occasion_is_live(fsm):
                    occasion = str(getattr(fsm, "occasion", "") or "")
            except Exception:  # noqa: BLE001
                pass
            prior_queries: list[str] = []
            if _fresh:
                prior_queries = list(getattr(state, "last_shop_queries", None) or []) or (
                    [state.last_shop_query] if getattr(state, "last_shop_query", None) else []
                )
            seen = [
                str(p.get("title") or "")
                for p in (getattr(state, "last_shop_products", None) or [])
                if isinstance(p, dict)
            ]
            return await query_planner.plan_shop_search(
                user_input,
                timeout=timeout,
                current_query=current_query,
                prior_queries=prior_queries,
                seen_titles=seen,
                history=list(getattr(state, "conversation_history", None) or [])[-4:],
                gender=normalize_gender(known.get("clothing_gender")) or "men",
                age=known.get("age"),
                location=str(known.get("location") or ""),
                weather=str(ctx.get("weather") or ""),
                season=str(ctx.get("calendar_season") or ""),
                occasion=occasion,
                taste_anchor=taste_anchor,
            )
        except Exception:  # noqa: BLE001 — the rules-based query still searches
            logger.warning("shop_for_item: search planner failed", exc_info=True)
            return None

    async def _handle_shop_for_item(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: 'find me a navy field jacket', 'where can I get chelsea boots under
        $300', 'recommend me a crewneck'.

        Runs a LIVE product search through the calibrated Mart engine
        (services/mart/recommend.py -> brand_gate_filtered): vouched (on-taste),
        gender-correct, in-budget. Narrates 2-3 picks in Eura's voice and returns the
        products in `data.products` (title/brand/price/source/image_url).

        UNGATED (Marcus, board #126). There is no scenario where shopping is off, so there is
        no deflection arm and no capability disclaimer: the search runs. A degraded Shopify is a
        runtime error at the API layer, not a product state. The products ride in `data` (cards); the live
        CLM streams `response` — Eura's narration IS spoken — and ignores `data` (no card
        surface yet). The eura_mcp harness reads `data.products` to render on demand.
        """
        from utils.config import EURA_SHOP_ASYNC  # call-time read (build-loop monkeypatchable)

        # The dispatcher's clock (`_HANDLER_TIMEOUTS["shop_for_item"]`) started here. Every text-door
        # deadline below is measured from this stamp, so work added above the peek cannot push a
        # reveal past the kill.
        _handler_started_at = time.monotonic()

        # J6 (2026-08-24), AND IT OUTLIVES THE FLAG THAT USED TO CONTAIN IT.
        #
        # This check sat INSIDE `if not EURA_SHOP_ENABLED`, so deleting the deflection arm
        # wholesale — which is what board #126 asks for — would have deleted it too, and
        # "do I need to buy a pair?" would start running a product search.
        #
        # It was never about the flag. Run 53b7ecf1 T4: he asks "i don't own oxfords or derbies —
        # would i need to buy a pair?" A sufficiency question is an OWNERSHIP-AND-SUFFICIENCY
        # question, not a product-search request, and `_handle_general_chat` answers it from the
        # item state and the occasion already in context. That is the right answer with commerce
        # ON and with it OFF; the flag was just where the branch happened to live.
        #
        # Hoisted rather than dropped, and called out on the board as a deliberate deviation.
        if _is_sufficiency_question(user_input):
            logger.info("[SHOP] sufficiency question — answering from state, not a product search")
            return await self._handle_general_chat(params, user_input, context)

        # Reset the empty-search flag (board commerce P2/P3) at the START of every shop
        # turn so each turn gets its own clean state — a non-empty turn following an empty
        # one must not inherit True. Set True only at the empty determination sites below
        # (sync `not products` branch) and in the async path (_narrate_pending_shop).
        self.state.shop_search_empty = False
        # Same fire-time reset for the miss report and the brand verdict. A stale miss would make
        # her open THIS turn apologising for the PREVIOUS search.
        self.state.shop_result_misses = {}
        self.state.shop_result_unverified = {}
        self.state.shop_brand_unreachable = None
        self.state.shop_plan_interpretation = ""
        # Board id 8 P5 — we are searching, so nothing is awaiting an answer any more.
        self.state.shop_awaiting_item = False
        # Board Problem 7 — FIRE-TIME clear of the shown-products stash. The moment a new
        # search starts, the previous picks are stale: purchase intent ("how do I buy it")
        # must not route against them, and the async-bridge turn must read products_shown=False
        # (old picks gone, new not yet arrived). Repopulated at narration in _narrate_shop_products.
        self.state.last_shop_products = []
        self.state.shop_pick_clarified = False  # C2 — new stash, new referent

        # Requested product count (board commerce P4) — parse from the ORIGINAL utterance so the
        # async path (which narrates on a LATER turn) still honors the count stated now:
        #   (n, False)    -> narrate exactly n (1-5)
        #   (None, True)  -> user asked for >5: Eura pushes back, then narrates her default 2-3
        #   (None, False) -> no explicit count: keep the default 2-3 narration
        # Stash on state for the coaching context; thread into the sync/async narration below.
        requested_count, shop_over_cap = _parse_shop_count(user_input)
        self.state.shop_product_count = requested_count or 3

        # Query: prefer a classifier-extracted item, else the utterance — but clean
        # BOTH (the gpt-4o-mini `item` is often the whole elaboration, not the phrase).
        raw_query = str((params or {}).get("item") or (params or {}).get("query") or "").strip()

        # Multi-item request (board Problem 5): "find me a shirt and some pants" splits into
        # two garment segments. Search ONLY the first now; stash the second (FULL phrase, so
        # its style adjectives survive) to offer after narration. A new explicit search always
        # supersedes a stale pending offer, so clear it first. Detection runs on the raw
        # utterance (the classifier `item` is often already collapsed to one garment).
        self.state.shop_pending_item = None
        self.state.shop_pending_offered = False
        segments = split_shop_requests(user_input)
        _points_at_the_frame = bool(_DEICTIC_RE.search(user_input or "")) or bool(
            _BARE_DEICTIC_SOURCING_RE.search(user_input or "")
        )
        held_read_query = (
            self._query_from_held_read() if _points_at_the_frame and hasattr(self, "_query_from_held_read") else ""
        )
        if held_read_query:
            # "Find me things that are this vibe" names its target through the live photo, not
            # through a garment noun. Prefer the grounded read even when conversational preamble
            # makes the raw utterance look superficially searchable.
            query = _cap_query_words(reinject_modifiers(held_read_query, user_input))
            logger.info(
                "shop_for_item: deictic %r resolved from held read -> %r",
                user_input[:60],
                query,
            )
        elif len(segments) >= 2:
            query = _clean_shop_query(segments[0])
            self.state.shop_pending_item = segments[1]  # e.g. "some slim chinos"
        else:
            # Board R3 P2: an adjustment ("cheaper", "in olive", "show me more") reuses the prior
            # garment type instead of re-extracting from a context-less utterance. Only when this
            # returns None (no prior / named a garment / no cue) do we extract fresh.
            # The prior query is only continuable while the shop context is still LIVE. Without
            # the bound, "less than 30" twelve turns after a hoodie search re-runs hoodies —
            # "she cannot drop a subject", which reads worse than the deflect it replaces.
            _prior = _prior_query_for_adjustment(self.state)
            adj = _maybe_adjust_prior_query(user_input, _prior)
            if adj is not None:
                query = adj
            else:
                # Board R3 P5: the gpt-4o-mini `item` sometimes over-collapses a modifier phrase
                # ("dark knit sweaters" -> "sweaters"); the cleaner can't re-add words that never
                # reached it. Re-inject color/material modifiers the utterance stated but `item`
                # dropped, then re-cap (the helper can't import the controller-side cap).
                base = _clean_shop_query(raw_query or user_input)
                query = _cap_query_words(reinject_modifiers(base, user_input))

        # THE SEARCH PLANNER (commerce probe 2026-09-15). The rules above find the garment noun and
        # drop everything around it — "Aspen ski trip, what jacket" searched `jacket`, "a tech job
        # in SF, work shirts" searched `work shirts` and got job-site workwear. The planner reads
        # the whole ask with the profile, weather and recent turns and writes the searches a
        # stylist would run. SKIPPED when she is holding a read of the thing he points at: the
        # verdict path owns that referent. A None plan (timeout, bad output, a stated word dropped)
        # leaves `query` exactly as the rules produced it.
        _extra_queries: list[str] = []
        _plan_audience = "adult"
        _plan_clarify = ""
        _planned_item = ""
        if not held_read_query:
            _planner = getattr(self, "_plan_shop_search", None)
            _plan = await _planner(user_input, query, _handler_started_at) if callable(_planner) else None
            if _plan is not None and _plan.action == "search" and _plan.queries:
                query = _plan.queries[0].query
                _planned_item = query
                _extra_queries = [q.query for q in _plan.queries[1:]]
                _plan_audience = _plan.audience
                if _extra_queries:
                    # The planner already covers the second item; do not also offer it later.
                    self.state.shop_pending_item = None
                if _plan.category_changed and _plan.interpretation:
                    self.state.shop_plan_interpretation = _plan.interpretation
            elif _plan is not None and _plan.action == "clarify":
                _plan_clarify = _plan.clarify_question
        # Board id 8 P5: the gate is a FLOOR, not a vocabulary. It was `has_garment_noun(query)`
        # — a hand-maintained word list — and it deflected four real prod requests whose queries
        # the engine answers well: "some Sporty and Rich items", "skims tops", "just tops". The
        # engine needs no garment noun and no brand-graph entry to search (measured: SKIMS returns
        # SKIMS product and is not in the graph). What the original guard was for (board R4 P1) is
        # a VAD-truncated utterance arriving as a bare "mens …" query — and that case leaves
        # nothing but filler, which is what `_is_searchable` tests. See its docstring.
        # A1/A11 — SHE IS HOLDING A READ OF THE THING HE IS ASKING ABOUT. Checked before the
        # deflection rather than after it, because the deflection is the defect: asking him to
        # name a piece she just described is the shape A0 found on three of five packs.
        if not _is_searchable(query):
            _seen = self._query_from_held_read()
            if _seen:
                logger.info(
                    "shop_for_item: query taken from the held read instead of deflecting: %r",
                    _seen,
                )
                query = _cap_query_words(reinject_modifiers(_seen, user_input))
        # "LIKE THIS" WITH NOTHING IN FRONT OF THE CAMERA STILL HAS A REFERENT (prod 2026-09-01).
        #
        #     EURA: [five streetwear cards]
        #     USER: Can you find me some pieces like this?
        #     EURA: What are you hunting for? Name the piece and I'll pull some options.
        #
        # `pieces like this` is pure filler to `_is_searchable`, correctly — but the referent was
        # on screen, one turn old. STRICTLY AFTER THE HELD READ ABOVE, never before it: "like this"
        # is the same language the camera invocation uses, and on a voice-first product with
        # explicit invocation, the garment on his body must keep winning when there is one. This
        # only runs once she is holding nothing.
        if not _is_searchable(query) and _DEICTIC_RE.search(user_input or ""):
            _referent = ""
            if _shop_context_is_fresh(self.state):
                _referent = getattr(self.state, "last_shop_query", None) or _category_from_last_products(
                    getattr(self.state, "last_shop_products", None)
                )
            # C2's OPEN HALF. The two sources above both need a PRIOR SEARCH, and the measured
            # case has none: she carded five streetwear pieces out of a COACHING turn and he said
            # "find me some pieces like this". The referent was on screen and one turn old, and
            # nothing could see it.
            #
            # ORDERED LAST, behind both shop sources, for the same reason the held read outranks
            # all three: the more specific referent wins, and a phrase SHE searched is closer to
            # what he asked for than one she happened to illustrate with.
            if not _referent:
                _referent = _referent_from_cards(getattr(self.state, "last_carded_phrases", None))
            if _referent:
                logger.info(
                    "shop_for_item: deictic %r resolved from shop context -> %r",
                    user_input[:60],
                    _referent,
                )
                query = _referent
        if not _is_searchable(query):
            # Board id 5 P1 — this return was SILENT, and the log is what proved the gate itself
            # was the bug: four deflections in one prod session, every one of them a request a
            # user would call perfectly clear. Keep it. The reason changed, so the message does
            # too — nothing here is about garment nouns any more.
            logger.info(
                "shop_for_item: deflected (nothing searchable) — utterance=%r extracted=%r",
                user_input[:120],
                query,
            )
            # Board id 8 P5 — arm the answer. She is about to ask a question, and the reply is
            # usually a bare noun phrase ("Just tops") that the classifier reads as coaching. One
            # turn of memory turns a dead end into a conversation.
            self.state.shop_awaiting_item = True
            return {
                "response": _plan_clarify or _deflect_line(self.state),
                "data": None,
            }

        # A3 (Phase F, W1.3) — NO PRODUCTS ON AN UNRESOLVED REFERENT.
        #
        # `recreate_the_look` T3. She says, in the same turn:
        #
        #   "Honestly, I don't know which look you're referencing yet. You never landed on one."
        #
        # FIVE SWEATERS SHIP. She states the visual target is unresolved while retrieval acts as
        # though it holds a valid query. Whatever those products are, they cannot be answering a
        # question that was never resolved -- and the money is real.
        #
        # THE VETO READS RESOLUTION STATE, NOT HER WORDS. A detector that greps her own reply for
        # "I don't know" is a phrase list, which this round forbids and which would also fire on
        # "I don't know if the boots work". The question asked here is where the query CAME FROM:
        #
        #   held read     both frame hashes present and equal -- she is looking at the thing
        #   his utterance he named a garment on this turn
        #   prior query   an adjustment ("cheaper", "in olive") of a search he already asked for
        #   inferred      none of the above; the classifier guessed from ambient context
        #
        # Only the last is vetoed. `shop_cam_source_it` resolves from the observation and still
        # returns five -- it is the negative fixture, and the A0 fix that took products 0 -> 5 is
        # not regressed. `recreate_the_look` resolves from nothing and returns zero.
        # PLACED AFTER BOTH SEARCHABILITY GATES, and the placement is the correction. The first
        # version sat in front of them and stole every turn the existing deflection already
        # handled -- eight tests, board-approved copy replaced by mine. This veto is for the
        # OTHER case: a query that IS searchable and is grounded in nothing, which is
        # `recreate_the_look` T3 exactly. The classifier produced a fluent "sweater" from
        # ambient context and five sweaters shipped.
        if not _referent_is_resolved(
            user_input,
            # getattr, because the existing held-read call sits behind a searchability guard
            # that these paths do not reach and several test doubles are SimpleNamespaces
            # without the method. A gate must not require more of `self` than the code it
            # guards.
            held_read=(self._query_from_held_read() if hasattr(self, "_query_from_held_read") else ""),
            prior_query=getattr(self.state, "last_shop_query", None),
            extracted_item=raw_query or _planned_item,
        ):
            logger.info(
                "shop_for_item: VETOED — no resolved referent (utterance=%r inferred=%r)",
                user_input[:120],
                query,
            )
            self.state.shop_awaiting_item = True
            return {
                "response": (
                    "I need to know what we're actually going for first. "
                    "Tell me the piece or show me the look, and I'll pull options."
                ),
                "data": None,
            }

        # Board R4 P3 — translate an aesthetic ("gorpcore") into concrete product vocabulary
        # ("technical shell jacket") before the search fires. The aesthetic word survives only in
        # the raw utterance (the classifier collapses it out of `item`), so read user_input here.
        # No-op when no aesthetic is named, so ordinary requests are unchanged.
        #
        # AN AESTHETIC IS NAMED ONCE AND MEANT FOR THE WHOLE HUNT (prod 2026-09-01). He said
        # "anything streetwear really" on the first shop turn and then searched four more times
        # — "lets look for more hoodies", "hoodies less than 30" — none of which contains the
        # word. This read only the CURRENT utterance, so every follow-up searched unstyled and
        # came back with merino travel hoodies and a bamboo one. He corrected it twice.
        #
        # `_carried_aesthetic` resolves this turn's word first, then falls back to the session's,
        # and refuses to adopt a NEGATED mention — "this isn't really streetwear" names the
        # target, not a discard, and detect-and-replace would have set the carried value from the
        # rejection itself. Bounded by the same freshness predicate as everything else here.
        _aesthetic_src = _carried_aesthetic(self.state, user_input)
        query = apply_aesthetic_vocab(query, _aesthetic_src)

        # A NAMED BRAND SURVIVES THE EXTRACTION. Runs AFTER the aesthetic rewrite (which
        # substitutes garment vocabulary and would otherwise be handed a brand token to translate)
        # and after every gate above, so a brand can never make a noun-less utterance look
        # searchable — it only ever restores a word to a query that was already going to search.
        # See `_reinject_brand` for the prod turn this is for.
        query = _reinject_brand(query, user_input)

        # Budget ceiling (board #25 Fix A / board #4 Fix B / board #8): upstream
        # (process_user_request) parses EVERY turn and persists any stated budget to
        # self.state.shop_budget_max, so read it here — that covers both a price in THIS
        # utterance and one stated on an earlier (incl. coaching) turn. Profile budget is
        # the final fallback below. First non-None wins; None => open budget (no cap).
        budget_max = getattr(self.state, "shop_budget_max", None)

        # Taste identity (synthesized_anchor) from the live model; gender defaults to
        # men for the men-first launch (no gender column yet). The same row carries the
        # profile budget used as the final fallback below.
        taste_identity = ""
        try:
            ti = self.db.get_taste_identity(self.user_id)
            if isinstance(ti, dict):
                taste_identity = str(ti.get("synthesized_anchor") or "").strip()
                if budget_max is None:
                    budget_max = _coerce_budget(ti.get("budget_max"))
        except Exception as e:
            logger.warning(f"shop_for_item: taste_identity load failed (non-critical): {e}")

        # Dislikes (board #25 Fix D): stated attributes/items to avoid, negative-matched
        # against product titles in recommend_products. Loaded here so BOTH the sync and
        # async (production) paths get them. Best-effort — any failure leaves it empty.
        dislikes: list[str] = []
        try:
            dna = self.db.get_user_style_preferences(self.user_id)
            dc = dna.get("dislikes_constraints") if isinstance(dna, dict) else None
            if isinstance(dc, dict):
                dislikes = [str(x) for x in (dc.get("attributes") or [])] + [str(x) for x in (dc.get("items") or [])]
        except Exception as e:
            logger.warning(f"shop_for_item: dislikes load failed (non-critical): {e}")

        # TURN-SCOPED REJECTIONS RIDE THE SAME PIPE. `shop_negative_attributes` holds the words the
        # LAST result set carried that put it in the wrong lane — "merino", "travel", "bamboo" for
        # a streetwear ask. They belong with `dislikes` rather than in `away` because the brand
        # graph does not know the brands the open web returns (measured: none of the six brands in
        # the prod session are in it), so a taste-tag rejection resolves to nothing and this is the
        # only signal with anything in it. Standing dislikes persist; these die with the session.
        _turn_negatives = [str(x) for x in (getattr(self.state, "shop_negative_attributes", None) or [])]
        if _turn_negatives:
            logger.info("shop_for_item: applying turn rejections %s", _turn_negatives)
            dislikes = dislikes + [t for t in _turn_negatives if t not in dislikes]

        # Gender lane (board R3 P1): read the profile's clothing_gender from tier1 known_facts
        # (identity-only flat JSON) so the search is scoped to the account, not hardcoded men.
        # Men-first fallback when unset (launch posture); resolve_query_gender still applies any
        # explicit cross-gender utterance cue ("mens flannel") on top, for that query only.
        gender = "men"
        try:
            await self._ensure_tier1_loaded()
            kf = (getattr(self, "_tier1_memory", None) or {}).get("known_facts") or {}
            # Canonicalize to the engine's "men"/"women" convention (board P0 regression): a profile
            # value like "male" would otherwise be dropped downstream and blank the mens/womens
            # SerpAPI prefix. normalize_gender("male") -> "men"; unknown/unset -> "" -> men-first.
            gender = normalize_gender(kf.get("clothing_gender")) or "men"
        except Exception as e:
            logger.warning(f"shop_for_item: gender load failed (non-critical, using men): {e}")

        if EURA_SHOP_ASYNC:
            # Phase 1 (board #20): fire the search in the background. Board R3 P0: then
            # bounded-peek for products so the common (warm SerpAPI) case narrates in the
            # SAME turn; only a cold query (>EURA_SHOP_INFLIGHT_AWAIT_SEC) falls back to the
            # canned bridge + later _narrate_pending_shop turn.
            self._fire_shop_search(
                query,
                budget_max,
                taste_identity,
                dislikes,
                narrate_count=requested_count,
                over_cap=shop_over_cap,
                gender=gender,
                # Passed only when the planner produced them, so the call is unchanged otherwise.
                **({"extra_queries": _extra_queries} if _extra_queries else {}),
                **({"audience": _plan_audience} if _plan_audience != "adult" else {}),
            )
            _all_queries = [query] + _extra_queries
            self.state.last_shop_queries = _all_queries
            from utils.config import (
                EURA_SHOP_INFLIGHT_AWAIT_SEC,
                EURA_SHOP_TEXT_SEARCH_TIMEOUT,
                EURA_SHOP_TEXT_NARRATION_RESERVE_SEC,
                EURA_SHOP_TEXT_REVEAL_RESERVE_SEC,
            )

            # Voice has a second delivery channel: after a short peek it can speak a bridge and
            # push the finished narration/cards over the sidecar. Text has only this HTTP response,
            # so returning that bridge would terminate the request with no way for the result to
            # replace it. Text therefore waits for the search here; TypingIndicator covers the
            # longer request in the app.
            #
            # BUT THE WAIT LIVES INSIDE THE HANDLER'S BUDGET, and used to exceed it: 25.5s of peek
            # inside a 25s handler meant a cold search could land its products and still lose the
            # turn, because nothing was left for the narration that follows (prod 2026-09-10,
            # "uniqlo shirts": search 22.9s, 5 products, handler killed at 25.0s, cards dropped).
            # Two marks now, both carved from the same budget the dispatcher enforces:
            #   first peek  -> budget - NARRATION_RESERVE : lands here and she narrates it
            #   second peek -> budget - REVEAL_RESERVE    : lands here and the cards ship plain
            # Read from `_HANDLER_TIMEOUTS` rather than restated, so the two cannot drift apart
            # again. Function-local import: the handlers are mixins OF that module.
            if self.modality == "text":
                from controller.mira_controller import _HANDLER_TIMEOUTS

                _shop_budget = float(_HANDLER_TIMEOUTS.get("shop_for_item", 25))
                # FROM HANDLER START, NOT FROM THE PEEK. The dispatcher's 25s began when this
                # handler was entered; everything above (taste, dislikes, gender loads) already
                # spent some of it, so a deadline counted from here could fall after the kill —
                # "search landed, handler died, products thrown away", the bug the reserves fixed.
                _elapsed = time.monotonic() - _handler_started_at
                _peek_timeout = max(
                    0.0,
                    min(
                        EURA_SHOP_TEXT_SEARCH_TIMEOUT + 0.5,
                        _shop_budget - _elapsed - EURA_SHOP_TEXT_NARRATION_RESERVE_SEC,
                    ),
                )
                _text_reveal_deadline = _handler_started_at + max(0.0, _shop_budget - EURA_SHOP_TEXT_REVEAL_RESERVE_SEC)
            else:
                _peek_timeout = EURA_SHOP_INFLIGHT_AWAIT_SEC
                _text_reveal_deadline = 0.0
            products = await self.peek_pending_shop(_peek_timeout)  # non-consuming
            # The report is filled in place by the background task, so by the time the peek
            # returns products it is populated. Read from the SLOT, not from session state — the
            # background task cannot know which turn it will land on.
            _peek_report = (getattr(self, "_pending_shop", None) or {}).get("report") or {}
            if products:
                self.state.shop_result_misses = _peek_report.get("misses") or {}
                self.state.shop_result_unverified = _peek_report.get("unverified") or {}
                try:
                    # Same-turn narration via the SHARED narrator — so the P5 second-item auto-offer
                    # (reads self.state.shop_pending_item) and the last_shop_products stash both fire
                    # here exactly as they do on the sync / next-turn paths.
                    narrated = await self._narrate_shop_products(
                        query, budget_max, products, user_input, count=requested_count, over_cap=shop_over_cap
                    )
                    # THE REVEAL. The cards go out with these words, not before them — she and the
                    # strip land together. Pushing at search-completion instead put them on screen
                    # 4.6s before she spoke, which reads as a search panel with a delayed narrator.
                    #
                    # Retailer resolution has been running concurrently since the search finished
                    # (mira_controller._done), and the narration above just spent ~4.5s on the
                    # coaching LLM — comfortably more than the ~1.2s a resolve costs — so this
                    # await is normally already satisfied and adds nothing. The deadline exists for
                    # the day it is not: reveal with Google links rather than hold her response,
                    # and shop_transport patches them when the task lands.
                    from utils.config import EURA_SHOP_RESOLVE_DEADLINE_SEC

                    _resolved = await self.await_shop_resolution(
                        getattr(self, "_pending_shop", None), EURA_SHOP_RESOLVE_DEADLINE_SEC
                    )
                    if not _resolved:
                        self._schedule_shop_link_patch(query)
                    # Consume the slot ONLY after narration succeeds (review #2): the task is already
                    # done() so this just clears the slot (no cancel).
                    self._drop_pending_shop()
                    return {
                        "response": narrated["response"],
                        "data": {"products": products, "query": query, "budget_max": budget_max},
                    }
                except Exception as e:
                    # Narration threw: fall through to the bridge WITHOUT dropping the slot, so the
                    # completed background result is narrated on the next turn via _narrate_pending_shop.
                    logger.warning(f"shop_for_item: inline narration failed, bridging (results kept): {e}")
            if self.modality == "text":
                # Text cannot bridge: there is no sidecar to deliver a second response after this
                # request closes. Preserve any products if only their narration failed; otherwise
                # the background task has reached its hard timeout or returned no usable products.
                if not products:
                    # THE SECOND MARK. The search is still running and there is no longer time to
                    # narrate what it returns -- but there is time to SHOW it. Wait up to the reveal
                    # deadline; a hit here ships the cards under a plain line instead of losing them.
                    _second = _text_reveal_deadline - time.monotonic()
                    if _second > 0:
                        logger.info(
                            "shop_for_item: text peek missed at %.1fs, holding %.1fs more for a plain reveal",
                            _peek_timeout,
                            _second,
                        )
                        products = await self.peek_pending_shop(_second)  # non-consuming
                        _peek_report = (getattr(self, "_pending_shop", None) or {}).get("report") or {}
                _slot = getattr(self, "_pending_shop", None) or {}
                _task = _slot.get("task")
                if not products and _task is not None and not _task.done():
                    # STILL SEARCHING, AND NOT CANCELLED. The text door has no second channel, so
                    # these land on his next message through `_narrate_pending_shop`, which waits a
                    # few seconds for a deferred slot. Cancelling here is what threw away late
                    # results at 23s (commerce probe 2026-09-15: 12-15 of 108 turns).
                    _slot["deferred_text"] = True
                    logger.info("shop_for_item: text search still running — deferring the reveal to the next message")
                    return {
                        "response": "Still pulling those — keep talking and I'll drop them in.",
                        "data": {"query": query, "shop_deferred": True},
                    }
                self._drop_pending_shop()
                if products:
                    self.state.shop_result_misses = _peek_report.get("misses") or {}
                    self.state.shop_result_unverified = _peek_report.get("unverified") or {}
                    return {
                        "response": _ensure_brand_lead("", _closest_brand(products))
                        or f"I found a few options for {query}.",
                        "data": {"products": products, "query": query, "budget_max": budget_max},
                    }
                self.state.shop_search_empty = True
                return {
                    "response": f"Couldn't pull anything clean for {query} — want to tweak it, different budget or style?",
                    "data": {"query": query},
                }
            # Cold query (or inline-narration failure): bridge now; the background task +
            # next-turn _narrate_pending_shop stand.
            #
            # SHE HAS SPOKEN, SO THE CARDS NO LONGER NEED HER. On this path the reveal is "as soon
            # as they are ready" — the bridge line already covered the wait, and there is no second
            # utterance to sync with (Hume turns one CLM stream into one utterance). Delivery is
            # scheduled HERE rather than in the done-callback so it is unambiguous which path owns
            # the push: the callback cannot know whether the peek is about to narrate the same
            # products, and when it guessed, both fired and the user got two identical strips.
            self._schedule_shop_delivery()
            idx = len(getattr(self.state, "conversation_history", []) or []) % len(_SHOP_BRIDGE_LINES)
            return {"response": _SHOP_BRIDGE_LINES[idx], "data": {"shop_pending": True, "query": query}}

        # Synchronous path (EURA_SHOP_ASYNC=0): block on the search and narrate now.
        from services.mart.recommend import recommend_products

        _report: dict = {}
        try:
            _t0 = time.monotonic()
            products = await recommend_products(
                query,
                taste_identity=taste_identity,
                gender=gender,
                budget_max=budget_max,
                dislikes=dislikes,
                # The turn-scoped rejection (see `_maybe_reroute_shop_correction`). Separate from
                # `dislikes`, which is the user's standing profile — this one is "not THAT, on
                # this hunt" and dies with the session.
                away_terms=list(getattr(self.state, "shop_negative_terms", []) or []),
                top_n=5,
                report=_report,
                # Voice path: skip retailer-link/thumbnail resolution (only the card
                # surface needs it, not built yet). Narration uses brand/title/price.
                # Re-add as async/fire-and-forget when the sidecar card surface lands.
                resolve_links=False,
            )
            products = _drop_wrong_category(products, query)
            logger.info(
                "shop_for_item: recommend_products %dms, %d results for %r",
                round((time.monotonic() - _t0) * 1000),
                len(products),
                query,
            )
        except Exception as e:
            logger.error(f"shop_for_item search failed for {query!r}: {e}")
            return {
                "response": f"I couldn't pull options for {query} right now — want to try again in a sec?",
                "data": None,
            }

        if not products:
            # Empty after all search attempts (sync path) — flag it so a later coaching
            # turn can address the empty result (board commerce P2/P3).
            self.state.shop_search_empty = True
            return {
                "response": (
                    f"Nothing clean came back for {query}. Want to loosen it up — different budget, or a broader style?"
                ),
                "data": None,
            }

        self.state.shop_result_misses = _report.get("misses") or {}
        self.state.shop_result_unverified = _report.get("unverified") or {}
        return await self._narrate_shop_products(
            query, budget_max, products, user_input, count=requested_count, over_cap=shop_over_cap
        )

    async def _narrate_shop_products(
        self,
        query: str,
        budget_max: float | None,
        products: list,
        user_input: str,
        count: int | None = None,
        over_cap: bool = False,
    ) -> dict:
        """Narrate found products in Eura's voice. Shared by the synchronous shop path, the
        async Phase-2 narration (board #20), and the harness.

        `count` (board commerce P4): an explicit user-requested number (1-5) -> narrate exactly
        that many; None -> the default 2-3. `over_cap`: the user asked for more than 5, so push
        back in-character and still narrate the curated default 2-3 (never a long dump)."""
        from controller.eura_persona import get_system_prompt

        # Compact summary for narration — brand + short title + price, no URLs. Surface at least
        # the default 4, or up to the requested count when it's higher, so the model has the
        # picks it needs to name. (over_cap narrates the default, so it keeps the default 4.)
        summary_n = max(4, count or 0)
        lines = []
        any_resale = False
        for p in products[:summary_n]:
            title = (p.get("title") or "").strip()
            price = p.get("price") or ""
            line = f"- {p.get('brand') or '?'}: {title[:60]}" + (f" ({price})" if price else "")
            # Problem 8 R2 FIX 2 — surface secondhand provenance so Eura can name it in her
            # own voice ("this one's on Grailed"). Display flag set upstream in recommend._card.
            if p.get("source_type") == "resale":
                any_resale = True
                src = (p.get("source") or "").strip()
                line += f" — secondhand{f' via {src}' if src else ''}"
            lines.append(line)
        picks_summary = "\n".join(lines)

        # J6b — hand the gate the rows this turn is narrating. Stamped HERE rather than in
        # `_build_coaching_context` because the search resolves after that context is built: a
        # stamp at the top of the turn would carry an empty catalogue on exactly the async path
        # this defect lives on. Never costs the turn.
        try:
            from services.llm.persona_client import set_turn_products

            set_turn_products(products[:summary_n])
        except Exception:  # noqa: BLE001 — a gate must never cost the turn
            logger.debug("J6b: could not stamp products for the claim arm", exc_info=True)

        coaching_ctx = await self._build_coaching_context(user_input)
        # R4 Pass 3 (Problem 8): surface modality into the coaching context so the
        # commerce_text_list_format section can gate on it. get_system_prompt takes
        # modality as its own arg but does not thread it into build_coaching_prompt's
        # context, and _build_coaching_context never sets it — so the section's
        # `ctx.get("modality") == "text"` gate would never fire on the narration turn
        # without this. Scoped to the narrator (the only path that renders products).
        coaching_ctx["modality"] = self.modality
        # Board id 5 P2 — THE PRODUCTS FOR THIS TURN ARE IN HAND. On the same-turn peek path the
        # pending slot is deliberately not consumed until narration RETURNS (so a narration
        # failure leaves the results intact for the next turn), which means the raw state read in
        # _build_coaching_context reports shop_search_pending=True while we are standing here
        # holding the picks. That injects `commerce_search_pending` — "you have found nothing so
        # far this turn, do NOT narrate products" — into the very prompt asking her to narrate
        # them, and she follows it: five bags on screen and "before I narrow it down, what's the
        # bag for?" out loud. The section's own worked example is that exact sentence.
        #
        # Scoped to the narrator, like the modality line above. The next-turn path
        # (_narrate_pending_shop) already clears the slot before calling us, and the sync path
        # never fires one, so this only corrects the one path that could lie.
        coaching_ctx["shop_search_pending"] = False
        system_msg = get_system_prompt(
            "general_chat",
            self.modality,
            user_context_block=await asyncio.to_thread(self._get_taste_context_block),
            coaching_context=coaching_ctx,
        )
        # CONDITION 16's VOICE HALF IS CONCEDED (board #78). THREE ATTEMPTS, ALL MEASURED.
        #
        # She narrates brand and price while the phone is showing both. hume.py:1136 pushes the
        # picks as cards BEFORE the words stream, so reading the tag aloud is redundant.
        #
        #   1. the standing instruction already here -- note price only if it matters
        #      read the price on 5 of 5 product turns
        #   2. a standing RULE -- the phone is showing each pick, do not read those back
        #      48 -> 44 words, price on 4 of 4
        #   3. CD's EVIDENCE framing -- ON HIS SCREEN RIGHT NOW, as cards: <brand> <price>
        #      44 -> 50 words, price on 4 of 4
        #
        # The third was the interesting one and it is why nothing is left behind here. CD's
        # diagnosis was that she consumes what is in EVIDENCE, and a rule about a screen she
        # cannot see is a counterfactual -- the same thesis that made A1 work. Stated as a fact
        # about the turn, in the shape `miss_block` below uses successfully, it still did not
        # move, and it made the turns LONGER.
        #
        # So the lever is not the prompt, and none of the three is kept: a mechanism that failed
        # its own measurement is prompt weight for nothing. The commerce density class at 45
        # (board #74 ruling 2) carries the size question, and the redundancy is a named gap.
        # A post-processor is refused separately and on its own grounds -- see board #74 ruling
        # 1: the $13 in "the black Rockstar one at $13 is a low-risk grab" IS the sentence, and
        # a blanket price-stripper deletes the answer, which is A3 verbatim.
        budget_note = f" They capped budget at ${budget_max:g}." if budget_max else ""
        # Count instruction (board commerce P4). over_cap: the user asked for more than you'd
        # ever dump, so push back and curate the default. Explicit 1-5: honor it exactly.
        # Otherwise: the natural default 2-3. A larger honored count needs more room to speak.
        if over_cap:
            count_instruction = (
                "The user asked for a lot of options. Push back in your voice — you curate, you "
                "don't dump a list — then recommend 2-3 of your best picks here. Name the brand "
                "and why each fits their taste, note price only if it matters, end with ONE short "
                "question. A few sentences. Do NOT claim the user owns anything. Be specific."
            )
            max_tokens = 180
        elif count and count >= 4:
            count_instruction = (
                f"Recommend exactly {count} of these in your own voice — for each, name the brand "
                "and why it fits their taste, note price only if it matters. End with ONE short "
                "question (which direction, or want to see more). Do NOT claim the user owns "
                "anything. Be specific and keep each pick to one tight line."
            )
            max_tokens = 320
        elif count:
            count_instruction = (
                f"Recommend exactly {count} of these in your own voice — name the brand and why "
                "it fits their taste, note price only if it matters, and end with ONE short "
                "question (which direction, or want to see more). Do NOT list all of them. Do NOT "
                "claim the user owns anything. Be specific."
            )
            max_tokens = 180
        else:
            count_instruction = (
                "Recommend 2-3 of these in your own voice — name the brand and why it fits "
                "their taste, note price only if it matters, and end with ONE short question "
                "(which direction, or want to see more). 2-3 sentences. Do NOT list all of "
                "them. Do NOT claim the user owns anything. Be specific."
            )
            max_tokens = 180
        # Round 2 (P8) — THE SPOKEN SHAPE. On voice she narrates exactly N picks, ONE sentence
        # each, then one short question: prod 2026-09-10 spoke 89 words on a tester's first turn
        # and got interrupted. `clip_voice_narration` below is the backstop when she runs long.
        _voice = getattr(self, "modality", "text") != "text"
        _voice_picks = min(count or 2, max(1, len(products)))
        if _voice:
            count_instruction += (
                f"\n\nTHIS IS SPOKEN ALOUD. Name {_voice_picks} pick"
                f"{'s' if _voice_picks != 1 else ''}, ONE sentence each, about 12 words apiece (the "
                "brand, the piece, why it fits), then ONE short question. "
                "No preamble. If something about the occasion matters (the heat, the venue, the "
                "dress code), fold it into the pick's own sentence rather than adding one."
            )
        # WHAT WE COULD NOT FIND — the block that ends the apologising.
        #
        # Without it she gets `brand: title (price)` lines and nothing else, so when the picks
        # obviously miss what was asked for she notices on her own and improvises an apology AFTER
        # naming them: "Heads up — none of these are technically hoodies (no hood), but the closest
        # ALD has right now are two quarter-zips." The instinct is right and the placement is
        # wrong; the correction belongs in the first clause, where it frames the picks instead of
        # undercutting them.
        #
        # Stated as facts about the SEARCH, not as instructions about tone: she already knows how
        # to be honest in her own voice, she just had nothing to be honest about.
        # THEY ARE ALREADY ON HIS SCREEN. Stated as a fact about the turn, in the same shape as
        # the miss block below, because "Found a few" is an arrival announcement and the arrival
        # already happened — possibly a minute ago (EURA_SHOP_PENDING_TTL_SEC is 120s).
        already_shown_block = ""
        if getattr(self.state, "shop_cards_already_shown", False):
            already_shown_block = (
                "\n\nTHESE ARE ALREADY ON HIS SCREEN — they went up when the search finished, "
                "which may have been a while ago. Refer BACK to them; do not announce them as "
                'arriving now. Not "Found a few" or "Here are some" — talk about the ones '
                "he is looking at."
            )

        miss_block = ""
        _closest = _closest_brand(products)
        if _closest:
            self.state.shop_brand_unreachable = _closest
            miss_block = (
                f"\n\nTHE BRAND WAS NOT REACHABLE: nothing that came back is {_closest}. These are the "
                f"closest matches from other brands. Your FIRST sentence says {_closest} isn't somewhere "
                f"you can buy from and that these are the closest — then recommend as normal. Never "
                f"call any of these {_closest}."
            )
        misses = getattr(self.state, "shop_result_misses", None) or {}
        if misses:
            bits = []
            if misses.get("colour"):
                bits.append(f"nothing in {misses['colour']}")
            if misses.get("materials"):
                bits.append("nothing in " + " or ".join(str(m) for m in misses["materials"]))
            if misses.get("subtype"):
                bits.append(f"no actual {misses['subtype']}")
            if bits:
                miss_block += (
                    "\n\nWHAT YOU COULD NOT FIND: " + "; ".join(bits) + ". "
                    "These picks are the closest available, not what was asked for. Lead with that "
                    "in ONE short clause before your first pick — do not apologise for it after, "
                    "and do not pretend it did not happen. Then recommend as normal."
                )

        # "I CANNOT TELL" IS NOT "THERE IS NONE", and that is why this is a second block rather
        # than another bullet in the one above. `misses["colour"]` means nothing is red — a fact
        # about the shelf. An unverified measurement is a fact about the LISTINGS: the inseam may
        # well be five inches, nobody wrote it down. Saying "none of these are 5 inches" would be
        # a claim we cannot support, and it is the opposite error to the one that shipped.
        #
        # Prod 2026-08-31: "Can you find me shorts that are five inches in seam?" -> "Two Champion
        # options worth looking at", no hedge, no inseam anywhere in the data.
        unverified = getattr(self.state, "shop_result_unverified", None) or {}
        if unverified:
            _dims = ", ".join(f"{v:g}-inch {k}" for k, v in unverified.items())
            miss_block += (
                f"\n\nWHAT YOU COULD NOT VERIFY: none of these listings state a {_dims}. "
                "Say in ONE short clause that you could not confirm it from the listings — NOT "
                "that they lack it, which you do not know — and point them at the product page. "
                "Then recommend as normal."
            )

        _interp = str(getattr(self.state, "shop_plan_interpretation", "") or "").strip()
        if _interp:
            miss_block += (
                f"\n\nHOW YOU READ THE ASK: {_interp}. If it helps him follow the picks, say that reading "
                "in ONE short clause inside your usual length — never as a separate explanation."
            )

        user_msg = (
            f'The user asked you to find: "{query}".{budget_note}\n'
            "You ran a live product search and these came back (brand: item (price)):\n"
            f"{picks_summary}\n\n"
            f'User\'s exact phrasing: "{user_input[:400]}"\n'
            f"{already_shown_block}"
            f"{miss_block}\n\n"
            f"{count_instruction}"
        )

        # Problem 8 R2 FIX 2 — some picks are secondhand (marked in the list). Let Eura note
        # provenance naturally; don't force it on every pick or make it sound like a warning.
        if any_resale:
            user_msg += (
                "\n\nItems marked 'secondhand' are from a resale marketplace (e.g. Grailed, "
                "StockX). If you recommend one, you may mention it's secondhand in one natural "
                "clause — it's a feature for this user, not a caveat."
            )

        # Second-item offer (board Problem 5): the user named a second garment in the same
        # breath ("...and some chinos"). Thread an instruction so Eura offers to find it next,
        # keeping the one-item-per-search flow. Derive the noun for the offer (do NOT append
        # "s" — that breaks already-plural nouns like "shorts"); let the model pluralize.
        if self.state.shop_pending_item:
            pending_noun = first_garment_noun(self.state.shop_pending_item) or self.state.shop_pending_item
            user_msg += (
                f"\n\nThe user also asked for {pending_noun} in the same breath. After your picks, "
                f"add ONE short line offering to find {pending_noun} next (e.g. \"that's the {query} "
                f'sorted — want me to pull some {pending_noun} too?"). Keep it to one clause; '
                "pluralize naturally."
            )
            self.state.shop_pending_offered = True

        try:
            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=max_tokens,
                temperature=0.7,
                system_message=system_msg,
                # R4 Pass 3 (Problem 9): honor the per-count budget computed above
                # (180 / 320) instead of the 150 coaching ceiling — commerce
                # narration enforces its own density via count_instruction. Without
                # this, a 5-item request was clamped to 150 and clipped the 5th pick.
                bypass_response_ceiling=True,
            )
            response_text = result.get("response", str(result)) if isinstance(result, dict) else str(result)
            response_text = response_text.strip().strip('"')
        except Exception as e:
            logger.warning(f"shop_for_item narration failed: {e}")
            top = products[0]
            response_text = (
                f"I'd start with the {top.get('brand') or 'first option'} — "
                f"{(top.get('title') or '').strip()[:50]}. Want to see a few more?"
            )

        # Round 2 (P8) — THE SPOKEN BOUND, by picks first and words second. Precedence, written
        # here once: an explicit count wins (15 words a pick, plus the question); otherwise the
        # first shop narration of the session may run to 60 words and later ones to 40 — the
        # CLAUDE.md session-position rule (first answer full, later ones abbreviated).
        if _voice:
            try:
                from controller.shop_transport import clip_voice_narration

                _prior = int(getattr(self.state, "voice_shop_narrations", 0) or 0)
                _ceiling = 15 * _voice_picks + 12 if count else (60 if _prior == 0 else 40)
                response_text, _clip = clip_voice_narration(
                    response_text,
                    brands=[str(p.get("brand") or "") for p in products[:summary_n]],
                    n_picks=_voice_picks,
                    max_words=_ceiling,
                )
                self.state.voice_shop_narrations = _prior + 1
                if _clip.get("clipped"):
                    logger.info("[VOICE_CLIP] shop narration %s (ceiling=%d)", _clip, _ceiling)
                try:
                    from services.observability import turn_record

                    turn_record.note(voice_narration_clip={**_clip, "ceiling": _ceiling})
                except Exception:  # noqa: BLE001 — telemetry never gates narration
                    pass
            except Exception:  # noqa: BLE001 — a bound must never cost the narration
                logger.debug("P8: voice narration clip skipped", exc_info=True)

        # After the voice bound, so the clip can never cut the one clause that must be said.
        response_text = _ensure_brand_lead(response_text, _closest)

        # Board Problem 7 — stash the shown picks so the NEXT turn can (a) route a purchase-intent
        # utterance to general_chat instead of a new search, and (b) read back retailer + price
        # deterministically. Set AFTER _build_coaching_context above (which ran with the fire-time
        # empty stash), so commerce_purchase does NOT render on this narration turn — only on the
        # follow-up. Shared narration path: covers the sync, async, and harness entry points.
        # HAS HE ALREADY SEEN EXACTLY THESE? shop_live T2 repainted the identical five products
        # under a question ABOUT them ("the second one's closer, why that one over the others").
        # Cross-turn dedup covered reference cards and nothing covered product results.
        #
        # Suppresses the DISPLAY only — she still narrates them, and `last_shop_products` below
        # still carries them for anaphora and purchase routing. The user loses a repeated strip
        # and keeps every capability.
        _sig = _shop_result_signature(products)
        _already_seen = bool(_sig) and _sig == getattr(self.state, "last_shop_result_sig", None)
        if _already_seen:
            logger.info("[SHOP] result set unchanged (%s) — narrating without redrawing", _sig)
        self.state.last_shop_result_sig = _sig or getattr(self.state, "last_shop_result_sig", None)
        self.state.last_shop_products = _compact_shop_products(products)
        self.state.shop_pick_clarified = False  # C2 — new stash, new referent
        # Board R3 P2 — stash the cleaned query so the NEXT turn can resolve an adjustment
        # ("cheaper", "in olive", "show me more") by modifying THIS type instead of re-extracting
        # from a context-less utterance. Same shared narrator -> carries on all three result paths
        # (inline peek-success, sync, async next-turn); only successful searches overwrite it.
        #
        # Through `note_shop_turn` rather than by direct assignment, so the query can never be
        # stamped without the turn/clock anchors `shop_context_fresh` needs to date it. A query
        # with no distance attached fails the predicate closed, which would silently disable the
        # continuity this whole path exists for.
        #
        # `getattr` for the same reason as `_shop_context_is_fresh` above: several doubles in the
        # shop suites are `SimpleNamespace`s, and a narration must not require more of the state
        # object than the narration itself uses. Falls back to the plain assignment, which is what
        # shipped before the anchors existed.
        _note = getattr(self.state, "note_shop_turn", None)
        if callable(_note):
            _note(query)
        else:
            self.state.last_shop_query = query

        _data: dict = {"query": query, "budget_max": budget_max}
        if not _already_seen:
            _data["products"] = products
        return {"response": response_text, "data": _data}
