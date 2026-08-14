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

from controller.coaching_keywords import has_accessory_term, has_camera_invite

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
    """Split wardrobe entries into (confirmed_items, hedge_items) as lowercase-normalized sets.

    CONFIRMED = `seen` (camera) / `bought` (purchase) — assertive phrasing ("your X") is correct.
    HEDGE = `heard` (conversation only) — assertive references get rewritten to "that X you
    mentioned". The internal-closet source tags are seen/bought/heard (session_memory._shape_wardrobe);
    the legacy `closet`/`conversational` tags are still honored so any mixed/old data is safe.
    Tolerates legacy list[str] (unknown → neither set)."""
    confirmed: set[str] = set()
    hedge: set[str] = set()
    if not wardrobe or not isinstance(wardrobe, list):
        return confirmed, hedge
    for entry in wardrobe:
        if not isinstance(entry, dict):
            continue
        text = (entry.get("text") or "").strip().lower()
        source = entry.get("source") or ""
        if not text:
            continue
        if source in ("seen", "bought", "closet"):
            confirmed.add(text)
        elif source in ("heard", "conversational"):
            hedge.add(text)
    return confirmed, hedge


def _nearby_hedge(response: str, match_start: int, match_end: int) -> bool:
    """Return True if a hedging phrase appears within _HEDGE_PROXIMITY_CHARS
    of the matched span. Prevents double-hedging when the coaching LLM
    already produced a hedged reference."""
    window_start = max(0, match_start - _HEDGE_PROXIMITY_CHARS)
    window_end = min(len(response), match_end + _HEDGE_PROXIMITY_CHARS)
    window = response[window_start:window_end]
    return any(p.search(window) for p in _HEDGE_NEAR_PATTERNS)


# C7 (2026-08-14) — MATCH THE WAY PEOPLE REFER TO THEIR OWN CLOTHES, not the way the wardrobe
# stores them. The index holds "tan suede chelsea boots"; the line says "your Chelsea boots".
# A literal pattern cannot bridge that, and the three ownership assertions the founders flagged
# were ALL of this shape — every one a real heard item, none of them invented:
#
#     stored "tan suede chelsea boots"   said "your Chelsea boots"
#     stored "black leather derbies"     said "your black derbies"
#     stored "navy wool trousers"        said "your navy trousers"
#
# So the hedger never fired, and the defect looked like fabrication when it was a HEDGING failure —
# heard-at-0.59 is a hedge tier, not a phrase to ban.
#
# THE HEAD NOUN IS REQUIRED, the qualifiers are optional. "chelsea boots" and "boots" both match
# the stored boots; "your jacket" does not match "navy wool trousers". Requiring the head noun is
# what stops the loosening from hedging every garment in the sentence.
_ITEM_STOPWORDS = frozenset({"a", "an", "the", "of", "with", "and"})
# Words a qualifier run may never cross: another determiner, a preposition, a conjunction.
_NOT_A_QUALIFIER = (
    r"(?:your|my|his|her|their|our|the|a|an|this|that|these|those|for|with|to|in|on|at|of|and|or|"
    r"but|swap|wear|try)\b"
)


# Deliberately a heuristic, not a lemmatiser. It only has to separate "boots"/"derbies"/"trousers"
# from "overcoat"/"dress" — and "-ss", "-us", "-is" are the endings that make a bare trailing "s"
# the wrong test ("dress" is not plural).
def _is_plural(phrase: str) -> bool:
    last = (phrase.strip().rsplit(None, 1) or [""])[-1].lower().strip(".,;:!?")
    return last.endswith("s") and not last.endswith(("ss", "us", "is"))


def _item_pattern(item: str) -> re.Pattern[str] | None:
    """A pattern matching the stored item as a person would actually refer to it.

    THE HEAD NOUN ALONE IS NOT ENOUGH, AND THE QUALIFIERS NEED NOT BE CONTIGUOUS. Those two rules
    together are the whole thing, and each one is a bug I shipped getting here:

        stored "tan suede chelsea boots"   said "your Chelsea boots"   -> MATCH (head + chelsea)
        stored "black leather derbies"     said "your black derbies"   -> MATCH (head + black,
                                                                         "leather" simply dropped)
        stored "navy wool trousers"        said "your navy trousers"   -> MATCH (head + navy)
        stored "navy blazer"               said "your blazer"          -> NO MATCH (head alone)

    The first three are the ownership assertions the founders flagged — every one a real heard item,
    none invented, and the hedger never fired because the pattern was a literal. People keep the
    head noun and ONE distinguishing adjective and drop the rest, in any combination, which is why
    a suffix match is not enough: "black derbies" skips the middle word of "black leather derbies".

    The fourth is TestNoCollateral::test_does_not_rewrite_unrelated_substring_match, and it is the
    reason a bare head noun cannot match: that is not necessarily the same blazer, and hedging it
    asserts a link the store cannot support.

    So: the head noun, preceded by at least one of the item's qualifiers, the rest optional, in
    stored order. A single-word item has no qualifier to require and matches on its head alone.
    """
    words = [w for w in re.split(r"\s+", item.strip().lower()) if w and w not in _ITEM_STOPWORDS]
    if not words:
        return None
    # THE FILLER MUST NOT CROSS A DETERMINER OR A PREPOSITION. With a bare \w+ it does, and
    # "Swap those for your navy trousers" matched from "those" all the way to "trousers" — the
    # rewrite then swallowed the real determiner and produced "those for your navy trousers you
    # mentioned". Adjectives only.
    filler = rf"(?:(?!{_NOT_A_QUALIFIER})\w+\s+){{0,2}}"
    head = rf"{re.escape(words[-1])}s?"
    quals = words[:-1]
    if not quals:
        return re.compile(rf"\b{filler}{head}\b", re.IGNORECASE)

    # One branch per "which stored qualifier is the first one he kept". Everything after it is
    # optional, so any ordered subset of the remaining qualifiers matches; everything before it was
    # dropped. At least one qualifier is therefore always required.
    branches = []
    for i, q in enumerate(quals):
        rest = "".join(rf"(?:{re.escape(r)}s?\s+{filler})?" for r in quals[i + 1 :])
        branches.append(rf"{re.escape(q)}s?\s+{filler}{rest}{head}")
    return re.compile(rf"\b{filler}(?:{'|'.join(branches)})\b", re.IGNORECASE)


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
    # A3 detection-only backstop: log (never rewrite) camera-reach framings so
    # the regression pass can measure the leak rate.
    detect_capability_leaks(response)
    confirmed_items, hedge_items = _wardrobe_source_index(wardrobe)
    # Items known ONLY by hearsay (heard) and NOT confirmed by camera/purchase — these are
    # the ones that need hedging when spoken assertively.
    convo_only = hedge_items - confirmed_items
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
        item_re = _item_pattern(item)
        if item_re is None:
            continue
        for determiner, replacement_prefix in (
            ("your", "that"),
            ("those", "those"),
            ("my", "that"),
            ("these", "those"),
        ):
            pattern = re.compile(
                rf"\b{determiner}\s+{item_re.pattern}",
                re.IGNORECASE,
            )
            for m in pattern.finditer(response):
                if _nearby_hedge(response, m.start(), m.end()):
                    continue  # already hedged in the ORIGINAL, leave it
                # THE WORDS HE USED, not the words the index stores. Rewriting "your Chelsea boots"
                # into "that tan suede chelsea boots you mentioned" hedges correctly and sounds like
                # a database — the point is to soften the claim, not to recite the record.
                said = m.group(0).split(None, 1)[1] if len(m.group(0).split(None, 1)) > 1 else item
                # AGREE WITH WHAT HE ACTUALLY SAID. "that Chelsea boots you mentioned" is the right
                # hedge wearing the wrong number; the stored item is plural far more often than not
                # because most garments are ("boots", "derbies", "trousers", "chinos").
                prefix = replacement_prefix
                if prefix == "that" and _is_plural(said):
                    prefix = "those"
                replacement = f"{prefix} {said} you mentioned"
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
# Pass 5A — phrase-tic scrub (post-gen, deterministic)                         #
# --------------------------------------------------------------------------- #
# 4 A/B iterations proved Haiku ignores prompt-level phrase bans regardless of
# format/position. So banned phrase-tics get a deterministic post-gen pass — same
# posture as the "your X" rewriter above (collect spans vs ORIGINAL -> de-overlap
# longest-first -> apply end-to-start). Two action classes mirror this module's
# safe/unsafe split: CUT/SWAP mutates (safe — trailing qualifiers + a 1:1 word
# swap); predicate tics are DETECT-ONLY (cutting "grounds it"/"does the work"
# leaves a fragment, and the right replacement is context-specific). No LLM/DB.

# Pass 15.1 — staccato adjective wrap-ups ("Easy, put-together, done." / "Clean,
# simple, sharp."). AI summary cadence where the model labels its own output; a
# friend doesn't narrate the completion of a thought in three adjectives. Gated to a
# closure-adjective VOCAB (not any \w+) so legit standalone lists ("Navy, grey,
# cream.") are never touched — the board's suggested generic regex would have eaten
# those. Seed set is the two known Round-4 true positives plus the diversity words a
# reviewer flagged from Sonnet output; Round-04 readout isn't in the repo, so the
# corpus is thin. TODO: expand vocab from production logs once [EM_DASH_DENSITY]-style
# telemetry surfaces real wrap-ups.
# Scoped (?i:) so the vocab matches a capitalized sentence-opener ("Clean") while the
# surrounding patterns stay case-sensitive (the [A-Z] next-sentence lookahead must mean
# a real capital).
_WRAPUP_ADJ = (
    r"(?i:easy|clean|simple|sharp|done|polished|effortless|put-together|sorted|crisp"
    r"|solid|set|minimal|sleek|perfect|casual|cool|relaxed|confident)"
)

# CUT: excise the matched phrase entirely (no recoverable meaning). Longest/most-
# specific first so a broad pattern doesn't eat a span a narrower one should own.
_PHRASE_CUT_PATTERNS = [
    # Pass 15.1 — staccato adjective wrap-up: 2-3 vocab adjectives, comma-separated
    # (optional trailing "and"), as a STANDALONE concluding sentence. Left-anchored to
    # a sentence boundary (^ or fixed-width post-punctuation lookbehind) so we excise
    # only the wrap-up, not the prior sentence's period; right side requires the
    # closing period to end the response or precede a new sentence ([A-Z], kept
    # case-sensitive via scoped (?i:) on the vocab only). Dual anchor + vocab gate is
    # what keeps mid-sentence/material lists out of scope.
    re.compile(
        r"(?:^|(?<=[.!?]\s))"
        rf"{_WRAPUP_ADJ}(?:,\s+(?:and\s+)?{_WRAPUP_ADJ}){{1,2}}\."
        r"(?=\s*$|\s+[A-Z])"
    ),
    # Pass 15.1 — "Easy. Next." family: a single vocab adjective + "Next." closer at
    # end of response. Cut as a unit so neither orphan survives. De-overlap lets this
    # win over the single-word closer below for the shared "Next." span.
    re.compile(r"(?:^|(?<=[.!?]\s))" rf"{_WRAPUP_ADJ}\.\s+Next\.(?=\s*$)"),
    # Pass 15.1 — standalone single-word closer at end: "Done." / "Easy." / "Next."
    # Chatbot punctuation. Gated to the vocab (plus "Next") and the end of the
    # response so ordinary short declaratives mid-turn are never touched.
    re.compile(r"(?:^|(?<=[.!?]\s))" rf"(?:{_WRAPUP_ADJ}|Next)\.(?=\s*$)"),
    # Pass 10.1 — widened from "that's/that is the move" to the full pronoun-subject
    # set + verb forms. Anchored on a fixed pronoun list (NOT an unbounded \w+
    # subject, which matches leftmost and eats a whole clause); the "(the|your)
    # move" tail rejects "make a move" / "move on" / "move the …". Noun-subject
    # forms ("the henley is the move") are intentionally NOT cut — excising the
    # predicate orphans the subject — they're DETECT-logged below instead.
    re.compile(r"\b(?:that|it|this|those|these|they)(?:'s|'re| is| are)\s+(?:the|your)\s+move\b", re.I),
    re.compile(
        r"\bwithout\s+(?:looking like you(?:'?re)?\s+|making it look like you(?:'?re)?\s+)?"
        r"(?:trying|tried)(?:\s+(?:too|so)\s+hard)?\b",
        re.I,
    ),
    re.compile(r"\bwithout\s+(?:thinking about it too hard|overthinking it|overdoing it)\b", re.I),
    re.compile(r"\bnot\s+(?:trying\s+(?:too|so)\s+hard|overdoing it|overthinking it)\b", re.I),
    re.compile(r"\b(?:you\s+)?don'?t\s+(?:wanna\s+|want to\s+)?look like you(?:'?re)?\s+trying\b", re.I),
    # Pass 10.1 — "not overdressed" family. "overdoing it" is covered above; add the
    # overdress stems. Cut unconditionally (function sees only the response string,
    # no transcript) — false-positive rate is near zero.
    re.compile(r"\b(?:without\s+overdressing|not\s+overdressed)\b", re.I),
]
# SWAP: single-word, context-safe 1:1 replacement.
# Pass 20.1 — "genuinely" as a compliment intensifier ("genuinely strong",
# "genuinely clean"). A Claude-specific AI tic. Gated to a positive-adjective VOCAB via
# lookahead so the adjective stays OUTSIDE the matched span (we swap only the adverb) and
# ordinary uses ("I genuinely don't know", "genuinely curious") are never touched.
_GENUINELY_ADJ = r"strong|good|great|solid|sharp|clean|nice|cool|smart|fire|hard|well|perfect|sick|dope|tight"
# THE PIPELINE'S OWN VOCABULARY, SPOKEN OUT LOUD (board #601/#602). Caught in the first voice
# baseline: "For a dinner date, this is under the floor — you want a casual shirt and chinos at
# minimum." `floor` is our internal name for the occasion gate, and she said it to a user.
#
# THIS IS THE HARDER CLASS OF LEAK. The schema-label screen looks for FIELD NAMES (occasion_fit,
# direction_alignment) and it will never catch this, because these are our words used as ordinary
# English. Now that the pipeline has a vocabulary, its terms can learn to speak.
#
# BOTH HALVES, because prompt-only bans on natural phrases do not hold — that is the whole reason
# the SWAP mechanism exists. The ban is in _PHRASE_SUPPRESSION_TAIL (eura_persona.py, the RENDERED
# one at the Pass 5A.2-tail append). This is the deterministic backstop.
#
# CORRECTION (2026-08-12): this comment used to say the ✗-marker block in eura_coaching_system.py
# "renders nowhere and would have looked like a fix while changing nothing". That is false and it
# has been repeated downstream since — "phrase_suppression" is in _CORE_SECTIONS, so it ships on
# every coaching turn. It is not a decoy; it is the ONLY copy that teaches a replacement for each
# ban, which is the half that keeps a suppression from simply flattening the voice. Both files are
# live and both must be edited. test_ban_list_parity pins that.
#
# SWAP rather than CUT: "under the floor" is a predicate, and cutting it orphans the subject
# ("For a dinner date, this is — you want..."). The replacement has to leave a grammatical sentence,
# and "underdressed" is what a stylist would have said in the first place. Bare, with no
# trailing "for it", so it composes with whatever the sentence already says: "under the floor
# for a wedding" becomes "underdressed for a wedding" rather than "underdressed for it for a
# wedding".
_FLOOR_SPEECH = re.compile(
    r"\b(?:is|are|sits?|sitting|comes?\s+in|lands?)\s+(?:well\s+)?(?:under|below)\s+the\s+floor\b", re.I
)
_PHRASE_SWAP_PATTERNS = [
    (re.compile(r"\b(?:more\s+)?intentional\b", re.I), "put-together"),
    (re.compile(rf"\bgenuinely\b(?=\s+(?:{_GENUINELY_ADJ})\b)", re.I), "really"),
    (_FLOOR_SPEECH, "is underdressed"),
    # The bare noun phrase, for the forms the predicate pattern above does not cover
    # ("that's under the floor for a wedding", "under the floor here").
    (re.compile(r"\b(?:under|below)\s+the\s+floor\b", re.I), "underdressed"),
    (re.compile(r"\bthe\s+occasion\s+floor\b", re.I), "the dress code"),
    (re.compile(r"\boccasion\s+fit\b", re.I), "fit for the occasion"),
    # CRITIC-SPEAK (2026-08-12 founder review). The single most repeated complaint across all three
    # transcript parts, and it is not a schema leak — every one of these is fluent English. It is
    # the register of somebody writing a caption under a runway photo rather than talking to a
    # friend: "it sounds like no one talks like that genuinely."
    #
    # THE VERB IS CAPTURED, NOT ASSUMED, so number agreement survives: "that print IS the best part
    # of this", "the socks ARE the best part of this". Swapping to a fixed string would produce one
    # of those two wrong half the time.
    (
        re.compile(
            r"\b(is|are)\s+carrying\s+(?:the\s+whole\s+(?:thing|fit|look)|this|it|the\s+fit|the\s+look)\b", re.I
        ),
        r"\1 the best part of this",
    ),
    # ANCHORED TO THE END OF THE CLAUSE. "The proportions are doing a lot." is the tic; "the
    # tailoring is doing a lot FOR THE SHOULDERS" is ordinary English and saying something specific.
    # Without the lookahead this fires on both, and a scrub that mangles a good sentence to catch a
    # bad one has made the voice worse in the name of improving it.
    (
        re.compile(r"\b(is|are)\s+doing\s+a\s+lot(?:\s+of\s+work)?(?=\s*[.,;!?]|\s+here\b|$)", re.I),
        r"\1 the strongest part",
    ),
    # THE VERB IS KEPT, not replaced, so give/gives both stay agreeing with their subject:
    # "the boot gives the dark base somewhere to land" -> "the boot gives the dark base balance";
    # "they give the dark base somewhere to land"     -> "they give the dark base balance".
    (re.compile(r"\b(gives?|giving)\s+(.{0,30}?)\s+somewhere\s+to\s+land\b", re.I), r"\1 \2 balance"),
    # The prior session asked for this one by name: "pulling it too formal" -> "making it too formal".
    (re.compile(r"\bpulling\s+it\s+((?:too\s+|a\s+bit\s+)?\w+)", re.I), r"making it \1"),
    # A jazz idiom, and it does not survive being said about a hoodie. Bare "right" so it composes:
    # "you're more in the pocket for today" -> "you're more right for today".
    (re.compile(r"\b(?:right\s+)?in\s+the\s+pocket\b", re.I), "right"),
    # C2 (2026-08-14), AND THE PROVENANCE MATTERS BECAUSE MINE WAS WRONG. The first version of this
    # block said "three families on the founders' list". They are not on the founders' list — I
    # measured them on the fixture, which is a real basis but a different one, and the difference
    # decides what this module is allowed to rewrite.
    #
    # Counted over the baseline's 120 coaching draws: "doing exactly what you need/want" 11,
    # "doing everything" 13, "doing too much" 0, "the one thing missing" 0. The two zeroes were
    # speculative and are gone — an unmeasured swap is pure downside here, another pattern that can
    # mangle ordinary speech on every coaching turn for no observed benefit.
    #
    # "doing everything" IS frequent and is still NOT swapped, because
    # test_pipeline_vocabulary_leak::test_ordinary_language_is_untouched pins it as real speech.
    # That file retires a control only on a founder ruling and says so in its own docstring; I do
    # not have one, and overriding a pinned contract on my own measurement is the wrong trade. It
    # moves to DETECT-only below, which is what this module already does for "across-the-room
    # presence" when the signal is real and no safe replacement exists.
    (
        re.compile(r"\b(is|are)\s+doing\s+exactly\s+what\s+you\s+(?:need|want)\b", re.I),
        # Bare "right" so it COMPOSES with whatever follows. "is right for this" reads well
        # clause-final and badly everywhere else — "doing exactly what you need tonight" became
        # "right for this tonight", which is worse English than the tic it replaced.
        r"\1 right",
    ),
]
# DETECT-ONLY: predicate tics — log, never mutate (cutting mangles grammar).
_PHRASE_DETECT_PATTERNS = [
    # C2 — 13 of the baseline's 120 draws, and deliberately NOT rewritten. See the C2 block above:
    # test_ordinary_language_is_untouched pins this as real speech, and that control is retired only
    # on a founder ruling. Logged so the frequency is visible without this pass mangling a sentence.
    re.compile(r"\b(?:is|are)\s+doing\s+everything\b", re.I),
    re.compile(r"\b(?:keeps it grounded|grounds?\s+it|grounds?\s+the\s+(?:outfit|look))\b", re.I),
    re.compile(r"\b(?:does|do|doing)\s+(?:the\s+)?(?:heavy lifting|(?:real\s+)?work)\b", re.I),
    # Pass 10.1 — noun-subject "X is the move" ("the henley is the move"). The
    # pronoun forms are CUT above; this logs the noun-subject variant for
    # visibility without mutating (cutting the predicate would orphan the subject).
    # Negative lookahead skips the pronoun subjects already handled by the CUT.
    re.compile(r"\b(?!(?:that|it|this|those|these|they)\b)\w+\s+(?:is|are)\s+(?:the|your)\s+move\b", re.I),
    # 2026-08-12: "across-the-room presence". Banned in both prompt copies, DETECT-only here on
    # purpose — it appears as the object of "gives you that ___", and every 1:1 replacement I could
    # write either broke the sentence ("gives you that you can see it from across the room") or
    # swapped one piece of critic-speak for another ("real impact"). A SWAP whose output still
    # sounds like a caption has changed nothing and made the log lie about it. The prompt carries
    # the replacement; this line only makes the leak countable.
    re.compile(r"\bacross[-\s]the[-\s]room\s+presence\b", re.I),
]


def _phrase_cleanup(text: str) -> str:
    """Repair punctuation/whitespace left by CUT excisions."""
    text = re.sub(r"\s+(?:and|but|so|or)\s*([.!?])", r"\1", text, flags=re.I)  # dangling conjunction
    text = re.sub(r"\s*[,—-]\s*([.!?,;])", r"\1", text)  # dangling connector before punct
    text = re.sub(r"\s+([.!?,;])", r"\1", text)  # space before punct
    text = re.sub(r"\s{2,}", " ", text)  # collapse whitespace
    text = re.sub(r"([.!?])[\s.]*\1", r"\1", text)  # doubled terminal punct
    text = re.sub(r"([.!?]\s+)(?:and|but|so)\s+", r"\1", text, flags=re.I)  # leading connector after sentence
    text = re.sub(r"[\s,;:—-]+$", "", text)  # dangling tail
    text = text.strip()
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return text


def scrub_phrase_tics(response: str) -> str:
    """Excise banned phrase-tics and swap banned single words; log (never mutate)
    predicate tics. Pure function, safe on every coaching turn. Returns the
    cleaned response.

    RUNS TO A FIXED POINT, and that is a fix rather than a flourish. Candidates are collected
    against the ORIGINAL text in ONE pass, which is deliberate — it is what lets overlapping CUT and
    SWAP spans be de-duplicated against each other. But a CUT can CREATE a SWAP opportunity the pass
    cannot see: "the jacket is doing a lot without trying." has the tic followed by another tic, so
    the swap's clause-final lookahead does not match; the cut then removes "without trying" and
    leaves "is doing a lot" behind, unswapped, in the finished line. Measured on that exact string.
    So the tic survived precisely when it appeared NEXT TO another tic, which is the common case.

    Bounded at three passes. Every rule here strictly shortens or replaces with a fixed string, so
    it converges immediately in practice; the bound is there so a future rule that happens to feed
    itself cannot spin.
    """
    if not response or not isinstance(response, str):
        return response
    for _ in range(3):
        scrubbed = _scrub_once(response)
        if scrubbed == response:
            return response
        response = scrubbed
    return response


def _scrub_once(response: str) -> str:
    """One collect-and-splice pass. See scrub_phrase_tics for why it is called more than once."""
    try:
        # Detect-only predicate tics — log like detect_capability_leaks.
        detected = [m.group(0) for pat in _PHRASE_DETECT_PATTERNS for m in pat.finditer(response)]
        if detected:
            logger.warning("[PHRASE_TIC_DETECT] %s", detected)

        cands: list[tuple[int, int, str]] = []
        for pat in _PHRASE_CUT_PATTERNS:
            for m in pat.finditer(response):
                cands.append((m.start(), m.end(), ""))
        for pat, repl in _PHRASE_SWAP_PATTERNS:
            for m in pat.finditer(response):
                # EXPANDED AT MATCH TIME, not at splice time. The applier below splices spans by
                # index rather than calling pat.sub(), because that is what lets overlapping CUT and
                # SWAP candidates be de-duplicated against each other — so a `\1` in a replacement
                # would otherwise be written into the response literally. Expanding here keeps the
                # span mechanism intact and lets a swap carry part of what it matched, which is what
                # makes verb agreement survivable ("that print IS", "the socks ARE").
                cands.append((m.start(), m.end(), m.expand(repl)))
        if not cands:
            return response

        cands.sort(key=lambda c: (c[0], -(c[1] - c[0])))
        kept: list[tuple[int, int, str]] = []
        last_end = -1
        for start, end, repl in cands:
            if start < last_end:
                continue
            kept.append((start, end, repl))
            last_end = end

        for start, end, repl in reversed(kept):
            # Case-preserve a SWAP: if the replaced span was capitalized (e.g. a
            # sentence-opening "Genuinely"/"Intentional") and the lowercase replacement
            # would land mid-response, carry the capital over. _phrase_cleanup only fixes
            # the response's first char, not interior sentence starts.
            if repl and response[start : start + 1].isupper() and repl[:1].islower():
                repl = repl[0].upper() + repl[1:]
            response = response[:start] + repl + response[end:]
        return _phrase_cleanup(response)
    except Exception:
        return response  # a scrub regression must never drop the coaching response


def reduce_em_dash_density(response: str) -> str:
    """Pass 15.2 (Phase 1) — DETECT + LOG only. Count em dashes (both — and the
    ASCII -- digraph); when a response carries 2+, log so we can see the
    distribution before writing replacement heuristics. Does NOT mutate yet —
    one em dash per response is fine, the issue is accumulation. Phase 2 will add
    auto-replacement once the logs justify the heuristics. Pure; never raises."""
    if not response or not isinstance(response, str):
        return response
    try:
        n = response.count("—") + response.count("--")
        if n >= 2:
            logger.warning("[EM_DASH_DENSITY] count=%d %r", n, response)
        return response
    except Exception:
        return response


# --------------------------------------------------------------------------- #
# Pass 5C.3 — premature-closure gate (post-gen enforcement of the 5A.2-tail rule  #
# "never say you're done/set/good before accessories are covered — say that's the #
# base"). Prompt-level bans don't hold on Haiku (same lesson as scrub_phrase_tics);#
# this is the deterministic backstop. SWAP (not CUT) → leaves a grammatical close. #
# Anchored to you're/that's + completion so a bare "good" ("that looks good") can't #
# trip it. Gated: only rewrites when the close is genuinely premature (no accessory #
# AND no camera covered, this turn or prior). Reuses scrub's de-overlap + cleanup.  #
# --------------------------------------------------------------------------- #
_CLOSURE_SWAP_PATTERNS = [
    (re.compile(r"\byou'?re\s+(?:all\s+)?(?:done|set|good|there)\b", re.I), "that's the base"),
    (re.compile(r"\bthat'?s\s+(?:you\s+)?(?:all\s+)?(?:done|set|sorted)\b", re.I), "that's the base"),
    # Pass 15.1 — "That's your outfit" / "that's your fit" is the same premature-close
    # claim, routed here (NOT scrub_phrase_tics) because the cut is accessory-gated:
    # this function already returns early when accessories are covered, so the swap
    # only fires when the close is genuinely premature. SWAP → grammatical close that
    # lets the next-turn 5C accessory beat drive.
    (re.compile(r"\bthat'?s\s+your\s+(?:outfit|fit)\b", re.I), "that's the base"),
    # "locked in" / "lock it in" — same premature-close family (leaked on Dev T3/T4,
    # Theo T1). Anchored so the verb sense ("I locked in the loafers") is left alone.
    (re.compile(r"\b(?:you'?re|we'?re|that'?s|it'?s)\s+locked in\b", re.I), "that's the base"),
    (re.compile(r"\block it in\b", re.I), "that's the base"),
]
# Pass 7 (closure-attractor fix) — SEND-OFF farewells. These signal the conversation
# is over ("Have fun tonight", "go kill it"). Unlike the completion-CLAIMS above they
# can't swap to "that's the base" (would double up when the model already said it), so
# they're CUT entirely — excising "Have fun tonight." off "That's the base, Theo. Have
# fun tonight." leaves a clean turn so the next-turn 5C injection can drive accessories.
_CLOSURE_CUT_PATTERNS = [
    re.compile(
        r"\bgo (?:have (?:fun|a (?:good|great) (?:one|night|time))|kill it|get it"
        r"|enjoy yourself|crush it|make some noise)\b[^.!?\n]*[.!?]?",
        re.I,
    ),
    re.compile(r"\bhave (?:fun|a (?:good|great|sick) (?:one|night|time))\b[^.!?\n]*[.!?]?", re.I),
    re.compile(r"[\s,—-]+go\b\.?(?=\s*$)", re.I),  # trailing "— go." / ", go"
]


def defuse_premature_closure(response: str, prior_eura_turns=None, *, camera_active: bool = False) -> str:
    """Defuse premature closes when the outfit isn't actually finished — no accessories
    raised and no camera look covered, neither in `prior_eura_turns` nor this `response`.
    Completion-claims ("you're set") SWAP to "that's the base"; send-off farewells ("Have
    fun tonight", "go kill it") are CUT. Closing right after an accessory line, or with the
    camera on, is legitimate and left alone. Pure; never raises (must not drop the response)."""
    if not response or not isinstance(response, str):
        return response
    try:
        prior = " ".join(prior_eura_turns or [])
        accessories_covered = has_accessory_term(prior) or has_accessory_term(response)
        camera_covered = camera_active or has_camera_invite(prior) or has_camera_invite(response)
        if accessories_covered or camera_covered:
            return response  # the close has earned it

        cands: list[tuple[int, int, str]] = []
        for pat, repl in _CLOSURE_SWAP_PATTERNS:
            for m in pat.finditer(response):
                cands.append((m.start(), m.end(), repl))
        for pat in _CLOSURE_CUT_PATTERNS:
            for m in pat.finditer(response):
                cands.append((m.start(), m.end(), ""))
        if not cands:
            return response

        cands.sort(key=lambda c: (c[0], -(c[1] - c[0])))
        kept: list[tuple[int, int, str]] = []
        last_end = -1
        for start, end, repl in cands:
            if start < last_end:
                continue
            kept.append((start, end, repl))
            last_end = end
        if kept:
            logger.info("[CLOSURE_DEFUSE] defused %d premature-close span(s)", len(kept))
        for start, end, repl in reversed(kept):
            # Capitalize a non-empty swap when it opens the text or a sentence, so a
            # mid-sentence "…boots. that's the base." reads "…boots. That's the base."
            # (mirrors rewrite_assertive_conversational's casing handling). CUTs (repl="")
            # skip this.
            if repl and (start == 0 or (start >= 2 and response[start - 2 : start] in (". ", "! ", "? "))):
                repl = repl[0].upper() + repl[1:]
            response = response[:start] + repl + response[end:]
        return _phrase_cleanup(response)
    except Exception:
        return response


# --------------------------------------------------------------------------- #
# A3 capability-leak detector (detection-only backstop)                        #
# --------------------------------------------------------------------------- #
# Prompt-only bans leak (the "your X" ban above is the precedent), so A3
# (camera-reach) gets a deterministic detector that
# LOGS — never rewrites. Clause-level rewriting is error-prone (unlike the
# noun-phrase swap above); enforcement is gated on the measured leak rate. The
# match objects are the offending phrase only — the leak class is offering a
# capability voice cannot fulfill (reaching for the camera).

# RETIRED 2026-07-13 (Eura-invokes-camera). This flagged "show me" / "take a photo" as a capability
# leak because Eura genuinely COULDN'T open the camera — offering it dead-ended and made her look
# broken on her own suggestion. She can now: she emits [LOOK], the camera opens on the phone, and
# the user shoots. So these are supported behaviour, not leaks, and flagging them would spam the
# warning log and poison the build-loop's capability_leak metric with her intended behaviour.
#
# Kept as an empty list rather than deleted: detect_capability_leaks is the shared A3/A9 detector
# (the MCP build loop reuses it rather than reimplementing), so the seam stays for the NEXT
# genuinely-unsupported reach we need to catch — e.g. a closet surface, which still doesn't exist.
_CAMERA_REACH_PATTERNS: list = []


def detect_capability_leaks(response: str) -> list[dict]:
    """Flag camera-reach (A3) framings in Eura's output. Returns a list of
    {"category", "match"} and logs them so the A-regression pass can measure
    the leak rate. Detection only — never rewrites.
    Pure read; never raises into the caller."""
    if not response or not isinstance(response, str):
        return []
    leaks: list[dict] = []
    try:
        for category, patterns in (("camera_reach", _CAMERA_REACH_PATTERNS),):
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
