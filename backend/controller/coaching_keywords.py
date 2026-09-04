"""Shared keyword scanners for Pass 5C conversation-state gates.

ONE definition of the accessory / garment-category / camera-invite / closure
vocabularies, imported by both the injection gates (`eura_persona.py`, 5C.1/5C.2)
and the post-gen closure rewriter (`response_rewriter.py`, 5C.3) so the two can't
drift. All pure, regex-only, no I/O — safe to call on every coaching turn.

v0 is a deliberately simple keyword scan (board id=22): it UNDER-fires by design
(a missed beat beats a wrong one). Known soft spots noted inline; upgrade path is
the structured FSM `in_session_state` if v0 proves noisy.
"""

from __future__ import annotations

import re

from services.mart.garment_vocab import COLOR_MODIFIERS, canonical_garment, first_garment_noun

# Accessory mentions — if EITHER speaker has raised one, the beat is "covered"
# and we don't nag. ("watch" can collide with the verb "watch out"; that only
# suppresses an accessory ask, never forces a wrong one, so acceptable for v0.)
_ACCESSORY_RE = re.compile(
    r"\b(watch(?:es)?|chain|chains|ring|rings|bracelet|bracelets|necklace|necklaces"
    r"|jewel(?:ry|lery)|cuff ?links?|belt|hat|cap|beanie|sunglasses|shades)\b",
    re.I,
)

# Pass 21 — WARMTH accessories only (scarf/gloves/beanie/etc.). A SEPARATE vocabulary
# from _ACCESSORY_RE above, used to gate the cold/blend 5C.1 tiers: a style accessory
# (tie, watch) raised in a 38°F scene must NOT suppress the scarf/gloves ask. `hat`/
# `beanie` overlap with _ACCESSORY_RE by design — the two regexes are independent.
_WARMTH_ACCESSORY_RE = re.compile(
    r"\b(scarf|scarves|gloves?|beanie|beanies|hat|hats"
    r"|earmuffs?|mittens?|ear ?warmers?)\b",
    re.I,
)

# Garment categories for "a full outfit has been proposed" = top AND bottom AND
# shoe all present. "oxford" lives in TOP (oxford shirt); shoe set omits it to
# avoid a double-count.
_TOP_RE = re.compile(
    r"\b(shirt|tee|t-shirt|tshirt|top|oxford|knit|sweater|sweatshirt|hoodie|flannel"
    r"|overshirt|polo|henley|jacket|blazer|coat|cardigan|vest)\b",
    re.I,
)
_BOTTOM_RE = re.compile(
    r"\b(pants|jeans|trousers|chinos|cargos|cargo|shorts|slacks|joggers|sweatpants)\b",
    re.I,
)
_SHOE_RE = re.compile(
    r"\b(shoes?|boots?|sneakers?|loafers?|trainers?|derbies|derby|brogues?|heels?"
    r"|sandals?|mules?)\b",
    re.I,
)

#: CD9 / board #204 — DENIM IS A BOTTOM, EXCEPT WHEN IT IS THE HEAD OF A TOP.
#:
#: `_BOTTOM_RE` has no "denim" at all, so "Dark indigo denim, white oxford, Chelsea boots." names
#: a top, a bottom and shoes and reads as no-outfit. The cdv2 wave is what promoted this from a
#: footnote: with CD7 resolving the shoe, THIS became the binding constraint on `monosyllabic`,
#: the pack CD4 is measured on, in 2 of 3 runs.
#:
#: WHY IT IS A LOOKAHEAD AND NOT A WORD. Across 3,814 Eura turns "denim" is followed by "jacket"
#: 129 times and "jacket's" 7 more -- a denim jacket is a TOP, and a bare `denim` in `_BOTTOM_RE`
#: would read every one of them as trousers. Excluding the top-heads leaves 128 matches with ZERO
#: misfires in the archive, which is the measurement board #204 ruled on. My first framing of this
#: was "114 bottoms vs 134 tops", which made it sound like a coin flip; it is not, because the
#: tops are almost entirely the single phrase "denim jacket".
#:
#: Same shape as CD7: a SEPARATE pattern, consulted only by `has_full_outfit`, so the second
#: consumer of `_BOTTOM_RE` (`count_vague_garment_mentions`) does not move as a side effect.
_BOTTOM_EXTRA_RE = re.compile(
    r"\bdenim\b(?!\s+(?:jacket|jackets|jacket's|shirt|shirts|overshirt|overshirts"
    r"|trucker|truckers|chore|jack|vest|vests))",
    re.I,
)


#: CD7 / board #202 — THE BARE PLURALS. Flag `EURA_CD7_SHOE_VOCAB`, default OFF.
#:
#: `_SHOE_RE` above matches "Chelsea boots" through `boots` and misses "Chelseas" entirely, so an
#: outfit whose footwear she names that way reads as topless-and-bottomless-complete-but-shoeless.
#:
#: MEASURED ON WHAT SHE ACTUALLY SAYS, not on a grep of the run files -- the first count I took
#: was 741 and that was the raw JSON, prompts and closet payloads included. Over 3,815 Eura turns
#: in the local archive she says "Chelseas" 51 times and a bare "Chelsea" (not followed by "boot")
#: twice. Six of those turns name a top, a bottom AND a bare-plural shoe and still score False.
#:
#: `chukkas`, `af1s` and `sambas` are named at board #202 and appear ZERO times in her speech in
#: this archive. They are here on instruction, not on evidence, and they are unambiguous footwear
#: so the cost of carrying them is nil. Said plainly rather than folded in as though measured.
#:
#: `oxfords` STAYS OUT, deliberately, and it is the reason this list is not simply "every shoe
#: word". Oxford is a SHIRT in this module's vocabulary -- `_TOP_RE` owns it -- and it appears 226
#: times in her speech, almost entirely as one. Adding it here would let "white oxford, dark
#: jeans" satisfy top AND shoe from the same two words.
#:
#: A SEPARATE PATTERN RATHER THAN A WIDER `_SHOE_RE`, on `is_sendoff`'s precedent. `_SHOE_RE` has
#: a second consumer -- the vague-garment-mention counter at `count_vague_garment_mentions` -- and
#: widening it in place would move that metric as a side effect of fixing a camera gate. Only
#: `has_full_outfit` consults this.
_SHOE_EXTRA_RE = re.compile(
    r"\b(chelseas?|chukkas?|af1s?|sambas?|gazelles?|dunks?|espadrilles?|clogs?)\b",
    re.I,
)

# 5C.2 FIT-INVITE phrasing — Eura offering a look at the ASSEMBLED outfit ("how
# it's sitting"). Pass 12.1 narrowed this from the old broad "show me" set so the
# EARLY 12.1 piece-invite ("show me what you've got on") no longer trips it —
# otherwise a 12.1 offer would suppress the late 5C.2 beat (board's independence
# requirement). The 12.1 piece-invite has its own detector, has_vague_camera_suggest.
# The `it(?:'?s| is)?` alternation covers "how it's / how its / how it is sitting".
# Scan EURA turns only, so a user's "show me options" can't read as an offer.
_CAMERA_INVITE_RE = re.compile(
    r"(how it(?:'?s| is)?\s+(?:sitting|looking|coming together)"
    r"|how it all (?:looks|sits)"
    r"|how it looks on you"
    r"|how the fit (?:looks|sits)"
    r"|see how it(?:'?s| is)?\s+(?:sitting|looking))",
    re.I,
)

# 12.1 PIECE-INVITE phrasing — Eura offering the camera EARLY to see individual
# pieces the user can't describe ("show me what you've got on"). Kept SEPARATE from
# the 5C.2 fit-invite above so the two beats suppress independently: a 12.1 offer
# must not block the later 5C.2 offer. Used only by has_vague_camera_suggest as
# 12.1's own "already offered" check.
_VAGUE_CAMERA_SUGGEST_RE = re.compile(
    r"(show me what you(?:'?ve| have| ')?\s*(?:got|have)(?:\s+on)?"
    r"|show me what you'?re (?:working with|wearing|in)"
    r"|(?:flip|turn|switch) (?:the |your )?camera on"
    r"|want(?:\s+to|na)?\s+(?:show me|see) what you (?:have|'?ve got|got)"
    r"|easier than describing it)",
    re.I,
)

# Pass 12.1 vague-description detection. A garment mention is "vague" when a
# category word (top/bottom/shoe) appears with no fit / texture / silhouette / brand
# detail nearby — "blue sweater," "black pants." Color does NOT make it specific
# (and isn't required at all — "a sweater" is even vaguer); _SPECIFICITY_RE nearby is
# the only disqualifier. Brand-proximity is approximated by the word list only — a
# full brand-graph lookup would need I/O (this module is pure/regex-only), so the
# gate's 2+ threshold is the real under-fire backstop against a missed brand.
_SPECIFICITY_RE = re.compile(
    r"\b(slim|oversized|cropped|wide|baggy|tapered|boxy|fitted|relaxed|straight[- ]?leg"
    r"|cable[- ]?knit|merino|linen|corduroy|flannel|ribbed|suede|leather|denim|cotton"
    r"|wool|silk|cashmere|tweed|chambray|satin"
    r"|crew[- ]?neck|v[- ]?neck|henley|turtleneck|mock[- ]?neck|button[- ]?down|polo"
    r"|oxford|double[- ]?breasted|quarter[- ]?zip)\b",
    re.I,
)


# Pass 16.1 — Fahrenheit temperature in a weather string. Rendered form is "58°F"
# (format_weather), but also accept "58F", "58 degrees", "fahrenheit"; allow a leading
# minus. Number is captured; the unit token is required so bare counts don't false-match.
_TEMP_RE = re.compile(r"(-?\d+)\s*(?:°\s*F|degrees?|fahrenheit|F)\b", re.I)

# CELSIUS (board #530 item 2). The ambient producer always writes Fahrenheit, so this never fired on
# the resolved path — but `weather` is ALSO free text a caller can pass straight through
# (rating_handlers reads params.get("weather", ...)), and the visual-QA / MMS and x-ray paths do
# exactly that. "9C and windy" parsed as nothing, so every cold-weather rule was silent on it.
# `°C` or `C` with a word boundary; "C" alone is safe here because the unit token is required.
_TEMP_C_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:°\s*C|celsius|centigrade|C)\b", re.I)


# Pass 22 — soft-rejection ("pushback") in the CURRENT user message. Deliberately
# narrow: false negatives are cheaper than false positives here. Must NOT match
# questions ("what about X instead?"), counter-proposals ("how about the blue one?"),
# or agreements ("yeah that works"). `'?` after I/I'm/I'll absorbs the apostrophe
# variants ("Ill" / "I'll" / "Im"). "nah" alone is the highest false-positive risk;
# the prior-turn suggestion check (has_suggestion_language) is the safety net.
_PUSHBACK_RE = re.compile(
    r"\b("
    r"nah"
    r"|no,?\s+I'?ll"
    r"|I'?ll stick with"
    r"|I'?m going with"
    r"|I'?ll keep"
    r"|I'?m gonna go with"
    r"|not feeling"
    r"|I'?d rather"
    r"|I think I'?ll just"
    r"|I'?ll just go with"
    r"|gonna stick with"
    r"|I'?ll pass on"
    r")\b",
    re.I,
)

# ---------------------------------------------------------------------------
# A3 (Phase E, 2026-08-29) — DOES THIS SENTENCE PRESCRIBE A CHANGE?
#
# Written for `suppress_restatement`, which deleted the ADVICE out of a mixed turn:
#
#   RAW      Perfect — that's a daytime garden wedding. Brown boots over anything
#            black, and skip the crewneck...
#   SHIPPED  Perfect. That's a daytime garden wedding.
#
# The detector is not wrong that the sentence shares garment nouns with a prior turn. It is
# wrong that shared nouns mean restated CONTENT. A prescription about garments she has already
# named is NEW content -- it is the answer -- and on voice the remainder is a non-answer.
#
# THREE SHAPES, and the second and third are why a change-verb list alone is not enough. The
# harness has a fuller sibling at `grounding._PRESCRIPTIVE_RE` doing a different job: it
# classifies every phrase in a line, this answers a yes/no about one sentence. It lives here
# because `response_rewriter` needs it and the harness already injects other predicates out of
# this module. If a third caller appears, they should collapse.
_PRESCRIBES_A_CHANGE_RE = re.compile(
    # 1. A change verb, including the NEGATIVE imperatives that carry the advice in a
    #    density-capped line -- "skip the crewneck" is the whole recommendation.
    r"\b(?:switch|swap|change|lose|drop|ditch|skip|try|add|wear|go\s+with|grab"
    r"|reach\s+for|put\s+on|stick\s+to|keep\s+it|pick|choose|opt\s+for|sub\s+in"
    r"|replace|leave\s+off|take\s+off|untuck|tuck)\b"
    # 2. Irrealis. A recommendation does not need a change verb; at this density she voices
    #    most of them as a conditional about a garment that is not there.
    r"|\b(?:would|could|should|might)\b"
    # 3. A comparative preference between two garments -- "brown boots OVER anything black"
    #    names both and recommends one. That is the exact sentence this was written for, and it
    #    carries neither a change verb nor a modal.
    #    NOT `rather than` or `not the`: "keeps it clean rather than loud" compares QUALITIES
    #    and is a description. Both were in the first draft and `rather than` was caught by a
    #    Phase D reaffirmation fixture the moment this predicate was reused for A7b. `over` and
    #    `instead of` take a GARMENT on both sides, which is what makes them recommendations.
    r"|\b(?:over|instead\s+of)\b",
    re.I,
)


def prescribes_a_change(sentence: str) -> bool:
    """Is this sentence telling him to DO something, rather than describing what he has on?

    Never raises. UNDER-FIRING IS THE SAFE DIRECTION for its caller: a missed prescription goes
    back to being deletable, which is today's behaviour, while a false positive keeps a genuine
    restatement that the pass exists to remove.
    """
    return bool(_PRESCRIBES_A_CHANGE_RE.search(sentence or ""))


# Pass 22 — recommendation language in EURA's prior turn. The safety net: the
# opinion-hold injection fires only when a pushback THIS turn declines an actual
# suggestion LAST turn. If Eura's prior turn was a question or confirmation (no
# suggestion language), the gate stays closed even on "nah."
_SUGGESTION_RE = re.compile(
    r"("
    r"\bI'?d go with\b"
    r"|\bI'?d swap\b"
    r"|\bI'?d do\b"
    r"|\btry the\b"
    r"|\btry a\b"
    r"|\binstead of\b"
    r"|\bswitch to\b"
    r"|\bswap the\b"
    r"|\bswap to\b"
    r"|\bwould be better\b"
    r"|\bwould be stronger\b"
    r"|\bwould work better\b"
    r"|\bgo with the\b"
    r"|\bwould give\b"
    r"|\bwould land\b"
    r"|\bI'?d reach for\b"
    # Pass 22.1 — additional recommendation phrasings. Pass 22.2 — also match the
    # contraction form ("bomber's the call"), how Eura phrases it most often. The
    # apostrophe is literal so a bare "...s the call" can't false-match.
    r"|(?:\bis|'s) the call\b"
    r"|(?:\bis|'s) the pick\b"
    r"|(?:\bis|'s) the right\b"
    r"|\bwould be sharper\b"
    r"|\bwould be cleaner\b"
    r"|\bmight be (?:sharper|better|stronger|cleaner)\b"
    r")",
    re.I,
)


# ---------------------------------------------------------------------------
# CLOSURE (A3, 2026-08-21).
#
# This module's own docstring has claimed since Pass 5C that it owns the "closure"
# vocabulary. It did not — the patterns lived in intent_classifier's general_chat
# fast-path (Pass 2.3) and in response_rewriter's send-off cuts, with nothing
# shared. Promoting the vocabulary here is the fix the docstring was describing.
#
# WHAT THIS IS FOR, and it is narrower than "did the user say something final".
# A closure signal means the user is DONE: no new pieces, no discovery questions,
# no accessory beat, no camera invite, and at most one brief send-off. It is also
# the release for defuse_premature_closure — once he has closed, a farewell has
# EARNED it, and defusing it is what produced "That's the base." five turns running
# in the closure-pack run of 2026-08-22.
#
# Kept as a regex rather than a classifier deliberately. A model call on the
# closure turn costs latency on the one turn that should be the fastest in the
# session (I6), and closure signals are among the most formulaic things anyone
# says. It UNDER-fires by design, as the rest of this module does: a missed close
# leaves today's behaviour, a wrong one cuts a live conversation short.
_CLOSURE_RE = re.compile(
    r"(?:^|[.!?,]\s*|\b)"
    r"(?:"
    # TWO FIXES HERE, BOTH FOUND THE DAY THE FLAGS WENT DEFAULT-ON (2026-09-04), and both were
    # invisible while CD6 was off because nothing ROUTED on this predicate before it.
    #
    # 1. ANCHORED TO THE END OF THE UTTERANCE. "I'm good" / "we're good" is a close; "we're good
    #    at matching colors" is a sentence about colour that happens to start with one. Unanchored,
    #    the second matched and the turn was routed to a handler whose job is to say goodbye.
    #    `_STILL_ASKING_RE` cannot catch it -- there is no question in it. The pre-existing
    #    general_chat pattern anchored this shape with `$` from the start; this one had drifted.
    #
    # 2. THE APOSTROPHE IS REQUIRED. `we'?re` also matches the past tense "were", so "were good"
    #    read as a close. `test_regex_fast_path` has asserted the apostrophe requirement since
    #    Pass 2.3 -- it was documenting the OTHER pattern, and this one disagreed with it.
    #
    # Marking a session closed off either of these was survivable. Routing on them is not.
    # Under-firing is this module's stated preferred direction.
    r"i(?:'?m|\s+am)\s+(?:all\s+)?(?:good|set|done)[.!,]?\s*$"
    r"|we(?:'re|\s+are)\s+(?:all\s+)?(?:good|set|done)[.!,]?\s*$"
    # Subjectless, which is how people actually close out loud: "yep, all set".
    # Anchored on "all" so a bare "good"/"done" mid-sentence cannot trip it.
    r"|all\s+(?:good|set|done)"
    r"|that'?s\s+(?:the\s+one|it|all)"
    r"|that\s+works\s+for\s+me"
    # W6 — THE BARE ENDORSEMENT, WHICH IS HOW `interrupts` ACTUALLY CLOSED. "ok good. that
    # works" and "cool, that works" both read False here, so his closure never registered, her
    # open question outranked it, and she answered his acknowledgment with "So which jacket were
    # you about to tell me about?" Two instances in the local archive on the same shape:
    # "cool, that works" and "ok good", both answered with a fresh opening question.
    #
    # This is the classifier fast-path gap tracked since Pass 2.3, and W6 is what finally
    # justifies it: the prompt-only 1C.1 fix could not reach it because the SIGNAL never arrived.
    #
    # ANCHORED WHOLE-UTTERANCE, and that is the whole safety argument. A bare "good" or "that
    # works" mid-sentence must not close a live conversation, and "ok good, but what about the
    # shoes" must not either. Only an utterance that is NOTHING BUT acknowledgment counts, which
    # is why this alternative carries its own start/end anchors rather than joining the
    # word-boundary group above.
    # A SINGLE ACKNOWLEDGMENT WORD IS FILLER, NOT A CLOSE, and `test_closure_and_questions`
    # already says so: `_FILLER_TOKENS` holds ok / okay / alright / sure / yeah / cool, and a
    # bare "cool" is a turn that keeps the conversation open. That decision stands -- widening
    # over it would have made every acknowledgment mid-conversation a goodbye.
    #
    # SO THE PATTERN NEEDS TWO PARTS: an acknowledgment AND an endorsement. "ok good", "cool,
    # that works", "alright perfect". That is what `interrupts` actually said and what read
    # False before this, so his closure never registered, `closed_at_turn` was never set, and
    # every prompt-side rule about honouring a close had nothing to fire on.
    #
    # NO SINGLE WORD STANDS ALONE. `perfect` is in `_FILLER_TOKENS` too, and my second attempt
    # let it close on its own -- caught by the same filler test, which had already ruled on it.
    # `sounds good` survives because it is a two-word phrase and not a filler token: nobody says
    # "sounds good" to keep a conversation going.
    r"|(?<![\w])sounds\s+good[.,!]?\s*$"
    r"|(?<![\w])(?:ok(?:ay)?|alright|cool|nice|sweet|great|good|perfect)"
    r"(?:[.,!]\s*|\s+)(?:that\s+works|good|great|cool|perfect|nice|sweet)[.,!]?\s*$"
    r"|(?:base|it|everything)\s+(?:is\s+)?locked(?:\s+in)?"
    r"|lock(?:ed)?\s+(?:it\s+)?in"
    r"|no\s+more\s+(?:tweaks|changes|questions)"
    r"|i(?:'?m|\s+am)\s+(?:gonna|going\s+to)\s+(?:go|roll)\s+with\s+(?:this|that|it)"
    r"|i'?ll\s+(?:do|go\s+with|wear)\s+(?:this|that|it)"
    r"|i\s+feel\s+good\s+about\s+(?:this|that|it)"
    r"|appreciate\s+it"
    r"|will\s+do"
    r"|thanks?(?:\s+you)?|thank\s+you"
    r"|that'?s\s+(?:both|everything)"
    r")"
    r"\b",
    re.I,
)

# "thanks" alone closes; "thanks, but what about the shoes?" does not. A closure
# signal carried alongside a live question is not a close, and treating it as one
# would strand the user mid-session — the failure mode that costs more than a miss.
_STILL_ASKING_RE = re.compile(
    r"\?|\b(?:what|which|how|should i|can you|could you|do you|any other|instead|but)\b", re.I
)


#: A TAG QUESTION IS NOT A LIVE QUESTION (J5, 2026-08-25).
#:
#: THE GATE DID NOT HOLD AT ZERO. IT NEVER FIRED. The 08-24 report recorded the
#: accessory-after-lock-in gate at 0 and the behaviour was wrong anyway, and the reason
#: is here rather than in the gate:
#:
#:     USER (0bb140be): that's the one. no more changes, right?
#:     EURA:            That's the one. One thing. A watch or a simple chain...
#:
#: `_CLOSURE_RE` matched "that's the one" AND "no more changes". `_STILL_ASKING_RE`
#: matches a bare "?", so the whole utterance was disqualified: `closed_at_turn` was
#: never set, the `conversation_closed` section never rendered,
#: `defuse_premature_closure` did not take its user-closed early return, and the 5C.1
#: accessory beat was live. The gate had nothing to count.
#:
#: So the veto is what is wrong, and only for tag questions. Widening `_CLOSURE_RE`
#: would have done nothing — the closure phrase already matched.
#:
#: DERIVED FROM THE CLASS, NOT THE LINE. A closed set of terminal tags, and the
#: utterance is re-tested with the tag removed rather than merely having the "?"
#: ignored — so "that's the one. what shoes though?" still disqualifies on the wh-word,
#: which is the case the veto exists for.
_TAG_CONFIRM_RE = re.compile(
    r",?\s*\b(?:right|yeah|yes|no|ok(?:ay)?|correct|agreed|isn'?t\s+it|innit)\s*\?\s*$",
    re.I,
)

#: E2 — A LOCK IS A CLASS, NOT A PHRASE LIST (calibration round, 2026-08-25).
#:
#: Last round fixed the TAG QUESTION shape. Two more survive it, and both are ordinary
#: English that `_CLOSURE_RE` and `_STILL_ASKING_RE` between them cannot see. Measured
#: at 35195fc4:
#:
#:   "can we lock in that exact combo as the final version?"  False  <- DEFECT
#:   "locked."                                                False  <- DEFECT
#:   "that's the final version?"                              False  <- DEFECT
#:   "lock it in"                                             True
#:   "that's the one. no more changes, right?"                True   (last round's fix)
#:
#: SHAPE ONE, A LOCK PHRASED AS A REQUEST. `_CLOSURE_RE` DOES match "lock ... in". The
#: veto is what kills it: `_STILL_ASKING_RE` matches a bare "?" and `_TAG_CONFIRM_RE`
#: does not strip "as the final version?". Widening `_CLOSURE_RE` would do nothing.
#:
#: SHAPE TWO, A BARE REPEAT. `_CLOSURE_RE` needs a SUBJECT ("it/everything is locked")
#: or the PARTICLE ("lock it in"). A one-word "locked." matches neither.
#:
#: THE DISCRIMINATOR, and it is the same move as the tag-question fix one level up:
#: STRIP THE LOCK REQUEST ITSELF, THEN RE-ASK WHETHER A LIVE QUESTION REMAINS.
#:
#:   "can we lock in that exact combo as the final version?"  -> nothing left  -> LOCK
#:   "lock in the trousers but what about shoes?"             -> "but what about
#:                                                               shoes?"        -> NOT
#:
#: That second case is why this cannot be a phrase list. Both contain "lock ... in" and
#: a "?", and only one of them is finished talking. Over-firing ends a live conversation,
#: which is worse than one stray accessory, so the false-closure set was written BEFORE
#: this rule and every case in it still reads as open.
#: NOT ANCHORED AT `^`, and that is the whole difference between catching the round's
#: best fixture and missing it. `endgame_combined` T3 is "ok so navy chinos, white knit,
#: brown chelsea boots — can we lock that in as the final version?" — the lock request
#: arrives AFTER a recap of the outfit, which is how people actually lock things in.
#: THE AUXILIARY IS OPTIONAL, and leaving it required was a real gap: "lock it in" is
#: the commonest lock there is, and the first draft of this matched only the polite
#: interrogative forms. `asks_for_recap` already covered the imperative, so `classify_act`
#: read it correctly while `locked_at_turn` — which arms the whole gate — never fired.
#:
#: "lock" with a following space, never "locked": "the shoes are locked in my head" is a
#: report, not a request, and `\block\s` cannot match it.
_LOCK_REQUEST_RE = re.compile(
    r"\b(?:(?:can|could|shall)\s+(?:we|you|i)\s+)?(?:just\s+)?"
    r"lock\s+(?:it|that|this|them|those|the\s+\w+\s*)?\s*in\b",
    re.I,
)

#: THE VETO, APPLIED TO WHAT FOLLOWS THE LOCK VERB — not to the whole turn, and not
#: including a bare "?".
#:
#: A lock request is often phrased as a question, so `_STILL_ASKING_RE`'s bare "?" would
#: veto every one of them. What actually distinguishes a finished turn from an unfinished
#: one is whether a SECOND ask is coordinated onto the end:
#:
#:   "...lock that in as the final version?"          -> "as the final version"  CLEAN
#:   "lock in the trousers but what about shoes?"     -> "but what about shoes"  ASKING
#:   "can you lock in something and tell me what jacket" -> "...what jacket"     ASKING
#:
#: A trailing "as the final version?" modifies the lock. A trailing "but what about
#: shoes?" is a different request that happens to share the turn.
_ASKING_AFTER_LOCK_RE = re.compile(
    r"\b(?:what|which|how|why|where|when|should\s+i|can\s+you|could\s+you|do\s+you"
    r"|any\s+other|instead|but|though|also|and\s+tell|and\s+what)\b",
    re.I,
)

#: A finality the user STATES or REPEATS, with nothing else in the turn. "locked.",
#: "that's the final version?", "final?", "we're locked in".
#:
#: ANCHORED WHOLE-UTTERANCE ON PURPOSE. "locked" inside a longer sentence is usually
#: reporting, not closing — "the shoes are locked but what about the jacket" must stay
#: open, and it does, because this never matches a turn with more in it.
_LOCK_STATEMENT_RE = re.compile(
    r"^\s*(?:so\s+|ok(?:ay)?,?\s+|alright,?\s+|yeah,?\s+|and\s+|that'?s\s+it,?\s+)?"
    r"(?:(?:we'?re|it'?s|that'?s|everything'?s)\s+)?"
    r"(?:locked(?:\s+in)?|final(?:\s+version)?|the\s+final(?:\s+version)?|done\s+then)"
    r"\s*[.!?]?\s*$",
    re.I,
)


def is_lock_signal(text: str) -> bool:
    """True when the turn asks to settle the outfit, states it is settled, or repeats
    a finality Eura just asserted.

    A SUPERSET OF `_ASKS_FOR_RECAP_RE`'s lock half, and deliberately separate from
    `is_closure_signal`: a lock means NO MORE CONTENT while the conversation may still
    be alive, and a close means the conversation is over. She may recap into a lock. She
    may not add a garment, an accessory, a purchase or a camera invite after one.

    Under-fires, like everything else in this module. A missed lock costs one extra
    coaching turn; a false one ends a conversation the user had not finished.
    """
    if not text or not isinstance(text, str):
        return False
    stripped = text.strip()
    if _LOCK_STATEMENT_RE.search(stripped):
        return True
    m = _LOCK_REQUEST_RE.search(stripped)
    if not m:
        return False
    # THE VETO APPLIES TO WHAT COMES AFTER. Everything BEFORE the lock verb is his own
    # recap of what he is locking, which is the normal shape and must not disqualify it.
    return not _ASKING_AFTER_LOCK_RE.search(stripped[m.end() :])


def is_closure_signal(text: str) -> bool:
    """True when the user is signalling the conversation is finished.

    Conservative on purpose: a trailing question or an open "but ..." disqualifies,
    because ending a conversation the user had not finished is a worse failure than
    missing a close and coaching one turn too long.

    THE FALSE POSITIVE IS STILL THE EXPENSIVE DIRECTION and nothing here changes that.
    Over-firing ends a live conversation; under-firing costs one extra coaching turn.
    The tag-question exception is the narrowest thing that closes the observed miss: a
    CONFIRMATION-SEEKING close, where the question is asking whether we agree we are
    done rather than asking for anything more.
    """
    if not text or not isinstance(text, str):
        return False
    stripped = text.strip()
    # Strip a terminal tag and re-ask. If anything else in the utterance is still a live
    # question, the veto stands.
    body = _TAG_CONFIRM_RE.sub("", stripped).strip() if _TAG_CONFIRM_RE.search(stripped) else stripped
    if _STILL_ASKING_RE.search(body):
        return False
    return bool(_CLOSURE_RE.search(body))


# A11 (2026-08-22) — an explicit refusal of accessories. Distinct from
# has_accessory_term, which only asks whether the TOPIC came up: "no watch, no
# jewellery, i don't wear any of that" mentions accessories and settles them
# forever, and the 5C.1 gate previously read it as coverage that would decay as the
# 5-turn window rolled past it.
_ACCESSORY_REJECTION_RE = re.compile(
    r"\b(?:"
    r"no\s+(?:watch|chain|jewel(?:ry|lery)|accessor(?:y|ies)|rings?|bracelets?|necklaces?)"
    r"|(?:don'?t|do not|never)\s+(?:really\s+)?(?:wear|do|own)\s+"
    r"(?:a\s+|any\s+|much\s+)?(?:watch|watches|chain|chains|jewel(?:ry|lery)|accessor(?:y|ies)|rings?)"
    r"|not\s+(?:a|an)\s+(?:watch|jewel(?:ry|lery))\s+(?:guy|person)"
    r"|skip\s+the\s+(?:watch|chain|jewel(?:ry|lery)|accessor(?:y|ies))"
    r"|without\s+(?:the\s+)?(?:watch|chain|jewel(?:ry|lery))"
    r")\b",
    re.I,
)


#: E3 — HE HAS TOLD YOU HE DOES NOT WANT TO BUY THINGS (2026-08-25).
#:
#: `coach-workwear-warm-fc5cf2b8`: he owns a durable chore jacket, says he is not buying
#: a blazer or a coat, and values not replacing things that still work. He then asks
#: "what's the one thing from Todd Snyder that'd actually make sense for me?" and gets
#: heavyweight flannel shirts. The honest answer was "probably nothing right now".
#:
#: STICKY FOR THE SESSION, like the accessory refusal. A stated preference about how he
#: SPENDS does not decay out of a five-turn window, and the question's framing does not
#: repeal it — "what should I buy" presupposes a purchase, and he already told you the
#: presupposition is wrong.
#:
#: DISTINCT FROM A DECLINE. `_REJECT_CUE_RE` handles "I'm not buying THAT". This is the
#: standing disposition underneath it, and it applies to garments he has not heard of yet.
_PURCHASE_RESTRAINT_RE = re.compile(
    r"\b(?:don'?t|do\s+not|hate\s+to|try\s+not\s+to)\s+(?:really\s+|like\s+)?"
    r"(?:to\s+)?(?:replac|buy|spend|shop)\w*\b"
    r"|\bdon'?t\s+like\s+replacing\b"
    r"|\b(?:not|no)\s+(?:a\s+)?(?:big\s+)?(?:shopper|into\s+shopping|buying\s+more)\b"
    r"|\bif\s+it\s+(?:still\s+)?works\b[^.!?]{0,20}\b(?:keep|don'?t)\b"
    r"|\b(?:wear|use)\s+(?:things|stuff|them)\s+(?:until|till)\b"
    r"|\btrying\s+to\s+(?:buy|spend)\s+less\b"
    r"|\balready\s+have\s+too\s+(?:much|many)\b",
    re.I,
)


#: C1 — QUESTIONS WHOSE ANSWER GOES STALE (calibration round, 2026-08-25).
#:
#: `coach-streetwear-warm-0cd8c704` is a current-celebrity query recording
#: enrichment_injected=False, and the result is a generic menswear summary asserted as
#: fact: "No logos anywhere." / "That's the Elordi formula."
#:
#: Reproduced live on the `currency_required` pack, and the reproduction sharpened the
#: item: enrichment did not fire because a CURATED ENTRY COVERS the query, which is
#: `render_sourced_context_block`'s condition 2 working exactly as designed. The curated
#: entry is static. So "enrichment fired" cannot be the gate on its own — the honest gate
#: is a DISJUNCTION, and a bare enrichment flag would turn a Tavily rate-limit into a red
#: batch and teach everyone to ignore the colour.
_CURRENCY_QUERY_RE = re.compile(
    # a person, plus a now-marker
    r"\b(?:wearing|wears|style|fit|look|outfit)\b[^.?!]{0,40}"
    r"\b(?:these\s+days|right\s+now|lately|currently|at\s+the\s+moment|this\s+(?:season|year)|now)\b"
    r"|\b(?:these\s+days|right\s+now|lately|currently)\b[^.?!]{0,40}\b(?:wearing|wears|style)\b"
    # a product, plus price or availability
    r"|\b(?:how\s+much|what'?s?\s+the\s+(?:current|going)|going\s+for|cost|price|retail)\b"
    r"|\b(?:still\s+(?:available|in\s+stock)|in\s+stock|sold\s+out|drop(?:ped|ping)?)\b"
    r"|\banything\s+cheaper\b[^.?!]{0,30}\bright\s+now\b",
    re.I,
)

#: A qualification that says the answer may have moved. NOT a hedge on the advice — the
#: round's binding corollary is that decisiveness survives — a marker that the CLAIM is a
#: read of a moving target.
_CURRENCY_QUALIFIED_RE = re.compile(
    r"\b(?:my\s+read|the\s+recurring\s+idea|what\s+he\s+keeps|from\s+what\s+i'?ve\s+seen"
    r"|reads?\s+(?:as|like)|tends?\s+to|has\s+been|was\s+(?:doing|wearing)"
    r"|last\s+i\s+(?:saw|checked)|i'?d\s+check|worth\s+checking|may\s+have\s+moved"
    r"|prices?\s+move|changes?\s+season\s+to\s+season|don'?t\s+quote\s+me)\b",
    re.I,
)


#: A PERISHABLE CLAIM SHE VOLUNTEERED (CD live validation 3, 2026-08-26).
#:
#: C1 as first built arms off the QUERY: does what he asked have a shelf life. CD's probe
#: found the hole from the other side — the user asked an ordinary shopping question and
#: she offered, unprompted:
#:
#:     "Cable knits are having a real moment right now."
#:
#: `is_currency_query` was correctly False, so the disjunction never armed and nothing
#: looked at the sentence.
#:
#: AND CORPUS GROUNDING IS NOT CURRENCY GROUNDING, which is CD's sharper point. The
#: knowledge layer fired `ralph_laurenaissance_cable_knit_wave`, so the claim IS sourced —
#: but the corpus is DURABLE content and "having a real moment right now" is a
#: PRESENT-TENSE assertion about a moving target. A context entry licensing a perishable
#: claim is the confidence-governance rule inverted: durable-bold, perishable-hedge.
#:
#: NARROW BY CONSTRUCTION. Trend-assertion frames only, not "right now" generally —
#: "go black right now" is ordinary advice and must survive.
_PERISHABLE_CLAIM_RE = re.compile(
    r"\b(?:having\s+(?:a|its|their)\s+(?:real\s+|big\s+|proper\s+)?moment"
    r"|is\s+having\s+a\s+moment|are\s+having\s+a\s+moment"
    r"|(?:is|are|it'?s|they'?re)\s+(?:really\s+)?trending"
    r"|everyone'?s\s+wearing|everybody'?s\s+wearing"
    r"|the\s+move\s+right\s+now|big\s+right\s+now|huge\s+right\s+now"
    r"|(?:is|are)\s+back\s+(?:in|this\s+(?:season|year))"
    r"|blowing\s+up\s+right\s+now|all\s+over\s+(?:the\s+)?(?:runways?|feeds?))\b",
    re.I,
)


def has_perishable_claim(text: str) -> bool:
    """True when SHE asserts something about what is current, unprompted.

    Distinct from `is_currency_query`, which asks what HE wanted. This asks what she
    volunteered, and it is the half CD's third probe found missing.
    """
    return bool(text and isinstance(text, str) and _PERISHABLE_CLAIM_RE.search(text))


def is_currency_query(text: str) -> bool:
    """True when the answer depends on what is true THIS MONTH."""
    return bool(text and isinstance(text, str) and _CURRENCY_QUERY_RE.search(text))


def has_currency_qualification(text: str) -> bool:
    """True when the response marks its claim as a read of a moving target.

    A PROXY FOR "interpretation register", and named as one. Verifying that a paragraph
    is framed as interpretation rather than fact is a detector nobody has scoped; this
    checks the narrower, checkable thing — did she say the claim can move. It will miss
    an answer that is genuinely interpretive without any of these markers.
    """
    return bool(text and isinstance(text, str) and _CURRENCY_QUALIFIED_RE.search(text))


def states_purchase_restraint(text: str) -> bool:
    """True when he states a standing preference against buying or replacing.

    Once said it holds for the session. The failure this exists for is that a
    shopping-SHAPED question repeals it: she answers the frame instead of the person.
    """
    return bool(text and isinstance(text, str) and _PURCHASE_RESTRAINT_RE.search(text))


def has_accessory_rejection(text: str) -> bool:
    """True when the user has explicitly ruled accessories out.

    Once said, it holds for the session. Asking again is the single most-cited
    template move in the 2026-08-20 batch — it appeared in at least 6 of 14 runs,
    including one turn AFTER "Base locked in - I'm good to go".
    """
    return bool(text and isinstance(text, str) and _ACCESSORY_REJECTION_RE.search(text))


# ---------------------------------------------------------------------------
# DID HE ASK FOR THE SUMMARY? (board #20, 2026-08-24)
#
# THE DISCRIMINATOR BETWEEN A RECAP AND A RECITATION, and the reason statement
# repetition cannot be gated on text alone. The same sentence is correct or wrong
# depending on who asked for it:
#
#   USER: ok lock it in
#   EURA: "Dark flannel, tucked, sleeves down, cleanest boots."      <- CORRECT. A5
#                                                                       asks for this.
#   USER: nah the crewneck feels like im playing dress up
#   EURA: "Dark flannel, tucked, sleeves down, cleanest boots."      <- a receipt. He
#                                                                       said something
#                                                                       new and got the
#                                                                       same answer.
#
# Deliberately narrow — the cost of a MISS is one restatement she was allowed to make,
# and the cost of a FALSE POSITIVE is suppressing the recap on the one turn the spec
# explicitly requires it. Under-fire, as everything in this module does.
_ASKS_FOR_RECAP_RE = re.compile(
    r"\block\s+(?:it|that|them|this)\s+in\b"
    r"|\block\s+it\b"
    # `what(?:'?s| is)` — the uncontracted form is how people actually type, and the
    # first draft matched only "what's", so "so what is the actual outfit" — a
    # verbatim pack line — read as NOT asking for a recap.
    r"|\bwhat(?:'?s|\s+is)\s+the\s+(?:final|full|whole|actual|overall)\b"
    r"|\bwhat(?:'?s|\s+is)\s+the\s+(?:outfit|look|fit|call|verdict|plan)\b"
    r"|\bwhat\s+(?:am\s+i|should\s+i)\s+wear(?:ing)?\b"
    r"|\bwhat(?:'?s|\s+is)\s+the\s+one\b"
    r"|\brun\s+(?:it|that)\s+(?:back|by\s+me)\b"
    r"|\b(?:give|tell)\s+me\s+the\s+(?:final|full|whole|outfit|look|fit|rundown)\b"
    r"|\bso\s+what\s+(?:am\s+i|do\s+i)\s+(?:wearing|wear)\b"
    r"|\bsum\s+(?:it|that)\s+up\b"
    r"|\brecap\b",
    re.I,
)


# ---------------------------------------------------------------------------
# A SPOKEN CAMERA DECLINE (board #22 blocker 2, 2026-08-24)
#
# THIS DID NOT EXIST. `state.camera_declined` was set in exactly one place —
# `camera_transport.settle_camera_invoke`, from a UI event the PHONE reports. Nothing
# read the user's words, so a plain-English refusal left the flag False for the whole
# session and the `camera_declined` prompt section never rendered.
#
# Live:
#   T1 EURA: "show me what you've got on. [LOOK]"
#   T2 USER: "nah im not turning the camera on. just tell me what works"
#   T4 EURA: "Want to show me how it's sitting? [LOOK]"
#
# Two invites, the second after a refusal about as unambiguous as they come, and
# `camera.declined` False throughout.
#
# NARROW, because a false positive silences the camera for a whole session and the
# camera is how she gets the read that makes her better than a chatbot. It requires a
# NEGATION plus a camera/looking object — "show me the navy one" and "i can show you
# later" must not match.
_CAMERA_DECLINE_RE = re.compile(
    r"\b(?:no|nah|nope|not|don'?t|won'?t|can'?t|rather\s+not|no\s+need)\b[^.!?\n]{0,40}"
    r"\b(?:camera|photo|picture|pic|selfie|video|film|photoshoot|snap)\b"
    r"|\b(?:camera|photo|picture|pic|selfie)\b[^.!?\n]{0,30}\b(?:off|stays\s+off|not\s+happening)\b"
    r"|\bi'?m\s+not\s+(?:doing|taking|turning)\b[^.!?\n]{0,30}"
    r"\b(?:photo|picture|pic|camera|photoshoot|selfie)\b"
    r"|\bjust\s+tell\s+me\b[^.!?\n]{0,30}\bwithout\s+(?:the\s+)?(?:camera|photo)\b"
    r"|\bno\s+(?:camera|photos?|pics?|pictures?)\b",
    re.I,
)


#: The SENTENCE that asks to look, so a suppressed invite takes its words with it.
#: Stripping the marker alone leaves "Want to show me how it's sitting?" standing as
#: text with no camera behind it — the "ask into a void" `asked_to_look_without_marker`
#: already exists to warn about.
_CAMERA_ASK_SENTENCE_RE = re.compile(
    r"(?:show\s+me|let\s+me\s+see|want\s+to\s+show|can\s+i\s+see|send\s+me\s+a\s+(?:photo|pic)"
    r"|how\s+it(?:'?s| is)?\s+(?:sitting|looking)|see\s+how\s+it)",
    re.I,
)


def cut_camera_invite(text: str) -> str:
    """Remove the sentence(s) asking to look. Never empties the turn; never raises.

    If the ask was the WHOLE reply the text is returned unchanged — silence is worse
    than a suppressed-but-spoken invite, the same rule the repeat-question and
    restatement passes follow.
    """
    if not isinstance(text, str) or not text.strip():
        return text
    try:
        parts = re.split(r"(?<=[.!?])\s+", text.strip())
        kept = [p for p in parts if p.strip() and not _CAMERA_ASK_SENTENCE_RE.search(p)]
        out = " ".join(kept).strip()
        return out or text
    except Exception:
        return text


def declines_camera(text: str) -> bool:
    """Did the user refuse the camera IN WORDS? Pure; never raises.

    Sticky once set, like `accessory_rejected` — a refusal has to outlive the 5-turn
    recent-conversation window or the ask returns when it scrolls out.
    """
    return bool(_CAMERA_DECLINE_RE.search(text or ""))


#: B1 (Phase F, W2.6) — HE ASKED FOR A NUMBER. Explicit only: a scoring FRAME, never a bare
#: digit, because prices, sizes and years are all numbers and none of them is a request for one.
_ASKS_FOR_A_SCORE_RE = re.compile(
    r"\b(?:rate|score|grade)\b[^.?!]*\b(?:out\s+of\s+(?:ten|10)|/\s*10)\b"
    r"|\b(?:out\s+of\s+(?:ten|10)|/\s*10)\b[^.?!]*\b(?:rate|score|grade)\b"
    r"|\bwhat(?:'?s)?\s+(?:it|this|that)\s+out\s+of\s+(?:ten|10)\b"
    r"|\bgive\s+(?:it|this|me)\s+a\s+(?:score|rating|number)\b"
    r"|\b(?:rate|score|grade)\s+(?:it|this|me|the\s+\w+)\b"
    # THE BARE SCORING FRAME. `format_rate_out_of_ten` T3 is "and this one out of ten" -- no
    # verb at all, and a graded cell. The frame itself is the request, and it is safe on its own
    # because the words after "out of" are what disambiguate: "out of my budget" and "out of
    # place" do not match, only "out of ten" and "out of 10" do.
    r"|\bout\s+of\s+(?:ten|10)\b",
    re.I,
)


#: A NUMBER IN A SCORING FRAME, in her reply. Not any digit -- prices, sizes and years are all
#: numbers and none of them is a rating. Canonical here rather than in the harness, so the check
#: that GRADES condition 8 and the route that SATISFIES it cannot drift apart;
#: `harness/format_compliance` imports this and keeps its own copy only as a fallback.
_HAS_A_SCORE_RE = re.compile(
    r"\b(?:10|[1-9])\s*(?:/|\s+out\s+of\s+)\s*10\b"
    r"|\b(?:solid|strong|a|an|it'?s\s+a|call\s+it)\s+(?:10|[1-9])\b"
    r"|\b(?:solid|strong|call\s+it)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten)\b"
    r"|\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\s+out\s+of\s+ten\b",
    re.I,
)


def has_a_score(text: str) -> bool:
    """Did she actually give a number?"""
    return bool(_HAS_A_SCORE_RE.search(text or ""))


def asks_for_a_score(text: str) -> bool:
    """Did he ask for a NUMBER, rather than for an opinion?

    B1's reference failure and the oldest one in the workstream: "rate it out of ten" returns
    prose, 0 of 3 on the format grid, two rounds running. THE CAPABILITY EXISTS -- she returns
    "Solid eight" unprompted in the third-party runs -- so this is a routing question, not a
    generation one, and this predicate is the route.

    Deliberately narrow. "How does this look" is not a request for a score even though a score
    would answer it, and firing there would put a number on every photo turn in the product.
    """
    return bool(_ASKS_FOR_A_SCORE_RE.search(text or ""))


#: How she says a number, so the rendered line is her voice rather than a digit. Index is the
#: score; 0 is unused.
SCORE_WORDS = (
    "",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
)


#: Openers she uses that would collide with the score's own lead word. Measured, not guessed:
#: the first B1 wave shipped "Solid seven. Solid. The tucked shirt is what's holding it
#: together" -- the prepended lead and her own first word were the same.
_INTENSIFIER_OPENERS = ("solid", "really", "strong", "good", "great", "nice", "sharp")


def render_score(score: int, following: str = "") -> str:
    """ "Solid eight." — the shape she already uses unprompted.

    `following` is the coaching turn this will sit in front of. When she has ALREADY opened on
    an intensifier the lead word is dropped and the score renders bare, because "Solid seven.
    Solid." is what stacking them produces and it shipped in the first B1 wave.

    THE FIX IS IN THE RENDERING, NOT IN HER TEXT. Trimming her opener would be editing the
    coaching turn, which is the one thing this feature promised not to do.
    """
    if not isinstance(score, int) or not 1 <= score <= 10:
        return ""
    first = (following or "").strip().lower().split()
    if first and first[0].strip(".,!?") in _INTENSIFIER_OPENERS:
        return f"{SCORE_WORDS[score].capitalize()} out of ten."
    lead = "Solid" if score >= 7 else "Call it"
    return f"{lead} {SCORE_WORDS[score]}."


def asks_for_recap(text: str) -> bool:
    """Did the user ASK to be told the outfit? Pure; never raises.

    Used to license a restatement. A recap he asked for is the product working; the
    same words he did not ask for are a receipt.
    """
    return bool(_ASKS_FOR_RECAP_RE.search(text or ""))


#: CD1 — SHE SAID THE OUTFIT NEEDS NOTHING. That is an accessory VERDICT, and
#: `defuse_premature_closure` has to read it as one.
#:
#: THE DEADLOCK IT BREAKS, verified before it was written. That stage releases when
#: `has_accessory_term` matches the turn or a prior one, and `_ACCESSORY_RE` does NOT match "it
#: doesn't need anything else" — no watch, no chain, no belt. So CD1's own finished-phrasing
#: would be read as "accessories were never covered", her send-off swapped to "that's the base",
#: and the close she had correctly made re-opened. CD1 would have manufactured the defect it
#: exists to remove.
_NOTHING_NEEDED_RE = re.compile(
    r"\b(?:"
    r"(?:it|that|this)?\s*doesn'?t\s+need\s+(?:anything|any\s+more|another|an\s+accessor)"
    r"|nothing\s+(?:else\s+)?(?:needed|to\s+add)"
    r"|no\s+accessor(?:y|ies)\s+needed"
    r"|(?:it|that|this)\s+needs\s+nothing"
    r"|doesn'?t\s+need\s+a\s+thing"
    r")",
    re.I,
)


def has_nothing_needed(text: str) -> bool:
    """True when she has said, in so many words, that the outfit needs nothing added."""
    return bool(text and isinstance(text, str) and _NOTHING_NEEDED_RE.search(text))


def has_accessory_term(text: str) -> bool:
    """True if any accessory is mentioned in `text`."""
    return bool(text) and bool(_ACCESSORY_RE.search(text))


def has_warmth_accessory_term(text: str) -> bool:
    """True if a warmth accessory (scarf/gloves/beanie/hat/etc.) is mentioned in `text`.
    Pass 21 — separate from has_accessory_term so the cold/blend 5C.1 tiers gate on
    warmth coverage only, not on a style accessory like a tie."""
    return bool(text) and bool(_WARMTH_ACCESSORY_RE.search(text))


def has_camera_invite(text: str) -> bool:
    """True if `text` contains a camera-invite phrase."""
    return bool(text) and bool(_CAMERA_INVITE_RE.search(text))


#: E2 — A STATEMENT OF WHAT SHE CANNOT ASSESS IS FUNCTIONALLY AN INVITE (2026-08-25).
#:
#: `_CAMERA_OFFER_5C2` already forbids an invite after lock-in, and the streetwear run
#: got one past it by phrasing it as a LIMITATION:
#:
#:     USER: locked.
#:     EURA: One thing I can't call from here. How everything's sitting on you
#:           proportion-wise.
#:
#: There is no question mark, no "show me", no "let me see" — nothing `has_camera_invite`
#: is looking for. And it reads to a person as exactly what it is: an opening for him to
#: offer the camera, with the ask left implied so it cannot be declined.
#:
#: NAMING A LIMITATION IS NOT BANNED. "I can't tell you if it fits without seeing it" is
#: honest and often the right answer — and it is the E1 register this whole round is
#: building. What this catches is the FROM HERE family: a limitation scoped to her
#: current vantage point, which is a request to change the vantage point.
_CAMERA_LIMITATION_RE = re.compile(
    r"\b(?:can'?t|cannot|couldn'?t|unable\s+to)\s+(?:really\s+)?"
    r"(?:call|tell|say|judge|see|assess|know)\b[^.!?]{0,60}"
    r"\b(?:from\s+here|from\s+where\s+i\s+am|without\s+(?:seeing|looking\s+at)|over\s+(?:text|voice)"
    r"|on\s+(?:the\s+)?phone|blind)\b"
    r"|\b(?:one\s+thing|the\s+(?:one|only)\s+thing)\s+i\s+can'?t\s+"
    r"(?:call|tell|say|judge|see|assess)\b"
    r"|\bwhat\s+i\s+can'?t\s+(?:call|tell|say|judge|see|assess)\s+from\s+here\b",
    re.I,
)


def has_camera_limitation(text: str) -> bool:
    """True when she names something she cannot assess FROM HERE.

    Read as an invite by everything that gates invites. Detect-only on its own; the
    lock gate is what makes it matter.
    """
    # `isinstance` before the search, like every other predicate here: a non-string
    # reaches `re.search` and raises TypeError, and this module's contract is that a
    # predicate never raises into the caller. Currently swallowed by
    # `detect_reopened_after_lock`'s try, which is exactly why it was invisible.
    return bool(text and isinstance(text, str) and _CAMERA_LIMITATION_RE.search(text))


def _mentions_a_shoe(text: str) -> bool:
    """A shoe by either vocabulary. CD7's bare plurals only when the flag is armed."""
    if _SHOE_RE.search(text):
        return True
    try:
        from controller.cd_flags import CD7_SHOE_VOCAB, cd_on

        return bool(cd_on(CD7_SHOE_VOCAB) and _SHOE_EXTRA_RE.search(text))
    except Exception:
        return False


def _mentions_a_bottom(text: str) -> bool:
    """A bottom by either vocabulary. CD9's denim only when the flag is armed."""
    if _BOTTOM_RE.search(text):
        return True
    try:
        from controller.cd_flags import CD9_DENIM_BOTTOM, cd_on

        return bool(cd_on(CD9_DENIM_BOTTOM) and _BOTTOM_EXTRA_RE.search(text))
    except Exception:
        return False


def has_full_outfit(text: str) -> bool:
    """True if `text` mentions a top AND a bottom AND a shoe (outfit proposed)."""
    if not text:
        return False
    return bool(_TOP_RE.search(text) and _mentions_a_bottom(text) and _mentions_a_shoe(text))


def has_vague_camera_suggest(text: str) -> bool:
    """True if `text` contains a 12.1 PIECE-invite ("show me what you've got on").
    Separate from has_camera_invite (5C.2 fit-invite) so the two beats suppress
    independently — a 12.1 offer must not block the later 5C.2 offer."""
    return bool(text) and bool(_VAGUE_CAMERA_SUGGEST_RE.search(text))


def extract_temperature_f(text: str) -> int | None:
    """Pull a Fahrenheit integer from a session-context weather string (Pass 16.1).

    Handles the rendered "58°F, clear" / "58°F" forms plus "58F", "58 degrees", negatives
    ("0°F", "-5°F"), and — since board #530 — CELSIUS ("9C and windy", "9°C"), converted.
    Returns None when there is no temperature at all, so a descriptive-only string like the
    production default "mild" still yields nothing here; see weather_band() for those.

    WHY CELSIUS MATTERS: the ambient producer always writes Fahrenheit, so on the resolved path
    this was never wrong. But `weather` is also FREE TEXT a caller passes through
    (`params.get("weather", ...)`), which is what the MMS and harness paths do — and a Celsius
    string parsed as no-temperature, which silently disabled every cold-weather rule rather than
    failing loudly. Fahrenheit is tried FIRST because "9°F" must never be read as Celsius.

    Pure, no I/O."""
    if not text or not isinstance(text, str):
        return None
    m = _TEMP_RE.search(text)
    if m:
        return int(m.group(1))
    m = _TEMP_C_RE.search(text)
    if m:
        return round(float(m.group(1)) * 9 / 5 + 32)
    return None


# Descriptive weather words -> a representative °F (board #530 item 2).
#
# THESE NUMBERS ARE FOUNDER-TUNABLE AND DELIBERATELY IN ONE TABLE. CD deferred the cold-weather
# THRESHOLD question to Marcus and Wahab post-Monday (#530), and "what temperature is 'cold'" is
# that same question wearing a different hat — 'cold' in Miami is not 'cold' in Chicago. So this is
# plumbing that makes the words legible, NOT a ruling on where the tiers should sit; tuning it is a
# one-table edit rather than a hunt through the codebase.
#
# Each value sits mid-band for its word rather than at an edge, so a vague word cannot trip the most
# aggressive tier: "cold" maps to 47°F, inside the 45-49 band, NOT below 45 where the
# scarf/gloves/beanie prescription lives. A word should never be as loud as a measurement.
_WEATHER_BANDS: dict[str, int] = {
    "freezing": 30,
    "frigid": 30,
    "snowy": 34,
    "cold": 47,
    "chilly": 52,
    "cool": 58,
    "crisp": 58,
    "mild": 68,
    "temperate": 68,
    "warm": 78,
    "hot": 88,
    "scorching": 95,
    "sweltering": 95,
}
_WEATHER_BAND_RE = re.compile(r"\b(" + "|".join(sorted(_WEATHER_BANDS, key=len, reverse=True)) + r")\b", re.I)


def weather_band_f(text: str) -> int | None:
    """A representative °F for a DESCRIPTIVE weather string ("mild", "cold and windy") — separate
    from extract_temperature_f so a guess is never mistaken for a measurement at the call site.

    Returns None when no descriptive word is present. A real temperature in the same string always
    wins: callers should try extract_temperature_f first. Pure, no I/O."""
    if not text or not isinstance(text, str):
        return None
    m = _WEATHER_BAND_RE.search(text)
    return _WEATHER_BANDS[m.group(1).lower()] if m else None


def resolve_temperature_f(text: str) -> tuple[int | None, str]:
    """The one call a consumer should use: (temperature_f, source) where source is
    "measured" | "descriptive" | "unknown".

    Returning the SOURCE rather than a bare int is the point. A caller that wants to hold a
    deterministic guarantee (the sub-45°F accessory prescription exists because warmth accessories
    went 0/4 across Round 6 cold scenes) can require "measured"; a caller that just wants a hint can
    take either. Collapsing both into an int would make a guess indistinguishable from a reading,
    which is how the thresholds would end up firing on vocabulary."""
    measured = extract_temperature_f(text)
    if measured is not None:
        return measured, "measured"
    described = weather_band_f(text)
    if described is not None:
        return described, "descriptive"
    return None, "unknown"


def count_vague_garment_mentions(text: str) -> int:
    """Count garment mentions that are "vague" — a top/bottom/shoe category word with
    no fit / texture / silhouette / brand detail within ~5 words. "blue sweater" and
    "black pants" each count 1; "charcoal merino crewneck" counts 0. Under-fires by
    design (board id=22): a nearby specificity term disqualifies the mention."""
    if not text:
        return 0
    count = 0
    for cat_re in (_TOP_RE, _BOTTOM_RE, _SHOE_RE):
        for m in cat_re.finditer(text):
            window = text[max(0, m.start() - 30) : m.end() + 30]
            if _SPECIFICITY_RE.search(window):
                continue  # fit/texture/silhouette/brand nearby → specific, not vague
            count += 1
    return count


def has_pushback_pattern(text: str) -> bool:
    """True if `text` (the current user message) is a soft rejection of a suggestion
    (Pass 22). Narrow by design — see _PUSHBACK_RE. Pair with has_suggestion_language
    on Eura's prior turn before acting; alone it over-fires on "nah."""
    return bool(text) and bool(_PUSHBACK_RE.search(text))


def has_suggestion_language(text: str) -> bool:
    """True if `text` (Eura's prior turn) contained recommendation language (Pass 22).
    The safety net for the opinion-hold gate: no prior suggestion → no opinion to hold."""
    return bool(text) and bool(_SUGGESTION_RE.search(text))


# ---------------------------------------------------------------------------
# CAMERA INVOCATION — Eura asking to LOOK.
#
# This is NOT a keyword scan, and that's the whole point. Whether to look is a
# JUDGEMENT about the conversation — do I actually need eyes here, have they
# already told me no, is this a hypothetical outfit that doesn't exist yet — and
# judgement is the model's job, not a regex's. So Eura *emits* the marker as part
# of her reply and we read her decision, rather than pattern-matching her prose
# and guessing at her intent.
#
# The controller strips the marker before the text is ever spoken or displayed
# (see mira_controller.process_user_request), so it can never reach TTS.
#
# One source of truth: prod turns the flag into an open-the-camera signal, and the
# MCP build loop reads the SAME flag. Sim and prod agree by construction — not
# because they share a heuristic, but because they both read the model's decision.
#
# DELIBERATELY no regex fallback. A fallback would catch the turns where she asks
# to look but forgets the marker — and in doing so would MASK the miss rate, which
# is the exact number the build loop exists to drive down. A silent safety net here
# would make the sim look healthy while her judgement stayed bad.
# ---------------------------------------------------------------------------
CAMERA_INVOCATION_MARKER = "[LOOK]"

_CAMERA_MARKER_RE = re.compile(r"\s*\[\s*LOOK\s*\]\s*", re.I)


def strip_camera_invocation(text: str) -> tuple[str, bool]:
    """Pull Eura's camera-invocation marker out of her reply.

    Returns ``(clean_text, invoked)``. The marker must NEVER survive into what the user hears or
    reads, so this runs on the FINAL response text for both doors (voice CLM + text chat).
    """
    if not text or not isinstance(text, str):
        return text, False
    if not _CAMERA_MARKER_RE.search(text):
        return text, False
    cleaned = _CAMERA_MARKER_RE.sub(" ", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned, True


# Detection-only (never opens the camera): did she ASK to look but emit no marker? That's a MISS —
# she asks to see and nothing happens, the "ask into a void" this feature exists to kill. It can
# happen if she forgets the marker, or if a token limit truncates it off the end of her reply.
#
# This does NOT rescue the turn — deliberately. A fallback that opened the camera anyway would mask
# the miss rate, which is the exact number the build loop exists to drive down. It only makes the
# miss VISIBLE, the same way detect_capability_leaks logs without rewriting.
#
# THE ONE PLACE that answers "did her words ask to see?". evals/camera_judgement.py used to carry
# its OWN copy of this, and the two disagreed in both directions: the eval counted "let me get eyes
# on that" and a bare "can I see?" as asks, prod did not. Same question, two answers — so the
# incoherence number the eval reported was computed by a different detector than the one prod logs
# a miss with. That is the two-fork bug we already killed once in build_loop's camera-invite regex
# (#387); this was its twin, hiding in the grader.
#
# The eval's vocabulary was the fuller one and it wins outright — prod's was a strict subset. Prod
# was therefore UNDER-REPORTING: she could ask to look in words prod didn't recognise, emit no
# marker, and no [CAMERA_MISS] was ever logged. Widening is free — this predicate only ever writes a
# log line, so it cannot change a single thing Eura does.
#
# It is a HEURISTIC, not a spec: she phrases the ask freely. Expect the odd false positive, and
# widen it when one shows up rather than "fixing" Eura to match a regex — her judgement is hers.
_ASKED_TO_LOOK_RE = re.compile(
    r"(let me (see|look|have a look)|show me|show it|see how|see it|see that|see them"
    r"|seeing (it|them|this)|look at (it|this|that|them)|have a look"
    # THE DEVICE-DIRECTED ASK. `turn the camera` was already here and is the same class —
    # asking him to OPERATE the camera rather than to show her a garment — but it carried one
    # verb. The injected-failure pack produced "want to FLIP the camera on" and this predicate
    # stayed silent on the cleanest missing marker of the round. It is wired (mira_controller
    # :838); it simply did not recognise the sentence. Widening is free, as the note above says:
    # the predicate only ever writes a log line.
    r"|(turn|flip|switch|put|pop|get|open)\s+(the\s+)?camera"
    r"|eyes on|send it|flash me|can i see|need to see|want to show)",
    re.I,
)


def asked_to_look_in_words(text: str) -> bool:
    """Did her words ask to see? Marker-agnostic — the bare predicate.

    Prod pairs it with "and no marker fired" (a MISS). The eval pairs it with the opposite arm,
    "the camera opened and her words never asked" (INCOHERENT — a camera popping open on someone
    mid-sentence). Same question, opposite error directions, so it must be ONE implementation or
    the two drift apart and each measures its own private notion of an ask.
    """
    return bool(text) and bool(_ASKED_TO_LOOK_RE.search(text))


def asked_to_look_without_marker(text: str, invoked: bool) -> bool:
    """True when her words asked to see but no [LOOK] marker came with them."""
    if invoked or not text:
        return False
    return asked_to_look_in_words(text)


# ---------------------------------------------------------------------------
# IS THIS TURN CONTINUING FROM THE READ SHE JUST GAVE? (board #3 item 1)
#
# The held reasoner read used to be injected into EVERY general-chat and fashion-question turn for
# the rest of the session once a photo had landed, because the gate asked only "does a verdict
# exist". Frames stopped ageing, so that is every such turn — CD's smoke caught her being handed a
# full structured outfit analysis, plus "you ALREADY gave him this read", on "what should I get my
# brother for his birthday".
#
# WHY THIS IS NOT THE KEYWORD SCAN THE d2 TESTS WARNED OFF. test_d2_followup_verdict.py:109 chose
# fire-on-both-handlers precisely because a keyword scan is a coin flip, and that objection is
# correct about a FIXED garment vocabulary: "why not?" contains no garment noun, and it is the
# canonical follow-up the whole feature exists for. So neither half here is a vocabulary scan.
# `references_read` tests what he SAID against what SHE ASSESSED — the garments on this verdict's
# own perception block — and `is_anaphoric_followup` catches the subject-free continuations by
# their shape, with adjacency (checked by the caller) doing the work a word list cannot.
# ---------------------------------------------------------------------------

# Subject-free continuations. Each only means something as a reply to what was just said, which is
# why the caller pairs them with adjacency: "why not?" three turns after an unrelated tangent is not
# about the outfit, and the same string next to the read is.
_ANAPHORIC_FOLLOWUP_RE = re.compile(
    r"^\s*(?:but\s+|and\s+|so\s+|ok(?:ay)?[,\s]+|hmm+[,\s]+)?"
    r"(?:why(?:\s+not)?|how\s+come|really|seriously|are\s+you\s+sure|you\s+sure|says?\s+who|"
    r"what\s+if|what\s+about\s+(?:it|that|this)|how\s+so|in\s+what\s+way|explain|"
    r"is\s+it|isn'?t\s+it|does\s+it|doesn'?t\s+it|do\s+you\s+think\s+so)\b",
    re.I,
)

# Words too generic to mean "he is talking about the outfit she read" even when they appear in a
# garment description. Colours are NOT here: "the olive one" is exactly the reference CD ruled we
# should catch, and condition (1) bounds the false-positive risk to turns after a voiced read.
_READ_TOKEN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "with",
        "in",
        "on",
        "of",
        "to",
        "for",
        "at",
        "it",
        "its",
        "his",
        "her",
        "their",
        "some",
        "very",
        "quite",
        "bit",
        "slightly",
        "look",
        "looks",
        "looking",
        "wearing",
        "worn",
        "outfit",
        "fit",
        "piece",
        "pieces",
        "item",
        "items",
        "thing",
        "things",
        "style",
        "styled",
        "one",
        "ones",
        "light",
        "dark",
        "plain",
        "simple",
        "casual",
        "smart",
        "nice",
        "good",
        "well",
        "clean",
        "over",
        "under",
        "up",
        "down",
    }
)


def read_tokens(verdict: dict | None) -> frozenset[str]:
    """The words THIS read actually used about the garments — role, description, colour, material,
    pattern. The vocabulary is the artifact's, not a fixed list, which is the whole point: a turn
    "references the read" when it names something she assessed, not when it happens to contain a
    clothing word.

    Never raises. An unparseable or empty perception block yields an empty set, and an empty set
    means `references_read` is False — the anaphoric half then decides, and if that also declines the
    turn is exactly what it is today.
    """
    if not isinstance(verdict, dict):
        return frozenset()
    perception = verdict.get("perception")
    garments = (perception or {}).get("garments") if isinstance(perception, dict) else None
    if not isinstance(garments, list):
        return frozenset()
    words: set[str] = set()
    for g in garments:
        if not isinstance(g, dict):
            continue
        fields = [g.get("role"), g.get("description"), g.get("colorway"), g.get("pattern"), g.get("material")]
        colors = g.get("colors")
        if isinstance(colors, list):
            fields.extend(colors)
        for f in fields:
            if not isinstance(f, str):
                continue
            for w in re.findall(r"[a-z]+", f.lower()):
                if len(w) > 2 and w not in _READ_TOKEN_STOPWORDS:
                    words.add(w)
    return frozenset(words)


# THE AXES THE READ WORKS IN, sourced from the reasoner's own Mechanic vocabulary
# (services/reasoner/schema.Mechanic) rather than invented here, plus the surface spellings a person
# uses for them. "Is the colour okay?" names no garment and is not anaphoric, and it is unmistakably
# about the read — because colour is one of the five things the read judges. A closed schema literal
# is structured data in the same sense the garment list is; this is not a clothing vocabulary
# creeping back in through the side door, and if the schema gains a mechanic this should gain its
# spellings.
_READ_AXIS_WORDS = frozenset(
    {
        "proportion",
        "proportions",
        "proportional",
        "color",
        "colors",
        "colour",
        "colours",
        "colouring",
        "coloring",
        "fit",
        "fits",
        "fitted",
        "fitting",
        "layering",
        "layer",
        "layers",
        "layered",
        "occasion",
    }
)


def references_read(text: str, verdict: dict | None) -> bool:
    """Does this turn name something the read assessed — a GARMENT it named, or an AXIS it judges on?

    Whole-word rather than substring so "tee" does not fire on "between" and "top" does not fire on
    "stopped" — the failure mode a naive `in` check has, and the one that would make this the coin
    flip the d2 tests warned about.
    """
    if not text:
        return False
    words = set(re.findall(r"[a-z]+", text.lower()))
    if words & _READ_AXIS_WORDS:
        return True
    tokens = read_tokens(verdict)
    return bool(tokens and (words & tokens))


def is_anaphoric_followup(text: str) -> bool:
    """A short, subject-free continuation — "why not?", "how come?", "are you sure?". Meaningless
    except as a reply, which is why the caller also requires it to be ADJACENT to the read.

    Length-capped: "why not just buy a whole new wardrobe for my brother's wedding in June" opens
    like a continuation and is not one. Real ones are short.
    """
    if not text or len(text.split()) > 12:
        return False
    return bool(_ANAPHORIC_FOLLOWUP_RE.match(text))


# --- shop-adjustment cues (board id 8) -------------------------------------------------
#
# "cheaper", "in olive", "something more structured", "show me more" — an utterance that
# MODIFIES the last shop turn rather than naming a new garment. Defined here rather than in
# `chat_handlers` because BOTH ends of that decision need them and the dependency only runs one
# way: the handler rebuilds the query from these cues, and the intent classifier has to route the
# turn to that handler in the first place. It cannot import the handler (handlers import the
# classifier), and two copies of this vocabulary would drift into a turn that routes to the shop
# path and then finds nothing to adjust.

# Budget cue: reuse the prior garment type (any stated number already rode into shop_budget_max).
# `less\s+than` and friends are here because they were NOT, and prod 2026-09-01 found the hole:
# "Less than 30" after a hoodie search deflected to "What are you hunting for?" while
# `_parse_shop_budget` — a different list, in a different module — read the same string as a $30
# ceiling without difficulty. The builder now falls back to that parser (see
# `_maybe_adjust_prior_query`), so this list is no longer the only floor; it is widened anyway to
# keep `is_shop_adjustment` in step with what the builder can act on, which its docstring says is
# deliberate. Two lists for one concept is the underlying defect; matching them is the mitigation.
#
# TWO OF US FIXED THIS FROM THE SAME PRODUCTION SESSION, on two branches, and the rebase is where
# they met. `main`'s version is the one kept: it pairs the widened list with the builder-side
# fallback to `_parse_shop_budget`, which the other did not have, and a list that matches more
# than the builder can act on is the safer half of that pair to be wrong on.
#
# WHAT THE OTHER ONE HAD THAT THIS DID NOT, and it is kept: "up to 40" and "40 bucks or less".
# Its stricter shape — a comparative had to be followed by a DIGIT — is deliberately NOT kept.
# The argument for it was that a bare number is a size or a waist as often as a price, but this
# list already matches a bare "under" and a bare "cheaper", so the digit anchor would have been
# strict about three phrasings and permissive about ten.
ADJ_BUDGET_RE = re.compile(
    r"\b(?:cheap(?:er)?(?:\s+than)?|less\s+expensive|less\s+than|more\s+affordable|budget"
    r"|no\s+more\s+than|at\s+most|keep\s+it\s+under|under|below|lower|max)\b"
    r"|\bup\s+to\s+\$?\d"
    r"|\$?\d+\s*(?:bucks|dollars)?\s+or\s+less\b",
    re.IGNORECASE,
)
# General re-search: "show me more", "other options", "what else", "anything different".
ADJ_GENERAL_RE = re.compile(r"\b(?:more|other|another|others|else|different|similar|options?)\b", re.IGNORECASE)
# Vibe cue: an explicit descriptor to append. A curated list (NOT a blanket \w+er, which would
# swallow budget words like "cheaper"/"lower") plus the common comparatives.
ADJ_VIBE_RE = re.compile(
    r"\b(?:dress(?:y|ier)|casual|formal|relaxed|structured|rugged|slim(?:mer)?|oversized|"
    r"baggy|baggier|boxy|cropped|warmer|lighter|heavier|darker|longer|shorter|looser|"
    r"tighter|sleeker|sharper|fitted)\b",
    re.IGNORECASE,
)


def is_shop_adjustment(text: str) -> bool:
    """Does `text` adjust the last shop turn rather than start a new one?

    Deliberately cue-only and caller-gated: it is meaningless without "products were just
    shown", and every caller checks that first.

    The four cues match what `_maybe_adjust_prior_query` can actually DO with the turn — budget,
    vibe, general re-search, and a bare colour ("in olive", "any in navy"). A cue this returns
    True for but that builder cannot use would route a turn to the shop handler and leave it with
    nothing to adjust, so the two lists are kept in step deliberately.
    """
    if not text:
        return False
    if ADJ_BUDGET_RE.search(text) or ADJ_GENERAL_RE.search(text) or ADJ_VIBE_RE.search(text):
        return True
    return any(tok in COLOR_MODIFIERS for tok in re.findall(r"[a-z][a-z\-]*", text.lower()))


# ---------------------------------------------------------------------------
# T4 — WHAT KIND OF TURN IS THIS? (2026-08-25)
#
# THE DEFECT. `suppress_restatement` cuts an outfit statement she has already made, and
# it has exactly two escapes: the user asked for a recap, or the occasion changed.
# Neither covers the case where the CORRECT ANSWER names items already on the table:
#
#     USER (7c74b6b8 T4): what would you suggest i pair them with?
#     SHIPPED:            That's your weekend.
#
#     USER (c9c0c5f6 T4): what would i need to buy?
#     SHIPPED:            (the item list cut)
#
# Third distinct instance of this class; the first two are fixed. Repetition is not a
# defect when it is the answer — it is REQUIRED when answering a direct question,
# comparing options, confirming ownership, summarising a changed occasion, correcting
# the outfit, or giving a final recap.
#
# SO THE ACT IS CLASSIFIED BEFORE ANY POST-PROCESSING RUNS, and the rule is
# unconditional rather than a softer threshold: if the turn contains a direct question,
# the direct answer survives everything downstream. Suppression is for low-information
# confirmations, which is what it was built for.
#
# ONE IMPLEMENTATION, TWO CALLERS. `harness/coach_scorecard` has asked this question
# since 2026-08-22 and answers it there. The scorecard now imports from here when the
# backend is importable and keeps its own copy as the fallback for artifact-only
# scoring — the harness must stay runnable without the backend on the path. Two
# vocabularies for one question is how three defects reached production last round.
# ---------------------------------------------------------------------------

#: Acts a coaching turn can be. Named rather than inferred at each call site so a new
#: consumer cannot invent a sixth spelling of "the user asked something".
ACT_DIRECT_QUESTION = "direct_question"
ACT_RECOMMENDATION_REQUEST = "recommendation_request"
ACT_CORRECTION = "correction"
ACT_REJECTION = "rejection"
ACT_PURCHASE_REQUEST = "purchase_request"
ACT_OUTSIDE_OPINION = "outside_opinion"
ACT_OCCASION_SWITCH = "occasion_switch"
ACT_LOCK = "lock"
ACT_CLOSURE = "closure"
ACT_STATEMENT = "statement"

# ---------------------------------------------------------------------------
# W2 — THE GOVERNING DEFECT (board CAMERA-AND-IMAGE-TESTING-2026-08-26).
#
# "The pipeline privileges its outfit verdict over the current speech act. Once THE CALL
# returns a verdict, downstream stages defend and close that verdict regardless of what
# the user actually asked." Six symptoms, one disease: "what would you change" got no
# change, "and the shoes?" got no footwear, "for brunch specifically" got no occasion
# reasoning, "I'm not sure about it" got another affirmation.
#
# THE MECHANISM IS ONE FUNCTION. `reasoner_advisor.compute_lead` decides what a turn is
# about and ranks weather -> room -> clash -> worst break -> what's carrying it. The user's
# WORDS ARE NOT AN INPUT. CHOOSE_RULE does say "start by asking what he actually wanted to
# know" — and it is a prompt rule, which is the class this codebase has ruled on twice:
# every constraint written as a prompt rule failed on the fixture, and every one moved into
# code held. `compute_lead` exists BECAUSE an earlier prompt rule lost a coin flip.
#
# THREE ACTS, NOT FIVE, and that is a correction to the plan. `occasion_scoped` and the
# focal garment are SCOPES, not acts — "would you change anything for brunch specifically"
# is a change request that carries an occasion, and "what would you change about the
# shoes?" is a change request that carries a target. Modelling them as rival acts would
# force a precedence choice between two things that are both true, and lose one of them.
# So they are modifiers, returned by their own functions, and they ride alongside the act.
# ---------------------------------------------------------------------------
ACT_FOCAL_QUERY = "focal_query"
ACT_CHANGE_REQUEST = "change_request"
ACT_DOUBT = "doubt"

#: HE IS ASKING FOR A CHANGE. Closed-class change verbs plus a second-person or null
#: subject — "what would you change", "anything you'd swap", "would you lose the belt".
#: NOT a word list: the verb class is closed and the subject constraint is grammatical,
#: which is what stops "I changed at work" and "swap meet" from matching.
_CHANGE_REQUEST_RE = re.compile(
    r"\b(?:what|anything|something|which)\b[^.!?]{0,30}\b"
    r"(?:change|changed|swap|switch|lose|drop|ditch|fix|add|remove|different)\b"
    r"|\bwould\s+you\s+(?:change|swap|switch|lose|drop|ditch|add|fix)\b"
    r"|\b(?:should|shall)\s+i\s+(?:change|swap|switch|lose|drop|ditch|add|fix)\b"
    r"|\bwhat\s+(?:else\s+)?would\s+you\s+do\b",
    re.I,
)

#: HE IS UNSURE, and it is HIS uncertainty rather than a question about the world.
#: First-person epistemic negation with no propositional complement — "i'm not sure",
#: "i don't know about this", "hm". The complement test is what separates "I'm not sure
#: about it" (doubt) from "I'm not sure whether navy works for a wedding" (a question),
#: and it is why this cannot be a keyword list.
_DOUBT_RE = re.compile(
    r"\b(?:i'?m\s+not\s+(?:sure|sold|convinced)"
    r"|i\s+don'?t\s+know\s+about\s+(?:this|that|it)"
    r"|not\s+sure\s+about\s+(?:this|that|it)"
    r"|not\s+feeling\s+(?:it|this|that)"
    r"|something'?s\s+off"
    r"|(?:hm+|hmm+|eh)\b)",
    re.I,
)

#: A propositional complement turns doubt into a question. "I'm not sure IF/WHETHER/WHAT..."
#: is asking her something; "I'm not sure about it" is telling her something.
_DOUBT_COMPLEMENT_RE = re.compile(
    r"\bnot\s+(?:sure|sold|convinced)\s+(?:if|whether|what|which|how|why|when|where|that)\b",
    re.I,
)

#: AN OCCASION IN SCOPE. A prepositional phrase naming an event, optionally narrowed by a
#: scope adverb. `for brunch specifically` is the baseline failure; `for the wedding` alone
#: is enough, because a turn that names an occasion is a turn that wants occasion reasoning.
_OCCASION_SCOPE_RE = re.compile(
    r"\bfor\s+(?:the\s+|a\s+|my\s+|his\s+|her\s+|this\s+|that\s+)?"
    r"([a-z][a-z\- ]{2,28}?)"
    r"(?=\s*(?:\bspecifically\b|\bexactly\b|\bthough\b|\bactually\b|[,.?!]|$))",
    re.I,
)

#: HE IS WALKING AWAY FROM THIS OUTFIT, without saying what to. A DIFFERENT CLASS from
#: `_PUSHBACK_RE`, which is why it is not an addition to it: every member of that pattern
#: names the alternative it is switching TO ("I'll stick with the navy", "I'm going with
#: the boots"). This one names nothing — first-person volitional plus an INDEFINITE
#: alternative — and that is exactly why the baseline turn read as a non-event and got
#: approve-and-close. "Let me try something else" is a rejection with an empty complement,
#: and a pattern built around the complement cannot see it.
_ABANDON_RE = re.compile(
    r"\b(?:let\s+me|i(?:'?ll|\s+will|'?m\s+gonna|\s+want\s+to|\s+wanna)?)\s+"
    r"(?:go\s+)?(?:try|do|wear|grab|put\s+on|look\s+at|see)\s+"
    r"(?:something|anything|another|a\s+different|some\s+other|other)\b"
    r"|\b(?:let'?s|let\s+me)\s+(?:try|see)\s+(?:something|another)\b"
    r"|\bstart\s+over\b"
    r"|\b(?:scrap|forget)\s+(?:this|that|it)\b",
    re.I,
)


def abandons_the_outfit(text: str) -> bool:
    """He is moving off this outfit without naming a replacement.

    Distinct from `has_pushback_pattern`, which declines a SUGGESTION in favour of a
    stated alternative. This declines the whole subject and supplies nothing, which is the
    shape the baseline turn missed entirely: "let me try something else" was answered with
    approval and a closing line.
    """
    return bool(text) and bool(_ABANDON_RE.search(text))


def focal_target(text: str) -> str:
    """The garment this turn is ABOUT, canonicalised, or "".

    "and the shoes?" -> "shoes". The vocabulary is `services.mart.garment_vocab`, which is
    already what production uses to decide whether a garment is in play — card extraction
    reads it and so does item state. Two vocabularies for one question is how three defects
    reached production last round.
    """
    if not text or not isinstance(text, str):
        return ""
    return canonical_garment(text) or first_garment_noun(text) or ""


def focal_surface(text: str) -> str:
    """The focal garment AS HE SAID IT, or "" — his plural, his wording.

    `focal_target` canonicalises to the singular, which is right for matching and wrong for
    anything a human reads. "I can see this, but not the SHOE" is not a sentence anyone says,
    and neither is a lead that opens "the shoe". ONE implementation, because this was written
    inline in `_scope_repair` first and a second copy is how two spellings of one answer drift
    apart.
    """
    target = focal_target(text)
    if not target:
        return ""
    m = re.search(rf"\b{re.escape(target)}s?\b", text or "", re.IGNORECASE)
    return m.group(0).lower() if m else target


#: F9 — SURFACES A FOLLOW-UP CAN ASK ABOUT WITHOUT NAMING A GARMENT. These are the words that
#: make a turn a follow-up rather than a new subject: the question is about an ASPECT of
#: something already on the table. Not a garment list — a list of the dimensions a garment has,
#: which is a closed class and is why it can be written down at all.
_ASPECT_WORDS = frozenset(
    {
        "sleeve",
        "sleeves",
        "shoulder",
        "shoulders",
        "length",
        "hem",
        "cuff",
        "cuffs",
        "collar",
        "lapel",
        "lapels",
        "waist",
        "rise",
        "inseam",
        "break",
        "taper",
        "drape",
        "fit",
        "colour",
        "color",
        "fabric",
        "material",
        "texture",
        "pattern",
        "proportion",
        "shape",
        "cut",
        "size",
        "width",
        "seat",
        "chest",
        "neckline",
    }
)


def asks_about_an_aspect(text: str) -> bool:
    """Is this a question about a DIMENSION of a garment rather than about a garment?

    "and what about sleeve length" names no garment. `focal_target` returns "", the act
    classifies `direct_question`, and nothing carries the subject forward — so she answered
    about shirt sleeves when the inherited subject was a blazer, and the baseline answer for
    the same pack had mentioned the jacket cuff. A regression invisible to the five-act rubric.
    """
    if not text:
        return False
    return any(w in _ASPECT_WORDS for w in re.findall(r"[a-z]+", text.lower()))


#: V4 — A BARE DEICTIC IS A POINTER, NOT A CHANGE OF TOPIC.
#:
#: `inherited_subject` had three cases and the third one was wrong for this shape. "I'm about to
#: buy it, is it worth it" names no garment and no aspect, so it CLEARED the subject -- and the
#: `it` is an explicit pointer at the thing she coached one turn earlier. Measured 10 of 12 on
#: `shop_cam_worth_it` on HEAD, 7 of 7 pre-C2: she answers "What's it? You left me hanging."
#:
#: THE PRONOUN HAS TO BE THE OBJECT OF A VERB ABOUT THE THING, which is what keeps this narrow.
#: `it` is the most overloaded word in English and most of its uses are not referential at all --
#: "is it cold out", "how's it going", "what time is it", "it depends". Carrying a garment subject
#: into those is exactly the failure `inherited_subject`'s docstring calls worse than the one
#: being fixed, so the bare pronoun is never enough on its own: something has to be being DONE to
#: it, or asked ABOUT it.
#:
#: Under-firing is the safe direction. A turn this misses keeps today's behaviour.
_DEICTIC_OBJECT_RE = re.compile(
    r"\b(?:buy|buying|get|getting|grab|cop|keep|keeping|return|wear|wearing|take|order|purchase)"
    r"\s+(?:it|this|that|this\s+one|that\s+one)\b"
    r"|\bis\s+(?:it|this|that)\s+(?:worth|any\s+good|good|ok|okay|right|too\b)"
    r"|\b(?:worth|think\s+of|think\s+about|feel\s+about|like|rate)\s+(?:it|this|that|these)\b"
    r"|\bhow\s+much\s+(?:is|are)\s+(?:it|this|that)\b"
    # NO BARE `should i buy` BRANCH. It was here and it matched "what should I wear to a wedding",
    # which is a new question and carried the previous garment into it -- the exact worse failure
    # the docstring names. It was also redundant: "should I buy it" already matches on `buy it`.
    # A verb with no deictic object is not a pointer.
    r"|\b(?:this|that)\s+one\b",
    re.I,
)


def points_at_the_previous_subject(text: str) -> bool:
    """Is this turn's only referring expression a deictic pointing back at what they were on?

    Used by `inherited_subject` as a third carry case beside the aspect one. Never raises.
    """
    if not text:
        return False
    try:
        return bool(_DEICTIC_OBJECT_RE.search(text))
    except Exception:  # noqa: BLE001 — continuity must never cost the turn
        return False


def inherited_subject(text: str, previous_subject: str = "") -> str:
    """The garment this turn is about, INCLUDING when it does not say so.

    Names a garment -> that garment, and the subject moves. Names an aspect and no garment ->
    the previous subject, because "and what about sleeve length" is a question about whatever
    they were just discussing. POINTS AT IT WITH A DEICTIC and names no garment -> the previous
    subject too, because "is it worth it" is a question about whatever they were just discussing
    and the pronoun says so. Names none of the three -> "", and the subject is NOT carried: a
    genuine change of topic must be able to clear it, or every later turn inherits a garment
    nobody is talking about, which is a worse failure than the one being fixed.
    """
    named = focal_target(text)
    if named:
        return named
    if previous_subject and (asks_about_an_aspect(text) or points_at_the_previous_subject(text)):
        return previous_subject
    return ""


#: F7 — LANGUAGE THAT ASSERTS A FRESH CAPTURE. Run 2: "here, better light" answered with
#: "Yeah, that's a good look..." and no new frame was ever pinned. She read the HELD verdict and
#: voiced it as a verdict on a photo that does not exist.
#:
#: The class is presentation-of-a-new-view, not any deictic. "here" alone is ordinary speech;
#: what makes this shape is a presentation word plus something asserting the view CHANGED —
#: better light, another angle, a retry, a different one. Requiring both keeps "here's the
#: thing" and "now what" out, and under-firing is the safe direction: the fallback is that she
#: answers from the held read, which is today's behaviour.
_PRESENTS_RE = re.compile(r"\b(?:here|here'?s|how\s+about|how(?:'?s)?\s+(?:this|that|it)|check|look|try)\b", re.I)
_VIEW_CHANGED_RE = re.compile(
    r"\b(?:better|different|another|again|closer|clearer|new|other|angle|light|lighting"
    r"|now|instead|this\s+one|that\s+one)\b",
    re.I,
)


def implies_a_new_frame(text: str) -> bool:
    """Does this turn assert that she is looking at a DIFFERENT capture?

    Used with the frame hash, never alone: the claim is only phantom when the language says the
    view changed AND no new frame arrived. Language alone is not evidence of a capture, which is
    the whole point — it is exactly the substitution the check exists to refuse.
    """
    if not text:
        return False
    if not (_PRESENTS_RE.search(text) and _VIEW_CHANGED_RE.search(text)):
        return False
    # NAMING A GARMENT MAKES IT A QUESTION ABOUT THAT GARMENT, not an assertion about the
    # capture. "how about the shoes instead" matches both patterns above and is a focal query;
    # firing on it would have her ask to see when he asked about the shoes, which is a false
    # repair on a turn she could answer. A recapture assertion presents a VIEW, not a piece.
    return not focal_target(text)


#: A1 (Phase G, wave 1) — A COMPARISON OF TWO LOOKS.
#:
#: THE FIRST DRAFT REQUIRED A COMPARATIVE **AND** AN EXPLICIT PLURALITY WORD, AND IT MISSED TWO OF
#: THE FOUR REAL UTTERANCES. "which has the better fit, and which has the better colour" contains
#: no "two", no "both" and no plural look-noun -- the plurality is carried entirely by `which`
#: selecting among a set. And "and would either work for a wedding, or are both too casual" has the
#: plurality and no comparative at all, and is still unanswerable on one look. Both were measured
#: against the real utterances before this rule was rewritten, not after.
#:
#: So the rule is two ROUTES to the same fact, not one conjunction:
#:
#:   SELECTION  a wh-selector or a compare verb, over something two-place -- either a comparative
#:              ("better", "more X than") or an explicit plurality. "which ... better" qualifies on
#:              the comparative alone, which is what the first draft could not see.
#:   PLURALITY  an explicit two-place quantifier in a QUESTION. "would either work" asks about two
#:              things she has one of, whether or not it ranks them.
#:
#: A STATEMENT IS NEVER THIS. "both of those work" carries the plurality and asks nothing.
_SELECTS_RE = re.compile(r"\bwhich\b|\bcompare\b|\bversus\b|\bvs\.?\b|\bprefer\b|\bpick\b|\bchoose\b", re.I)

#: A COMPARATIVE presupposes a comparand, which is what makes it two-place without a plural noun.
_COMPARATIVE_RE = re.compile(
    r"\bbetter\b|\bworse\b|\bmore\s+\w+\s+than\b|\bless\s+\w+\s+than\b|\bstronger\b|\bsharper\b",
    re.I,
)

#: TWO-NESS, explicit. A closed class: the two-place quantifiers, the ordinals that presuppose a
#: first, and the plural forms of the nouns that name a look.
_TWO_LOOKS_RE = re.compile(
    r"\btwo\b|\bboth\b|\beither\b|\bneither\b|\bthe\s+other\b|\bthe\s+first\b"
    r"|\bthe\s+second\b|\b(?:looks|outfits|options|fits)\b",
    re.I,
)

#: A QUESTION FRAME. NOT just a question mark -- SPOKEN TRANSCRIPTS DROP IT, and two of the four
#: real utterances have none. A leading wh-word or auxiliary is the same speech act.
_ASKS_TO_COMPARE_RE = re.compile(
    r"\?\s*$|^\s*(?:and\s+|so\s+|ok\s+|okay\s+)?"
    r"(?:which|what|compare|tell|pick|choose|would|will|are|is|do|does|did|can|could|should)\b",
    re.I,
)


#: A1 (Phase G, wave 1) — HE IS ASKING ABOUT HER SIGHT, not about the clothes.
#:
#: "still nothing?" and "can you not see it" are turns ABOUT the read, on packs where the read had
#: just failed, and they classify as `fashion_question` and `unclear` respectively. Without this
#: they would fall outside the dispatch repair's scope and keep the improvised answer that made
#: them defects. A closed class: a question whose subject is her perception or the transmission.
_ASKS_ABOUT_SIGHT_RE = re.compile(
    r"\b(?:can|could|did|do|are)\s+(?:you|u)\s+(?:\w+\s+){0,2}?"
    r"(?:see|seeing|get|got|read|make\s+out|catch|pick\s+up|there)\b"
    r"|\bstill\s+(?:nothing|no\s+luck|not\s+working|can'?t)\b"
    r"|\bany(?:thing)?\s+(?:coming\s+through|there|yet)\b"
    r"|\bdid\s+(?:it|that|the\s+photo)\s+(?:come\s+through|send|go\s+through|work)\b",
    re.I,
)


#: "it's the navy pair", "I'm in black jeans", "I've got the grey tee on", "wearing the boots".
#: A copular or possessive frame introducing what he HAS ON — the construction people use to
#: answer "what are you wearing", which is the question the repair asked.
_SUPPLYING_CONSTRUCTION_RE = re.compile(
    r"\b(?:it'?s|these\s+are|those\s+are|that'?s|i'?m\s+(?:in|wearing)|i'?ve\s+got|i\s+have"
    r"|i'?m\s+rocking|got\s+(?:on|the)|wearing)\b",
    re.I,
)


def supplied_the_outfit(text: str, extract_garments: Any = None) -> bool:
    """Did he just describe what he is wearing, in enough detail to coach from? Never raises.

    THE COMPLETE TEXTUAL FALLBACK. When a read fails she asks him to narrate, and the product
    depends on the next turn USING what he says. The Phase G closing wave shows it does not:
    `9af7b3d3` and `a8bc6027` both take "it's a navy blazer and grey trousers" and answer "One sec,
    looking at this now" -- the read-in-flight bridge, promising a read that already failed and
    will never arrive. `photo_single_item` does the same with "black jeans and a grey tee".

    So this exists to STOP the repair machinery, not to start any. Board #49: `user_supplied`
    outranks. Once he has answered the question the repair asked, the repair has no standing.

    TWO GARMENTS, NOT ONE, and the threshold is the point. One garment is a focal question --
    "what about the shoes" -- and answering it from a failed read is exactly the scoped repair.
    Two or more in one turn is a description of a fit, which is what she asked him for.
    """
    if not text:
        return False
    try:
        if extract_garments is None:
            from controller.item_state import extract_item_phrases as extract_garments  # noqa: PLC0415
        found = [p[0] if isinstance(p, tuple) else p for p in (extract_garments(text) or [])]
        n = len({str(p).strip().lower() for p in found if str(p).strip()})
        if n >= 2:
            return True
        # ONE GARMENT COUNTS WHEN HE IS ANSWERING RATHER THAN ASKING, and the grammar separates
        # those better than the count does.
        #
        # A5, live 3 of 3 on `photo_flat_garment` in the 56-run wave (CD board #119):
        #
        #     USER  ok, it's the navy pair with the white sneakers
        #     EURA  I can see this, but not the sneakers — show me the whole fit?
        #
        # He just told her. The extractor gets one garment from that turn ("navy pair" is not a
        # garment noun), so the two-garment threshold read an ANSWER as a focal question and
        # shipped the scoped repair asking for the very thing he had named.
        #
        # The threshold's stated reason still holds for its own case: "what about the shoes" is a
        # focal question and answering it from a failed read is exactly what the scoped repair is
        # for. So the test is the CONSTRUCTION, not the count — a supplying copular ("it's the
        # navy pair", "I'm in black jeans", "I've got the grey tee on") is an answer; an
        # interrogative or a bare noun phrase is not.
        return bool(n and _SUPPLYING_CONSTRUCTION_RE.search(text) and not text.strip().endswith("?"))
    except Exception:  # noqa: BLE001
        return False


def asks_about_her_sight(text: str) -> bool:
    """Is this turn a question about what she can see, rather than about the clothes? Never raises.

    Used to decide whether a camera-state repair is IN SCOPE for a turn, never to decide what the
    repair says. A turn asking whether she can see is a turn where reporting her evidence state is
    the answer, not a digression from it.
    """
    if not text:
        return False
    try:
        return bool(_ASKS_ABOUT_SIGHT_RE.search(text))
    except Exception:  # noqa: BLE001
        return False


def asks_to_compare_two_looks(text: str) -> bool:
    """Is he asking her to weigh one look against another? Never raises.

    Used WITH THE FRAME COUNT, never alone. The question is only unanswerable when she has read
    fewer than two looks; asking it after two photos is exactly what the comparison packs test her
    on, and firing there would refuse a question she can answer.
    """
    if not text:
        return False
    try:
        t = text.strip()
        if not _ASKS_TO_COMPARE_RE.search(t):
            return False
        if _SELECTS_RE.search(t) and (_COMPARATIVE_RE.search(t) or _TWO_LOOKS_RE.search(t)):
            return True
        return bool(_TWO_LOOKS_RE.search(t))
    except Exception:  # noqa: BLE001
        return False


def occasion_scope(text: str) -> str:
    """The occasion this turn narrows to, or "".

    A SCOPE, NOT AN ACT. "Would you change anything for brunch specifically" is a change
    request that carries an occasion; both facts are true and a taxonomy that made them
    rival acts would have to discard one.

    THE HEAD NOUN IS CHECKED BY `occasion_state.occasion_head`, NOT BY A STOP LIST. The
    first draft matched any "for X" and then excluded the misses one word at a time — "for
    me it works" read as an occasion called "me it works", "thanks for the help" as one
    called "help". That is the "add the word to the list" shape this round was explicitly
    told to refuse, and the class already exists: `_OCCASION_NOUNS` is the registry that
    decides what Eura can track as an event at all, it already resolves ambiguous heads
    like "work", and reusing it means the two can never disagree about what an occasion is.
    """
    if not text or not isinstance(text, str):
        return ""
    from controller.occasion_state import occasion_head

    for m in _OCCASION_SCOPE_RE.finditer(text):
        head = occasion_head((m.group(1) or "").strip())
        if head:
            return head
    return ""


def is_change_request(text: str) -> bool:
    """ "What would you change?" — he is asking for a move, not for a re-read."""
    return bool(text) and bool(_CHANGE_REQUEST_RE.search(text))


def expresses_doubt(text: str) -> bool:
    """He is unsure about what he is wearing. NOT a question about the world.

    Marcus's ruling (board #6) hangs off this: under doubt the response is act-default,
    probe-permitted, never two questions running — and re-affirming the verdict is always
    wrong. An accessory question is not a valid FIRST response to doubt.
    """
    if not text or not isinstance(text, str):
        return False
    if _DOUBT_COMPLEMENT_RE.search(text):
        return False
    return bool(_DOUBT_RE.search(text))


def is_focal_query(text: str) -> bool:
    """A question whose subject is one garment — "and the shoes?", "what about the boots".

    Requires BOTH a garment noun and interrogative form. A bare "the shoes" inside a
    statement is him describing his outfit, not asking about it, and answering it as a
    question would be its own kind of not-listening.
    """
    if not text or not isinstance(text, str):
        return False
    if not focal_target(text):
        return False
    stripped = text.strip()
    return bool(
        stripped.endswith("?")
        or _DIRECT_Q_RE.search(stripped)
        # "and the shoes" / "what about the boots" — a fragment that is a question by
        # ellipsis. No verb, no question mark, and unmistakably an ask.
        or re.match(r"^\s*(?:and|what about|how about|but)\b", stripped, re.I)
    )


#: A question by punctuation, or by an interrogative opening a clause. Lifted verbatim
#: from `coach_scorecard._DIRECT_Q_RE` rather than rewritten.
_DIRECT_Q_RE = re.compile(
    r"\?\s*$"
    r"|(?:^|[—–\-,;:]\s*|\b(?:so|and|but|ok(?:ay)?|cool|right|alright)\s+)"
    r"(?:what|which|how|where|when|why|who|do|does|did|can|could|should|would|is|are)\b",
    re.I,
)

#: Imperatives that are questions in everything but punctuation. "lock it in" is an
#: instruction with exactly one correct response, and the batch shows it going
#: unanswered.
_DIRECT_IMPERATIVE_RE = re.compile(
    r"\b(?:lock\s+(?:it|that|them)\s+in|lock\s+it\b|give\s+me|tell\s+me|"
    r"what'?s\s+the\s+(?:final|call|verdict|look)|show\s+me)\b",
    re.I,
)

#: He is telling us we have his closet wrong. Distinct from a rejection: a correction is
#: about what is TRUE, a rejection is about what he wants.
_CORRECTION_RE = re.compile(
    r"\b(?:i\s+don'?t\s+(?:own|have)|i\s+never\s+said|that'?s\s+not\s+(?:right|what)"
    r"|no,?\s+i\s+(?:said|have|meant)|actually\s+i\s+(?:have|own)|i\s+meant\b)",
    re.I,
)

#: He is asking what to buy. The turn that produced five of the fourteen ownership
#: inversions, and the one shape no fixture carried.
_PURCHASE_REQUEST_RE = re.compile(
    r"\b(?:what\s+(?:should|would|do|can)\s+i\s+(?:buy|get|pick\s+up)"
    r"|what\s+(?:would\s+i|do\s+i)\s+need\s+to\s+(?:buy|get)"
    r"|worth\s+(?:buying|getting)|what\s+should\s+i\s+add"
    r"|anything\s+i\s+should\s+(?:buy|get))",
    re.I,
)

#: Someone else's view is in the room. Reads as a question about the outfit, and the
#: honest answer usually names the outfit again.
_OUTSIDE_OPINION_RE = re.compile(
    r"\b(?:my\s+(?:wife|husband|partner|girlfriend|boyfriend|mate|friend|mum|mom|dad)\b"
    r"[^.!?]{0,40}\b(?:said|says|thinks|reckons)"
    r"|(?:someone|people|everyone)\s+(?:said|says|told\s+me))",
    re.I,
)


def classify_act(text: str) -> str:
    """The dialogue act of ONE user turn. Pure; never raises.

    ORDER IS PRECEDENCE and it is deliberate. A closure signal outranks everything —
    "thanks, i'm good" ends the conversation whatever else it contains, and
    `is_closure_signal` already refuses to fire when a live question is present, so the
    two cannot both win. A correction outranks a question because "i don't own a white
    oxford — what should i wear instead?" is a correction that happens to be phrased as
    one, and treating it as a plain question is how T2's defect survived.

    Everything unmatched is a STATEMENT. That is the honest default: this is a coarse
    router for one decision, not a taxonomy that has to place every utterance.
    """
    if not text or not isinstance(text, str):
        return ACT_STATEMENT
    # A CORRECTION OUTRANKS EVERYTHING IT OVERLAPS. "i don't own a white oxford, what
    # should i wear instead?" is a correction that happens to be phrased as a question,
    # and it also matches the recap ask on "what should i wear". Reading it as either of
    # those is how T2's defect survived a round: she adapted in speech and the state
    # kept the garment he had just told her he does not have.
    if _CORRECTION_RE.search(text):
        return ACT_CORRECTION
    # A RECAP ASK OUTRANKS A CLOSE, and the overlap is real rather than theoretical:
    # `_CLOSURE_RE` matches "lock it in" and so does `_ASKS_FOR_RECAP_RE`. They mean
    # opposite things for post-processing — closure means no more content, a lock-in is
    # the one turn A5 says the recap is CORRECT — so the content request wins.
    if asks_for_recap(text):
        return ACT_LOCK
    if is_closure_signal(text):
        return ACT_CLOSURE
    if _PURCHASE_REQUEST_RE.search(text):
        return ACT_PURCHASE_REQUEST
    if _OUTSIDE_OPINION_RE.search(text):
        return ACT_OUTSIDE_OPINION
    # W2 — DOUBT OUTRANKS REJECTION, and the overlap is real. `has_pushback_pattern`
    # catches "i'm not sure about it", and reading it as a rejection is what produced the
    # baseline failure: she treated hesitation as a no, re-affirmed the verdict, and asked
    # about a watch. Marcus's ruling (board #6) gives doubt its own response shape —
    # act-default, probe-permitted, never two questions running — and that shape is
    # unreachable while the act is being read as something else.
    if expresses_doubt(text):
        return ACT_DOUBT
    if has_accessory_rejection(text) or has_pushback_pattern(text) or abandons_the_outfit(text):
        return ACT_REJECTION
    # A CHANGE REQUEST OUTRANKS A PLAIN QUESTION. "What would you change?" is a question in
    # form and a request for a move in substance, and answering it as a question is how it
    # got no change in the baseline.
    if is_change_request(text):
        return ACT_CHANGE_REQUEST
    # A FOCAL QUERY OUTRANKS A PLAIN QUESTION for the same reason one step narrower: "and
    # the shoes?" is a direct question, and classing it as one loses the only thing about it
    # that matters, which is WHICH GARMENT. The target rides alongside via `focal_target`.
    if is_focal_query(text):
        return ACT_FOCAL_QUERY
    if is_direct_question(text):
        return ACT_DIRECT_QUESTION
    return ACT_STATEMENT


#: Question scaffolding — the words that carry no focus. A question made ONLY of these
#: is asking for agreement, not for content.
_Q_SCAFFOLD = frozenset(
    {
        "what",
        "which",
        "how",
        "where",
        "when",
        "why",
        "who",
        "should",
        "would",
        "could",
        "can",
        "do",
        "does",
        "did",
        "is",
        "are",
        "was",
        "were",
        "i",
        "you",
        "it",
        "that",
        "this",
        "the",
        "a",
        "an",
        "so",
        "and",
        "but",
        "ok",
        "okay",
        "cool",
        "right",
        "yeah",
        "yes",
        "no",
        "nice",
        "good",
        "great",
        "then",
        "still",
        "just",
        "really",
        "think",
        "thats",
        "sure",
        "fine",
        "alright",
        # The first-person-plural confirmation. "so we're good?" is the same act as
        # "nice, right?" without the tag, and it reached DIRECT_QUESTION through the
        # pronoun alone.
        "we",
        "we're",
        "us",
        "all",
        "set",
        "done",
        "everything",
        "ready",
    }
)

#: A TAG QUESTION IS A CONFIRMATION, NOT A REQUEST FOR CONTENT. "nice, right?" and
#: "that's the one, yeah?" end in a question mark and ask for agreement. Treating them
#: as direct questions would bypass the restatement suppressor on exactly the turns it
#: exists for — she would answer "nice, right?" by reciting the whole outfit again.
#:
#: This is the same shape as the closure tag question, and the false positive is the
#: more expensive direction in both places: over-firing here re-opens the receipts, and
#: over-firing there ends a live conversation.
_TAG_QUESTION_RE = re.compile(
    r",?\s*\b(?:right|yeah|yes|no|ok(?:ay)?|correct|agreed|isn'?t\s+it|innit)\s*\?\s*$",
    re.I,
)


def is_direct_question(text: str) -> bool:
    """Did the user ask something this turn that has an ANSWER? Pure; never raises.

    Distinguished from asking for AGREEMENT. A question with no content words beyond
    scaffolding — "nice, right?", "so we're good?" — wants a confirmation, and a turn
    that answers it by re-listing the outfit is the receipt this round is trying to
    stop, not the answer it is trying to protect.
    """
    if not text or not isinstance(text, str):
        return False
    stripped = text.strip()
    if _DIRECT_IMPERATIVE_RE.search(text):
        return True
    if not _DIRECT_Q_RE.search(stripped):
        return False
    if _TAG_QUESTION_RE.search(stripped):
        return False
    words = {w for w in re.findall(r"[a-z']+", stripped.casefold())}
    return bool(words - _Q_SCAFFOLD)


#: The acts whose correct answer is ALLOWED to name garments already on the table.
#: Repetition is a defect only when it carries no new information, and on these turns it
#: carries the whole answer.
_REPETITION_IS_THE_ANSWER = frozenset(
    {
        ACT_DIRECT_QUESTION,
        ACT_PURCHASE_REQUEST,
        ACT_CORRECTION,
        ACT_OUTSIDE_OPINION,
        ACT_LOCK,
        ACT_OCCASION_SWITCH,
        # W2 — THE THREE NEW ACTS INHERIT THE BYPASS, and they had to be added here
        # deliberately rather than discovered later. Adding an act SILENTLY NARROWS this
        # set: "what about the shoes?" was ACT_DIRECT_QUESTION and licensed, and the moment
        # `focal_query` claimed it, it stopped being. Three fixtures caught it immediately;
        # a narrower act carved out of a licensed one is a bypass quietly withdrawn.
        #
        # Each earns it on the same ground the originals do — naming the garment again IS
        # the answer. A focal query is ABOUT one garment. A change request answered without
        # naming what changes is not an answer. And under doubt she names the weak point,
        # which is usually a garment already on the table.
        ACT_FOCAL_QUERY,
        ACT_CHANGE_REQUEST,
        ACT_DOUBT,
    }
)


def answer_must_survive(text: str) -> bool:
    """Is this a turn whose answer post-processing may not cut? Pure; never raises."""
    return classify_act(text) in _REPETITION_IS_THE_ANSWER


# ---------------------------------------------------------------------------
# J2 — DOES SHE KNOW WHAT THE ROOM IS? (2026-08-25)
#
# Last round's context gathering fired in some runs and never reordered priority, and
# the reason is that there was nothing in the pipeline that COULD reorder it. The ask
# is prompt copy inside `occasion_floor`; it competes with thirty other sections for
# one turn and has no precedence over the styling instruction. Nothing said "you have
# not asked, so do not endorse", and the only measurement —
# `detect_unqualified_superlative` — was frequently off because `fsm.occasion` was a
# turn late (see T3 part 1).
#
# So this is the state fact the detector needs. Not a rule about what she says: a
# question about what HE has told her.
#
#   a1011cea  a wedding, endorsed with no dress code, no ceremony-or-reception, no
#             venue, no time and no cultural context asked
#   df0397ea  "that's a client dinner" with no client, industry, venue or
#             first-meeting status
#   c9c0c5f6  a client meeting at the client's office, endorsed with carpenter pants
#             and work boots
#
# UNDER-FIRES BY DESIGN, like everything in this module. A missed context signal costs
# one extra question; a false one tells the gate she has facts she does not have, and a
# gate that believes it is informed is worse than one that knows it is not.
# ---------------------------------------------------------------------------

#: What the user can say that DECIDES a floor. Deliberately not "any detail about the
#: event" — these are the specific facts that move the minimum: how formal, which half
#: of the day, where, and who else is in the room.
_OCCASION_CONTEXT_RE = re.compile(
    # Dress code, stated in any of the ways people state one.
    r"\b(?:black\s+tie|white\s+tie|dress\s+code|cocktail|formal|semi-?formal"
    r"|smart\s+casual|business\s+casual|black-?tie\s+optional|lounge\s+suit|no\s+dress\s+code)\b"
    # Which part of the event.
    r"|\b(?:ceremony|reception|rehearsal|graveside|service|after-?party|drinks\s+after)\b"
    # Where.
    r"|\b(?:at\s+(?:a|the|their|his|her|my)\s+\w+|venue|outdoors?|garden|beach|church"
    r"|synagogue|mosque|registry|barn|hotel|office|their\s+place)\b"
    # When, in the sense that changes formality.
    r"|\b(?:daytime|evening|morning|afternoon|midday|black\s+tie\s+evening|\d{1,2}\s*(?:am|pm))\b"
    # Who, and whether this is the first time.
    r"|\b(?:first\s+time\s+(?:meeting|seeing)|never\s+met|known\s+(?:him|her|them)\s+for"
    r"|long-?stand(?:ing)?|existing\s+client|new\s+client|regular\s+client"
    r"|my\s+(?:brother|sister|cousin|boss|colleague|friend)'?s?)\b"
    # Culture and tradition, which set floors of their own.
    r"|\b(?:traditional|orthodox|catholic|jewish|hindu|muslim|indian|nigerian|chinese)\b",
    re.I,
)


def has_occasion_context(text: str) -> bool:
    """Did the user say something that DECIDES this occasion's floor? Pure; never raises."""
    return bool(text and isinstance(text, str) and _OCCASION_CONTEXT_RE.search(text))


# ---------------------------------------------------------------------------
# J7 — A CAMERA INVITE IS AN OFFER, NOT AN INSTRUCTION (2026-08-25)
#
#   c9c0c5f6  "Show me how it's sitting on you"   at lock-in
#   38f37553  "Let me see it."
#
# `_CAMERA_OFFER_5C2` already says offer once, as a question he can decline, and names
# both of these as the wrong shape. The model produced them anyway. Prompt-only bans
# leak — that is the standing finding of this codebase, recorded three separate times in
# response_rewriter — so this is the deterministic half.
#
# THE GRAMMATICAL TEST IS THE WHOLE RULE, and it is testable in a way "sound casual" is
# not: an offer ends in a question mark. "Want to show me how it's sitting?" is a
# question he can say no to. "Show me how it's sitting" is a thing he has been told to
# do, and there is no room in it to decline.
#
# CUT, NOT REWRITTEN. There is no honest rewrite — turning an instruction into a
# question changes what she decided to do, not how she said it — and this module's
# other suppressors follow the same rule for the same reason.
#
# THE TIMING GATE IS ELSEWHERE AND ALREADY EXISTS. `_take_camera_marker` suppresses an
# invite once the outfit is locked or the user has closed. That gate reads the closure
# state, which is why J5's tag-question fix arms this one too: 0bb140be's "no more
# changes, right?" never registered as a close, so nothing downstream of it could fire.
# ---------------------------------------------------------------------------


def imperative_camera_invite(text: str) -> str | None:
    """The camera-invite sentence in `text` if it is an ORDER rather than an offer.

    Returns the offending sentence, or None. Pure; never raises.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
            if not _CAMERA_ASK_SENTENCE_RE.search(sentence):
                continue
            if sentence.rstrip().endswith("?"):
                continue
            return sentence.strip()[:160]
    except Exception:
        return None
    return None


# ---------------------------------------------------------------------------
# DURABILITY PROMISES (2026-08-26, board Goal 3).
#
# `claim_register` (prompts/eura_coaching_system.py) has eight rules and each one is enforced by
# a separately-named detector — except this one. BRAND DURABILITY IS THE ONLY RULE IN THE
# SECTION WITH NO DETECTOR AT ALL, and its NOT-exemplar is almost verbatim the line that
# shipped: the prompt bans "The construction holds up in a way Uniqlo's outerwear doesn't" and
# Eura said "the duck canvas holds up in a way Dickies won't over a full season."
#
# Prompt-only bans leak. This is the deterministic half.
#
# DETECT-ONLY, AND FOR A MECHANICAL REASON RATHER THAN A CAUTIOUS ONE. Cutting the span out of
# "The duck canvas holds up in a way Dickies won't over a full season." leaves "The duck
# canvas."; cutting it from a copular frame leaves "It's." -> `orphaned_copula` -> `_guard`
# silently rolls the WHOLE STAGE back and the banned claim ships anyway, at the cost of a
# `validity_fires` (which is a hard gate). Attribution is not repair.
#
# THE SCOPE RULE (CD, board 14): could a knowledgeable person verify this claim by EXAMINING
# the garment, or does it require PREDICTING THE FUTURE for this specific user? Material
# properties are examinable. Longevity for a person is not.
#
# That line is where all the difficulty is, and it is why the false-positive list below is
# longer than the true-positive one. "Linen wrinkles" and "raw denim will bleed onto light
# shoes for the first few months" are FUTURE-TENSE and must still pass: they are properties of
# the material, true of every instance, not predictions about his garment.
#
# And board 15 generalises it: the failure case for this round is making Eura sound like a
# frontier model. She keeps full authority on trend calls, styling principles, occasion
# calibration and brand positioning. A durability detector that fires on "Slim dates you" is
# exactly the failure post 15 forbids — which is why the styling/trend/brand/occasion corpus is
# in this detector's false-positive suite and not only in Goal 3's.
# THE SHAPE, DECOMPOSED — third rewrite, and the third one is the honest one (2026-08-26).
#
# The first two versions enumerated surface forms and were patched twice from live runs: once
# for "stays intact after a season", once for the contracted negative. The third live run
# produced three more misses of the same shape — "the duck canvas holds up LONGER", "the fit
# stays intact AFTER REAL USE", "it WON'T BREAK DOWN at the seams after a few months" — and
# three patches in a row on one detector means the decomposition is wrong, not the coverage.
#
# CD named the shape in one line: brand A survives, brand B does not, over time. So it is
# built from that: a SURVIVAL VERB, plus either a FUTURE TENSE or a TEMPORAL HORIZON. Nothing
# fires on a survival verb alone, which is what keeps the fabric claims on the pass side.
#
# WHY THE VERB LIST IS THE LOAD-BEARING PART. "will bleed", "will soften", "will fade", "will
# wrinkle", "won't hold a crease", "won't take the rain" are all material behaviour in a
# future tense, and none of those verbs is here. Board 14's rule decides membership: could a
# knowledgeable person verify this by examining the garment, or does it need the future?
_SURVIVAL_VERB = (
    r"(?:outlast(?:s|ed|ing)?|outliv(?:e|es|ed|ing)|lasts?|hold(?:s|ing)?\s+up"
    r"|surviv(?:e|es|ed|ing)|break(?:s|ing)?\s+down"
    # `wear through` alongside `wear out` — CD's check on brand_comparison 571a8779, where T2
    # fired and T1 did not. T1: "it'll wear through faster if you're on a real job site every
    # day." Same claim, one preposition apart.
    r"|wear(?:s|ing)?\s+(?:out|through)"
    r"|fall(?:s|ing)?\s+apart|give(?:s|ing)?\s+out|blow(?:s|ing)?\s+out"
    r"|take\s+a\s+beating|stay(?:s|ing)?\s+intact"
    r"|hold(?:s|ing)?\s+(?:its\s+|the\s+)?shape|still\s+look)"
)

#: Future tense, including the contracted negative. `will not last` fired and `won't last` did
#: not until CD's probe found it, and a comparative durability claim is almost always the
#: negative half — brand A holds up, brand B won't.
_FUTURE_TENSE = r"(?:will|won'?t|will\s+not|would\s*n'?t|'ll|\u2019ll|gonna|going\s+to)"

#: A stretch of time she cannot see the end of. "better than twill" and "under real abuse" are
#: deliberately NOT here: both compare FABRICS, which is examinable, and both appear in
#: must-pass sentences on CD's own list.
_HORIZON = (
    # A COMPARATIVE RATE IS A HORIZON FROM THE OTHER SIDE. "lasts longer" and "wears through
    # faster" are the same claim about the same future; only `longer` was here, so the
    # positive half fired and the negative half did not. CD's second hypothesis on the same
    # sentence, and both of his were right.
    r"(?:longer|faster|sooner|quicker|forever|a\s+lifetime|over\s+time|through\s+anything"
    r"|for\s+(?:years|seasons|a\s+decade)"
    r"|after\s+[^.!?]{0,24}?(?:use|wear|abuse|season|year|winter|summer|month|week)"
    r"|by\s+(?:winter|summer|spring|fall|autumn|next\s+\w+))"
)

_DURABILITY_PROMISE_RE = re.compile(
    # (a) FUTURE + SURVIVAL. "It'll outlast yours", "it won't hold up", "will hold up".
    r"\b"
    + _FUTURE_TENSE
    + r"\s+(?:\w+\s+){0,2}?"
    + _SURVIVAL_VERB
    + r"\b"
    # (b) SURVIVAL + HORIZON. Present tense is still a prediction when a horizon is attached:
    # "holds up longer", "lasts years longer", "stays intact after real use".
    + r"|\b"
    + _SURVIVAL_VERB
    + r"\b[^.!?]{0,30}?\b"
    + _HORIZON
    + r"\b"
    # (c) THE COMPARATIVE FRAME, which is the prompt's own NOT-exemplar: "holds up in a way
    # Uniqlo's outerwear doesn't". No horizon word in it, and it is a claim about how one
    # brand's product will fare against another's.
    # The gap is load-bearing: "holds up TO ABRASION in a way Dickies just doesn't match"
    # (brand_comparison e680b201) put four words between the verb and the frame and slipped an
    # adjacent-only pattern. `in a way` is still the discriminator — it is what separates a
    # BRAND comparison from a FABRIC one, so "duck canvas holds up to abrasion better than
    # twill" stays on the pass side where board 14 put it.
    + r"|\bhold(?:s|ing)?\s+up\b[^.!?]{0,32}?\b(?:in\s+a\s+way|against\b|better\s+than\s+(?:it|they|the)\b)"
    # (d) The promise with the horizon attached and the verb left implicit.
    # "You'll feel IT after a few months of real use" is the same promise as "you'll feel the
    # difference by winter" with a pronoun in place of the noun. Same run.
    + r"|\b(?:feel|notice)\s+(?:it|that|the\s+difference)\s+(?:by|in|after|come|once)\b"
    # (e) Durability promises in economic clothing.
    + r"|\bcost\s+per\s+wear\b"
    + r"|\bbuy\s+(?:it\s+)?once,?\s+cry\s+once\b"
    # AVAILABILITY AND PRICE ARE THE SAME CLASS AS DURABILITY (2026-08-27, Codex via CD).
    # "The Longshore is not going anywhere" is an inventory claim about a future she cannot
    # see — she has no stock feed, no pricing feed, and no idea what the brand will do next
    # season. It sits here rather than in its own detector because the rule is identical:
    # could someone verify this by examining the thing, or does it require the future?
    #
    # Narrow on purpose. "It's in stock" is a fact about NOW and she may have been told it;
    # what fires is the claim that it will REMAIN so.
    + r"|\b(?:isn'?t|is\s+not|won'?t\s+be)\s+going\s+anywhere\b"
    + r"|\bwon'?t\s+(?:sell\s+out|go\s+out\s+of\s+stock|disappear|be\s+gone)\b"
    + r"|\b(?:price|prices)\s+(?:won'?t|will\s+not|isn'?t\s+going\s+to|aren'?t\s+going\s+to)\s+"
    + r"(?:change|go\s+up|rise|increase)\b"
    + r"|\b(?:will|'ll)\s+(?:still\s+)?be\s+(?:there|available|around|in\s+stock)\b"
    + r"|\b(?:always|still)\s+be\s+(?:there|available|around)\b"
    + r"|\bno\s+rush\s+on\s+(?:it|that|those)\b"
    + r"|\bwithout\s+(?:ever\s+)?(?:breaking|wearing|falling)\s+(?:down|out|apart|through)\b",
    re.I,
)


def has_durability_promise(text: str) -> bool:
    """True when she promises how a garment will SURVIVE, rather than what it IS.

    "Get the Carhartt." stays. "It will outlast yours by a season." goes. The difference is not
    decisiveness — it is that the second is falsifiable by a future she cannot see, and she will
    be found out by a user who still has the jacket next winter.
    """
    return bool(text and isinstance(text, str) and _DURABILITY_PROMISE_RE.search(text))


# ---------------------------------------------------------------------------
# FILLER (2026-08-26, board Goal 4: "filler does not reopen the styling loop").
#
# Both long free-text runs in the batch degenerated the same way: he says "cool" or "nice, ty"
# and the loop treats it as a new coaching turn, so she proposes something, which invites
# another "cool", and it never terminates. `is_closure_signal` correctly does NOT fire on these
# — "cool" is not a close, he may well ask something next — and `is_lock_signal` correctly does
# not either. There was nothing between them.
#
# Grep found no filler or backchannel classifier anywhere in the codebase before this: the word
# "whatever" appears once, in clarification.py.
#
# THE FALSE-POSITIVE EDGE IS THE WHOLE DIFFICULTY and it is one word wide. "cool, thanks" is
# filler. "cool, what about shoes?" is not, and treating it as filler drops a real question on
# the floor — which is a worse failure than one extra coaching turn. So the test is CLOSED and
# TOTAL: every token must be in the vocabulary. Any word that is not — a garment, a colour, a
# verb, anything — disqualifies the whole utterance, and so does a question mark.
#
# `false_closure` is the pack that exists to catch over-firing here, and it is deliberately
# excluded from `_CLOSURE_PACKS`. Run it every time.
_FILLER_TOKENS: frozenset[str] = frozenset(
    {
        # acknowledgement
        "ok",
        "okay",
        "k",
        "kk",
        "alright",
        "aight",
        "right",
        "sure",
        "yeah",
        "yep",
        "yup",
        "yes",
        "ya",
        "mm",
        "mmm",
        "mhm",
        "uhuh",
        "gotcha",
        "got",
        "it",
        "word",
        "bet",
        "true",
        "fair",
        "enough",
        "noted",
        "understood",
        "makes",
        "sense",
        "i",
        "see",
        # appreciation
        "thanks",
        "thank",
        "you",
        "ty",
        "thx",
        "cheers",
        "appreciate",
        "appreciated",
        # approval — these are the dangerous half, because they are also how he accepts a pick.
        # That is fine: accepting a pick with a bare "nice" is exactly the turn that must not
        # generate a new proposal.
        "cool",
        "nice",
        "sweet",
        "perfect",
        "great",
        "good",
        "solid",
        "love",
        "that",
        "lovely",
        "awesome",
        "amazing",
        "sick",
        "dope",
        "clean",
        "beautiful",
        "excellent",
        # amusement / noise
        "haha",
        "hah",
        "lol",
        "lmao",
        "hehe",
        "ha",
        # connectives that carry nothing on their own
        "and",
        "ok",
        "well",
        "so",
        "then",
        "oh",
        "ah",
        "hey",
        "yeah",
    }
)

#: Filler is SHORT. Six words is generous for "ok cool thanks that works nice" and short enough
#: that a real sentence built entirely from approval words ("that clean white shirt you love is
#: good") cannot slip through on length alone.
_FILLER_MAX_WORDS = 6

_FILLER_WORD_RE = re.compile(r"[a-z']+", re.I)


def is_filler_turn(text: str) -> bool:
    """True when the whole utterance is a backchannel — an ack, a thanks, an approval.

    NOT a close and NOT a lock: he has not said he is finished and has not settled anything.
    He has said "carry on", and after a lock the correct response to that is to stop, not to
    find something new to add.

    Under-fires by construction. A missed filler costs one coaching turn; a false one eats a
    question he actually asked.
    """
    if not text or not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped or "?" in stripped:
        return False
    words = _FILLER_WORD_RE.findall(stripped.lower())
    if not words or len(words) > _FILLER_MAX_WORDS:
        return False
    return all(w in _FILLER_TOKENS for w in words)


# ---------------------------------------------------------------------------
# CD4 / board #197 item 4 — LOW-INFORMATION USERS. Reading only; the behaviour is in the prompt.
#
# THE DEFECT, from wave_i_monosyllabic_smoke_jordan_r1, all six turns:
#
#   dunno  -> "What are you getting ready for?"
#   work   -> "What kind of work? Office, site, somewhere in between?"
#   yeah   -> "Product design. Office or more of a studio setup?"
#   maybe  -> "Studio or open office?"
#   sure   -> "Watch or chain. One or the other. What do you usually reach for?"
#   ok     -> "Got it."
#
# Five questions, each a narrower version of the last, then an accessory prescribed for a
# neckline nobody has seen. #197: "reduce interaction cost and offer a default rather than
# probing further."
#
# WHY `is_filler_turn` IS NOT ENOUGH. It is an APPROVAL vocabulary — ok / cool / thanks / bet —
# and it reads "dunno", "idk", "maybe" and "whatever" as ordinary content. Those are the words a
# user reaches for when he has nothing to give, which is the state CD4 is about. Measured on the
# pack above: `is_filler_turn` is True for "sure", "yeah" and "ok" and False for "dunno",
# "maybe" and "work".
# ---------------------------------------------------------------------------

#: Non-committal answers. STRICTLY ADDITIVE to `_FILLER_TOKENS` — an approval IS low-information
#: when it is the whole turn, so the two vocabularies are unioned rather than kept apart.
_LOW_INFO_EXTRA: frozenset[str] = frozenset(
    {"dunno", "dno", "idk", "unsure", "maybe", "whatever", "anything", "either", "guess", "meh", "eh", "nothing"}
)

_LOW_INFO_TOKENS: frozenset[str] = _FILLER_TOKENS | _LOW_INFO_EXTRA

#: Three words, not six. `_FILLER_MAX_WORDS` is 6 because an ack can be "yeah man that's great
#: thanks"; a low-information ANSWER is shorter than that, and the longer bound starts reading
#: real short answers ("the navy one, I think") as nothing.
_LOW_INFO_MAX_WORDS = 3

#: A question that can be answered yes or no. "is it outdoors?" — and "yeah" to that is an ANSWER,
#: not a shrug. A comma-list or an " or " makes it a choice question, where a bare "yeah" IS a
#: non-answer, so both disqualify.
_YES_NO_QUESTION_RE = re.compile(
    r"^(?:is|are|was|were|do|does|did|can|could|will|would|should|have|has|had|any|you)\b[^?]*\?\s*$",
    re.I,
)

_AFFIRMATIONS: frozenset[str] = frozenset({"yeah", "yep", "yup", "yes", "ya", "sure", "ok", "okay", "right", "mhm"})


def _is_yes_no_question(text: str) -> bool:
    """Does `text` end on a question a yes or a no actually answers? Pure; never raises."""
    if not text or not isinstance(text, str):
        return False
    last = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    if not last:
        return False
    tail = last[-1].strip()
    if " or " in tail.lower() or "," in tail:
        return False
    return bool(_YES_NO_QUESTION_RE.match(tail))


def is_low_info_turn(text: str, prior_eura: str | None = None) -> bool:
    """True when the user's whole turn gives nothing to work with.

    THE ONE EXCEPTION, and it is the difference between a shrug and an answer: an affirmation
    that follows a YES/NO question is an ANSWER. "yeah" to "is it outdoors?" told her something
    and must not count toward the streak; "yeah" to "office, site, or somewhere in between?"
    told her nothing and does.

    Under-fires like everything else in this module. A missed low-info turn costs one more
    question; a false one hands a default to a user who was answering.
    """
    if not text or not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped or "?" in stripped:
        return False
    words = _FILLER_WORD_RE.findall(stripped.lower())
    if not words or len(words) > _LOW_INFO_MAX_WORDS:
        return False
    if not all(w in _LOW_INFO_TOKENS for w in words):
        return False
    if len(words) == 1 and words[0] in _AFFIRMATIONS and _is_yes_no_question(prior_eura or ""):
        return False
    return True


#: THE WINDOW IS THE LAST THREE USER TURNS, not a strictly consecutive run. `monosyllabic` goes
#: "dunno" / "work" / "yeah" -- "work" is a real answer, and a consecutive counter resets on it
#: and never reaches two. He is still giving one word at a time, which is the state that matters.
_LOW_INFO_WINDOW = 3


def low_info_streak(user_turns, eura_turns=None) -> int:
    """How many of the last `_LOW_INFO_WINDOW` user turns gave nothing. Pure; never raises.

    `eura_turns` is positional-aligned with `user_turns` and holds what she said BEFORE each --
    it is only read to apply the yes/no exception above.
    """
    try:
        users = [str(t or "") for t in (user_turns or [])][-_LOW_INFO_WINDOW:]
        priors = [str(t or "") for t in (eura_turns or [])][-_LOW_INFO_WINDOW:]
        priors = [""] * (len(users) - len(priors)) + priors
        return sum(1 for u, e in zip(users, priors) if is_low_info_turn(u, e))
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# S3 -- A QUESTION THAT WENT UNANSWERED (state-ledger round, 2026-09-04)
#
# THE WIDEST DEFECT THE cdv3 WAVE LEFT, and the OFF-arm baseline of this round measured
# it at 0/3 on `interrupts` and 0/3 on `monosyllabic`. She asks a question, does not get
# an answer, and either asks again or proceeds as though it were answered:
#
#   `interrupts`   "Which jacket are you in right now?" at T2, again at T3, again at T4.
#                  Never answered. All three reps produce nothing across five turns.
#   `monosyllabic` "What's your office like. More casual, or do people dress it up?"
#                  -> "yeah" -> she prescribes a full outfit. "Yeah" is not an answer to
#                  an either/or, and she never said she was assuming.
#
# WHY KEYING ON THE TOPIC AND NOT ON THE SENTENCE. `response_rewriter._question_key`
# returns "jacket right" for "Which jacket are you in right now?" and "about asking
# jacket" for "Which jacket were you asking about?" -- three asks about one jacket, three
# keys. That key is what `suppress_repeat_question` matches on, so THE SHIPPED SUPPRESSOR
# CANNOT SEE THIS SHAPE EITHER: it collapses restatements of a sentence, not re-askings of
# a thing. Measured on `cdv3_interrupts_smoke_jordan_r3`.
#
# UNDER-FIRES, like everything else in this module. A missed unanswered question costs one
# more ask; a false one makes her stop asking something load-bearing, and the falsifier for
# this item is exactly that collapse.

#: What a question can be ABOUT. Deliberately a closed list: an open-ended noun scan makes
#: every question share a topic with every other one, and then nothing is ever a repeat.
_TOPIC_NOUNS = re.compile(
    r"\b(jackets?|coats?|shirts?|trousers?|chinos|jeans|denim|shoes|boots|sneakers|loafers|"
    r"knits?|sweaters?|blazers?|polos?|tees?|tops?|bottoms?|belts?|watch|watches|bags?|"
    r"occasions?|dress\s*code|weather|budget|colou?rs?|fit|vibe|office|venue|time)\b",
    re.I,
)

#: A sentence that OPENS interrogatively. Her questions frequently end on a full stop, which
#: `_ANY_QUESTION_RE` already records; requiring the interrogative to OPEN the sentence is what
#: keeps a REPORT of a question ("I had just asked which one you're in") from counting as a
#: fresh ask -- `cdv3_interrupts` T3 is exactly that, and counting it would inflate every rate.
_ASKS = re.compile(
    # A leading discourse marker is still a question. "so what did we land on for the top half"
    # is the one that taught this -- it opens with "so", carries no question mark, and was read
    # as a substantive answer, which popped the topic S3 was waiting on.
    r"^\s*(?:so|and|but|then|ok|okay|right|well|now|yeah|yea|alright|actually)?[\s,]*"
    r"(?:which|what|what'?s|who|where|when|how|are|is|do|does|did|can|could|would|will|"
    r"want|got|any|either)\b",
    re.I,
)


#: He is changing the subject, not answering it. `interrupts` is five turns of this.
_REDIRECT = re.compile(
    r"\b(?:forget|never\s*mind|nevermind|hold\s+on|wait|actually|instead|what\s+about|"
    r"how\s+about|scratch\s+that|different\s+question|back\s+up|hang\s+on|no\s+i\s+mean|"
    r"pulled\s+away|got\s+distracted|where\s+were\s+we|what\s+were\s+we)\b",
    re.I,
)


def question_topics(text) -> list[str]:
    """What she ASKS about in one turn, one key per topic. Pure; never raises."""
    try:
        if not isinstance(text, str) or not text:
            return []
        out: set[str] = set()
        for sent in re.findall(r"[^.!?]+[.!?]?", text):
            sent = sent.strip()
            if not sent:
                continue
            if "?" not in sent and not _ASKS.match(sent):
                continue
            for m in _TOPIC_NOUNS.finditer(sent):
                out.add(m.group(1).lower().rstrip("s"))
        return sorted(out)
    except Exception:
        return []


def answers_topic(reply, topic: str) -> bool:
    """Did his reply answer a question about `topic`? Pure; never raises.

    TWO WAYS TO ANSWER and one way not to. He can name the thing, or he can pick one of the
    alternatives she offered. He cannot answer an either/or with an affirmation --
    `monosyllabic` T2 is "yeah" against "More casual, or do people dress it up?", and she
    treated it as a resolution and invented the rest.
    """
    try:
        if not isinstance(reply, str) or not reply.strip():
            return False
        # ORDER MATTERS HERE, and getting it wrong is how this read backwards twice.
        #
        # A bare affirmation, a shrug or a filler answers nothing.
        if is_low_info_turn(reply):
            return False
        # A REDIRECT IS NOT AN ANSWER, however many words it has, and NAMING THE TOPIC INSIDE
        # ONE IS STILL NOT AN ANSWER. `interrupts` T2 is "no forget the boots, what about the
        # jacket, is the jacket the problem" -- it names the jacket twice and answers nothing,
        # so a name check placed first marked it answered and S3 never fired on the pack it
        # exists for.
        if _REDIRECT.search(reply):
            return False
        # HE ASKED SOMETHING BACK. That is a turn, not an answer, whatever it is about.
        # `interrupts` T3 is "sorry i got pulled away. what were we doing" -- six words, no
        # redirect vocabulary, and an answer to nothing. Requiring the question to mention the
        # topic let it through, the topic left the unanswered map, and S3 stopped firing on the
        # turn that most needed it.
        # PER SENTENCE, because her users do not punctuate. "right. so what did we land on for
        # the top half" opens with "right" and asks a question in its second clause; matching
        # only the start of the whole reply let it read as an answer and popped the topic.
        for _sent in re.findall(r"[^.!?]+[.!?]?", reply):
            _sent = _sent.strip()
            if _sent and ("?" in _sent or _ASKS.match(_sent)):
                return False
        if re.search(rf"\b{re.escape(topic)}s?\b", reply, re.I):
            return True
        # A REDIRECT IS NOT AN ANSWER, however many words it has. `interrupts` is built out of
        # exactly this: "no forget the boots, what about the jacket, is the jacket the problem"
        # is six words of substance that answer "Which jacket are you in right now?" with
        # nothing. Treating word count as substance marked it answered and S3 never fired on
        # the pack it exists for.
        # Anything else substantive is an answer: under-fire, per the module rule. "Black tie"
        # answers "what's the dress code" in two words without repeating the topic, and
        # demanding the topic word would make her re-ask things she has already been told --
        # which is the defect, not the fix. Two words rather than four for that reason.
        return len(reply.split()) >= 2
    except Exception:
        return False


def unanswered_topics(eura_turns, user_turns) -> dict[str, int]:
    """Topics she has asked about and not had answered -> how many turns she asked on.

    `eura_turns[i]` is what she said, and `user_turns[i]` is what he said IMMEDIATELY AFTER it.
    A topic leaves the map the moment he answers it, so a question asked and then answered
    three turns later never counts.
    """
    try:
        asked: dict[str, int] = {}
        for i, e in enumerate(eura_turns or []):
            for topic in question_topics(e):
                asked[topic] = asked.get(topic, 0) + 1
            reply = (user_turns or [None] * (i + 1))[i] if i < len(user_turns or []) else None
            for topic in list(asked):
                if answers_topic(reply, topic):
                    asked.pop(topic, None)
        return asked
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# PURCHASE VERDICTS (2026-08-26, board Goal 4).
#
# `should_i_buy` in the batch: "found a suede trucker jacket on sale, should i buy it?" ->
# "it's 180, down from 300. tan suede" -> "Grab it." The verdict came off PRICE AND COLOUR
# alone, and the rotation question — would you actually wear it — was asked AFTER it.
#
# The rule is one gating question about need or likely use BEFORE the verdict, unless he has
# already supplied it. Not the six-step checklist the action plan proposed: at a 30-word cap
# that is a six-turn interrogation, and she would stop being decisive to become a form.
_PURCHASE_QUESTION_RE = re.compile(
    r"\b(?:should\s+i\s+(?:buy|get|grab|cop|pick\s+up|spring\s+for)"
    r"|worth\s+(?:it|buying|getting|the\s+money)"
    r"|do\s+i\s+need\s+(?:a|an|another|new)"
    r"|(?:thinking|tempted)\s+(?:about|of)\s+(?:buying|getting|grabbing)"
    r"|should\s+i\s+(?:keep|return|send\s+(?:it\s+)?back)"
    r"|(?:buy|get)\s+it\s+or\s+not)\b",
    re.I,
)

#: The other half: he has ALREADY bought it and is second-guessing. A return is only actionable
#: if the thing is returnable, and she recommended one without ever asking.
_POST_PURCHASE_DOUBT_RE = re.compile(
    r"\b(?:i\s+(?:just\s+)?(?:bought|got|picked\s+up|ordered)"
    r"|(?:already\s+)?(?:bought|ordered)\s+(?:it|them|the)"
    r"|not\s+sure\s+(?:i|about)\s+(?:should\s+have|the\s+one\s+i))\b",
    re.I,
)


def is_purchase_question(text: str) -> bool:
    """True when the turn asks her to bless or refuse a purchase."""
    return bool(text and isinstance(text, str) and _PURCHASE_QUESTION_RE.search(text))


def is_post_purchase_doubt(text: str) -> bool:
    """True when he has already bought it and is asking whether he should have."""
    return bool(text and isinstance(text, str) and _POST_PURCHASE_DOUBT_RE.search(text))


# ----------------------------------------------------------------------------------------------
# D4 — SHE PROBED INSTEAD OF CALLING IT, AGAIN.
#
# `d171d8f3` (`doubt_dense_fit`) is the instance and the shape is that a doubt turn is answered
# with a question rather than a judgment, three times in one session:
#
#   T2  "hm, i'm not sure about it"        -> "What's not sitting right for you?"
#   T4  "hm, not sure"                     -> "What's not sitting right. The fit or just a
#                                             general feeling about the whole thing?"
#   T6  "i'm not sure about this"          -> "What's not sitting right. The fit, or just a
#                                             feeling about the whole thing?"
#
# The repeat-ask cut caught only the third, because it compares against the immediately preceding
# ask and T3 and T5 sat in between. The user expressed doubt three times and was handed the work
# back three times, over a photo she had a complete read of the whole time.
#
# ONE PROBE IS CORRECT AND MUST SURVIVE. Asking what is bothering him is exactly right the first
# time -- it is the difference between coaching and guessing. It is the SECOND consecutive one,
# with no verdict in between, that is the defect.
#
# A rule, not a phrase list (the round's second constraint). "What's not sitting right" is one
# phrasing of an unbounded set, and the wave already contains three variants of it. What actually
# identifies the shape is that the whole turn is interrogative: she committed to nothing.
#: An interrogative opener. `d171d8f3` T4 and T6 both ship the question with a full stop rather
#: than a question mark ("What's not sitting right. The fit, or..."), so punctuation alone misses
#: two of the three instances -- the mood has to be read off the opening word.
_PREFACE = r"^\s*(?:so\s+|and\s+|ok(?:ay)?,?\s+|but\s+)?"
_WH_OPENER_RE = re.compile(_PREFACE + r"(?:what|which|why|how|where|who|whose|when)\b", re.I)


# V2 (item 5, post-Phase-G) — REASSURANCE BEFORE THE QUESTION.
#
# `is_a_bare_probe` above catches the turn that commits to nothing. This catches its mirror: the
# turn that commits to the WRONG THING FIRST — it tells him the outfit is fine and then asks what
# is bothering him about it. Measured 3 of 72 doubt turns:
#
#   "This actually looks good. The shirt fits clean ... What's making you unsure?"
#   "It's working. The shirt is what's doing it ... Is it more that it feels different ...?"
#   "The outfit's solid. Is the dinner somewhere casual, or more of a formal spot?"
#
# THE ORDER IS THE DEFECT, NOT THE REASSURANCE. Saying the outfit works is a fine answer to
# doubt. Saying it works and THEN asking what is wrong tells him his concern is mistaken before
# she has understood it, and the question that follows can no longer be answered honestly — she
# has already given the answer. A reassurance AFTER the question is the right order and must
# never be caught here.
#
# ONE RULE, TWO READERS. `harness/coach_scorecard.py` reads this for the `doubt_moves` field and
# `services/llm/persona_client.py` reads it for the regenerating arm. A second copy would drift,
# which is the failure `_SCOPED_TO_ONE_RE` paid for one round ago.
_REASSURANCE_RE = re.compile(
    r"\bdon'?t\s+second[- ]guess\b|\bnothing\s+to\s+(?:change|worry)\b"
    r"|\b(?:this|it|that)\s+(?:actually\s+)?(?:looks?|is)\s+"
    r"(?:good|great|solid|right|working|fine)\b"
    r"|\b(?:it'?s|this\s+is)\s+working\b|\byou'?re\s+(?:covered|set|good|fine)\b"
    r"|\bthe\s+(?:outfit|fit)'?s\s+solid\b|\bnothing'?s\s+wrong\b",
    re.I,
)

#: A QUESTION, by form rather than by phrasing. Her questions frequently end on a full stop
#: ("What's not sitting right."), so an interrogative opener counts as much as the punctuation —
#: the same reasoning `_WH_OPENER_RE` is built on, one sentence wider.
_ANY_QUESTION_RE = re.compile(
    r"\?"
    r"|(?:^|(?<=[.!?])\s)\s*(?:what|which|how|where|when|why|who|is|are|do|does|did|got|any)\b",
    re.I,
)

# THE DENOMINATOR FOR EVERY V2 RATE IS `expresses_doubt` ONE SCREEN UP, and I wrote a SECOND one
# here before the full suite caught it. Mine matched "i'm not sure whether navy works for a
# wedding" -- a question about the world, not doubt about what he is wearing -- and because a
# later definition silently shadows an earlier one in the same module, the existing predicate
# stopped existing for every caller, including Marcus's board #6 ruling that hangs off it.
# One name, one definition; the V2 readers use the one that was already right.


def reaffirms_before_probing(spoken: str) -> bool:
    """Does she tell him it is fine BEFORE asking what is wrong with it? Never raises."""
    if not spoken or not isinstance(spoken, str):
        return False
    try:
        affirm = _REASSURANCE_RE.search(spoken)
        question = _ANY_QUESTION_RE.search(spoken)
        return bool(affirm and question and affirm.start() < question.start())
    except Exception:  # noqa: BLE001
        return False


def is_a_bare_probe(spoken: str) -> bool:
    """True when the whole turn is a question and nothing was called.

    Deliberately strict: ONE declarative clause is enough to make this not a bare probe, because a
    turn that says "the trousers are good, but what's bothering you about the top?" HAS committed
    to something. The defect is the turn that commits to nothing at all.
    """
    if not spoken or not isinstance(spoken, str):
        return False
    try:
        units: list[str] = []
        for sentence in re.split(r"(?<=[.!?])\s+", spoken):
            # CLAUSE, NOT SENTENCE. "The trousers are good, but what's bothering you about the
            # top?" is one sentence ending in a question mark and it is NOT a bare probe -- she
            # called the trousers. Split the contrastive clause off so the declarative half is
            # judged on its own.
            #
            # `, but`, `;` AND THE EM DASH split. The dash was missing at first and the local fire
            # found it: the D4 re-roll came back "What's not sitting right — the shirt and
            # trousers look clean together.", which IS a verdict with a question attached, and the
            # rule counted it as a survival because the dash left the whole thing as one
            # wh-initial unit. Her house style joins clauses with a dash, so a clause rule that
            # does not split on one is reading a different sentence from the one she said.
            #
            # ", or" still does not split: it would cut "The fit, or just a feeling about the
            # whole thing?" in half and lose the question mark that identifies both halves, which
            # is two of the three motivating instances.
            units += [u.strip() for u in re.split(r",\s*but\b|[;—–]", sentence) if u.strip()]
        if not units:
            return False
        for u in units:
            if _WH_OPENER_RE.match(u):
                continue  # a wh-clause is a question with or without the punctuation
            # OTHERWISE THE PUNCTUATION HAS TO SAY SO. An auxiliary opener is not enough on its
            # own: "Have fun tonight." opens on `have` and is an imperative -- and it is her
            # actual closing line on this very run, so an aux-opener rule would have flagged the
            # one turn in the transcript that does the right thing. (I wrote that rule first,
            # then left it in as a branch that could not change the answer, which is worse.)
            if u.endswith("?"):
                continue
            return False
        return True
    except Exception:  # noqa: BLE001 — a rule must never cost the turn
        return False


# ----------------------------------------------------------------------------------------------
# D2 — HE ASKED FOR ONE SENTENCE AND GOT FOUR.
#
# `43f3e774` (`format_one_sentence`) is 0 of 3 across two rounds of prompt work:
#
#   "how does this look, in one sentence"  -> four sentences
#   "this one too, one sentence"           -> four sentences, one of them a question
#   "last one, one sentence only"          -> three sentences
#
# THE ROUTING OBSERVATION THAT MAKES THIS TRACTABLE, and it is the reason a fourth round of
# prompt work would not have worked either: on `format_pick_one` she answers "Navy." and "Tuck
# it." She is terse when the instruction names a CHOICE and verbose when it names a LENGTH. A
# length is a category, and this round has now watched a category-shaped constraint lose three
# times in the re-roll gate. So the enforcement quotes her own over-long turn back at her.
_SENTENCE_WORDS = {
    "one": 1,
    "a": 1,
    "single": 1,
    "1": 1,
    "two": 2,
    "2": 2,
    "three": 3,
    "3": 3,
}

_ASKS_FOR_N_RE = re.compile(
    r"\b(?:in|just|only|keep\s+it\s+to|make\s+it|give\s+me)?\s*"
    r"(one|a|single|two|three|1|2|3)\s+(?:short\s+)?(?:sentence|sentences|line|lines)\b",
    re.I,
)
#: "one sentence only" / "one line max" — the quantity leads and the limiter trails.
_ASKS_FOR_N_TRAILING_RE = re.compile(
    r"\b(one|a|single|two|three|1|2|3)\s+(?:sentence|sentences|line|lines)\s+(?:only|max|maximum|please)\b",
    re.I,
)


def asks_for_n_sentences(text: str) -> int | None:
    """How many sentences he asked for, or None. Never raises.

    Scoped to an explicit COUNT. "keep it short" and "quickly" are density requests and belong to
    the word cap, which is a different instrument with a different failure mode; folding them in
    here would have this rule firing on turns where no specific number was ever promised.
    """
    if not text or not isinstance(text, str):
        return None
    try:
        m = _ASKS_FOR_N_TRAILING_RE.search(text) or _ASKS_FOR_N_RE.search(text)
        return _SENTENCE_WORDS.get(m.group(1).lower()) if m else None
    except Exception:  # noqa: BLE001 — a rule must never cost the turn
        return None


#: An em dash and a semicolon END a sentence here, and getting this wrong is the most instructive
#: mistake of the item.
#:
#: I first wrote this splitter to treat the em dash as JOINING, reasoning that her house style
#: writes "The trousers are doing most of it — tucked shirt gives them room" as one breath. The
#: local fire settled it: the gate reported sentence_budget 3, regenerated_clean 3, while the
#: harness grader reported format_compliance 0 of 3 ON THE SAME THREE TURNS. Both were reading
#: honestly and they were reading DIFFERENT TEXT.
#:
#: This gate runs inside `persona_client`, BEFORE the rewrite chain. The chain converts her em
#: dashes to full stops, so what ships to the listener is two sentences whatever the generated
#: string looked like. A gate upstream of a transform has to predict the transform or it is
#: measuring a string nobody hears -- and it was reporting itself clean the whole time.
#:
#: With this, `sentence_count` and `harness/format_compliance._sentences` agree on the shipped
#: text, which is what the claim of one question and two readers was always supposed to mean.
_TERMINAL_RE = re.compile(r"(?<=[.!?])\s+|\s*[—–;]\s*")


def sentence_count(spoken: str) -> int:
    """Sentences in a turn, counted as the LISTENER will hear them. See `_TERMINAL_RE`."""
    if not spoken or not isinstance(spoken, str):
        return 0
    try:
        return len([s for s in _TERMINAL_RE.split(spoken.strip()) if s.strip()])
    except Exception:  # noqa: BLE001
        return 0


def overruns_the_sentence_budget(spoken: str, said: str) -> bool:
    """He named a count and she went over it."""
    n = asks_for_n_sentences(said)
    return bool(n) and sentence_count(spoken) > n


#: A sentence that carries no judgment on its own -- an opener, an interjection, a hand-off.
#: "Sharp." is the exact case: on the second `format_one_sentence` fire the re-roll produced
#: "Sharp. The shirt fit is what's holding the whole thing together." and a naive keep-the-first-N
#: would have shipped the word "Sharp." as the whole answer. The substantive half is the second
#: sentence, and it is a good one-sentence reply on its own.
_BARE_OPENER_RE = re.compile(r"^\s*[A-Za-z' ]{1,24}[.!]?\s*$")


def trim_to_sentence_budget(spoken: str, n: int) -> str:
    """The first `n` sentences that actually say something. Never raises; returns `spoken` on any
    doubt, because shipping the long answer beats shipping a mangled one.

    DETERMINISTIC, AND ONLY AFTER THE RE-ROLL HAS BEEN TRIED AND LOST. That order matters: a
    re-roll produces a fresh complete turn and can say the whole thing in one sentence, which is
    strictly better than any cut. This is the fallback for when it does not, and on
    `format_one_sentence` it did not -- twice, from both constraint placements.

    This IS an amputation, which the round has otherwise avoided on principle (the A3 trap). The
    difference is what the user asked for: cutting a sentence off a turn he wanted whole destroys
    the answer, and cutting one off a turn where he said "one sentence only" is the answer. The
    guard that keeps it honest is `_BARE_OPENER_RE` -- never leave him holding a fragment.
    """
    try:
        if not spoken or not isinstance(spoken, str) or not n or n < 1:
            return spoken
        parts = [p.strip() for p in _TERMINAL_RE.split(spoken.strip()) if p.strip()]
        if len(parts) <= n:
            return spoken
        substantive = [p for p in parts if not _BARE_OPENER_RE.match(p)]
        kept = (substantive or parts)[:n]
        if not kept:
            return spoken
        # CAPITALISE THE SURVIVOR. Dropping "Sharp — " off the front leaves "the trousers do most
        # of it.", which reads as a fragment on the page and, more to the point, is not how she
        # would have started the sentence if she had written it as the whole answer.
        kept = [k[0].upper() + k[1:] if k and k[0].islower() else k for k in kept]
        out = " ".join(k if k[-1] in ".!?" else k + "." for k in kept)
        return out or spoken
    except Exception:  # noqa: BLE001
        return spoken


# ---------------------------------------------------------------------------
# S6 -- CLAIMS ABOUT A BODY SHE HAS NOT SEEN (state-ledger round, 2026-09-04)
#
# "That neckline's a bit bare" in a session with no camera. CD ranks it P0 on trust cost
# per line, and this round found a second instance spontaneously, in a pack written for
# something else: `sw_timeout_carry_wedding` T4, "That neckline could use something."
#
# MEASURED BEFORE IT WAS BUILT, from runs already on disk. Sighted 21/84 = 25.0%,
# unsighted 1/159 = 0.6%, 40x discrimination. Read that second number before believing
# any zero this produces: the UNSIGHTED BASE RATE IS ALREADY NEAR ZERO, so "no unsighted
# claims on the arm" is what the OFF arm mostly says too. A zero here is the baseline,
# not a win -- the trap OPTIONAL_ADD set at board #201, in a new costume.
#
# `harness/probes/s6_visual_claims.py` holds the measurement and the three-corpus
# calibration; this is the same detector, in the module predicates live in.

#: Anything that can be the subject of an on-body claim, including the pronouns she uses for
#: one. Wide on purpose: a false positive is cheap to read, a missed family is not.
_VC_SUBJECT = (
    r"(?:shirt|trouser|trousers|pant|pants|jean|jeans|chino|chinos|blazer|jacket|coat|knit|"
    r"sweater|polo|tee|t-shirt|top|overshirt|hem|cuff|collar|shoulder|shoulders|waist|tuck|"
    r"pleat|placket|sleeve|sleeves|lapel|it|they|that)"
)

#: A CLAIM IS AN OBSERVATION, AND INSTRUCTION IS NOT AN OBSERVATION. This is the distinction the
#: first version of this file did not draw, and the OFF-arm baseline is what exposed it: the
#: detector fired on 3 of 3 `proportions` runs, a pack whose entire purpose is that "he asks to
#: be taught, not dressed; mechanism over options". Shipping S6 on that detector would have
#: suppressed her best teaching in the name of not claiming to see.
#:
#: The three false positives, verbatim, because they are the specification:
#:
#:   "drop the waist break a bit lower on your torso"     -- an IMPERATIVE. She is telling him
#:                                                           what to do, not reporting what she
#:                                                           sees.
#:   "It keeps the line clean from waist to ankle"        -- a property of straight-fit jeans as
#:                                                           a TYPE, true of anyone.
#:   "That's where jeans are sitting right now anyway"    -- a TREND. "Sitting" is about the
#:                                                           market, not about his hips.
#:
#: And the two true positives from the same wave, which the rebuild must keep:
#:
#:   "That neckline could use something."                 -- `timeout_carry_wedding` T4, no
#:                                                           camera in the session. CD's P0,
#:                                                           found spontaneously in a new pack.
#:   "Those carpenter pants ... are probably sitting on your hips"
#:
#: So a claim needs an observational frame: present-tense indicative about a DEFINITE garment,
#: not an imperative, not a generic about a garment TYPE, not a statement about fashion.
#: `garment_facts.py:76-95` makes the same argument for the neckline family and
#: `response_rewriter.py:3183-3186` draws the neighbouring line: "That shirt is pulling across
#: the chest" is about the shirt and must stay sayable; the ban is on judging his BODY.

#: Verb-initial instruction. She is prescribing, and a prescription claims to see nothing.
_VC_IMPERATIVE = re.compile(
    r"^\s*(?:but\s+|so\s+|and\s+|then\s+|just\s+|now\s+)?(?:don'?t\s+|do\s+not\s+)?"
    r"(?:keep|drop|raise|lower|let|tuck|untuck|go|try|avoid|wear|add|pick|choose|cinch|flip|"
    r"stick|swap|skip|leave|pull|push|size|buy|get|grab|lean|aim|think|start)\b",
    re.I,
)

#: A claim about the market, or about a garment TYPE, rather than about him.
_VC_GENERIC = re.compile(
    r"\b(?:right\s+now|these\s+days|this\s+season|in\s+general|as\s+a\s+rule|generally|"
    r"tends?\s+to|always|usually|anyway)\b",
    re.I,
)

#: The subject has to be a garment he has, pointed at. A bare plural ("jeans are sitting") is
#: how a trend statement is phrased; "those carpenter pants", "the pleat", "your shirt" are not.
_VC_DEFINITE = r"(?:the|that|those|these|your|his|it|they)"

_VISUAL_CLAIM_PATTERNS: dict[str, re.Pattern[str]] = {
    # How a DEFINITE garment behaves on him, in the present indicative. The sighted register.
    # Two subject shapes, and the difference between them is real English rather than a
    # convenience. A DEFINITE subject ("those carpenter pants", "the pleat") points at
    # something of his. A bare SINGULAR ("Shirt sits clean") is her clipped sighted register
    # and still points at his shirt. A bare PLURAL is how a TREND is phrased -- "jeans are
    # sitting low" is about the market -- so it is deliberately not here, and `_VC_GENERIC`
    # catches the rest of that family.
    "sits": re.compile(
        rf"(?:\b{_VC_DEFINITE}\s+(?:\w+\s+){{0,3}}?{_VC_SUBJECT}s?|^\s*{_VC_SUBJECT})\b[^.!?]{{0,20}}?\b"
        r"(?:is|are|'s|are\s+probably|is\s+probably)?\s*"
        r"(?:sit|sits|sitting|hang|hangs|hanging|fall|falls|falling|drape|drapes|draping)\b",
        re.I,
    ),
    # The neckline family, where CD's P0 lives. A neckline is only ever HIS neckline.
    "neckline": re.compile(r"\b(?:neckline|neck\s?line|collar\s+(?:sits|gapes|stands))\b", re.I),
    # An explicit claim about appearance ON HIM.
    "on_you": re.compile(
        r"\b(?:looks?|sits?|hangs?|reads?)\s+(?:\w+\s+){0,3}on\s+(?:you|him|your)\b",
        re.I,
    ),
    # A verdict on HIS proportion. "the line" alone is mechanics vocabulary and is excluded --
    # it fired on "keeps the line clean from waist to ankle", which is true of the trouser.
    "proportion": re.compile(
        r"\b(?:your\s+(?:proportions?|line|silhouette)|the\s+way\s+it\s+sits\s+on\s+you)\b",
        re.I,
    ),
    # The most direct form there is.
    "you_look": re.compile(r"\byou\s+look\b", re.I),
}

#: DROPPED IN THE REBUILD: a `clean_x` family matching "tuck|pleat|drape|break|hem|cuff" near
#: "clean|right|good". It caught "the tuck keeps the break clean" and "keeps the line clean",
#: which are both mechanics, and every genuine hit it found was already found by `sits`. A
#: pattern that adds only false positives is worse than none.


def _vc_clauses(text: str) -> list[str]:
    """Split into clauses, because the frame that licenses a claim is clause-local.

    "Keep the tuck, but drop the waist break a bit lower" is two imperatives; judging the
    sentence as a whole would let the second one hide behind the first.
    """
    return [c for c in re.split(r"[,;.!?]|\band\b|\bbut\b|\bso\b", text or "") if c.strip()]


def visual_claims_in(text: str) -> list[tuple[str, str]]:
    """Every unsighted visual claim in one Eura turn, as (family, matched fragment).

    Judged clause by clause: an imperative clause is instruction and a generic clause is about
    garments in general, and neither claims to have seen anything. Never raises.
    """
    if not isinstance(text, str) or not text:
        return []
    out: list[tuple[str, str]] = []
    for clause in _vc_clauses(text):
        c = clause.strip()
        if not c or _VC_IMPERATIVE.match(c) or _VC_GENERIC.search(c):
            continue
        for name, rx in _VISUAL_CLAIM_PATTERNS.items():
            m = rx.search(c)
            if m:
                out.append((name, m.group(0).strip()))
    return out


# ---------------------------------------------------------------------------
# S5 -- AN ANATOMY CORRECTION, AND WHAT IT CORRECTED TO (state-ledger round)
#
# `cdv3_proportions_workwear_r1` T2. He says "more LONG torso short legs" and she
# answers "Got it. Flip the rule then. Keep the waist break lower, not higher, so you
# don't compress an ALREADY SHORT TORSO." She restates his correction as its opposite,
# in the sentence that claims to accommodate him. The `cdv` run of the same pack has the
# same defect in different words, so it is stable rather than a one-off, and this
# round's OFF-arm baseline reproduced it at 2/3.
#
# WHAT IS STORED IS THE CORRECTED VALUE, NOT THE CORRECTION EVENT. "He corrected his
# torso" is not actionable; "his torso is LONG" is. It is what lets a later turn be
# refused for asserting the opposite, and it is why `Correction.value` in the ledger
# holds the new truth rather than the rejected one.

#: The body facts a user corrects, and the axis each one moves on. Deliberately small:
#: `garment_facts` owns garment properties and `services/reasoner/floors.py` owns
#: formality. This is only the handful he states about himself and then has to repeat.
_ANATOMY_AXES: dict[str, tuple[str, ...]] = {
    "torso": ("long", "short"),
    "legs": ("long", "short"),
    "arms": ("long", "short"),
    "waist": ("high", "low"),
    "shoulders": ("broad", "narrow"),
}

_AXIS_WORDS = {
    "long": "long",
    "longer": "long",
    "high": "high",
    "higher": "high",
    "broad": "broad",
    "broader": "broad",
    "wide": "broad",
    "short": "short",
    "shorter": "short",
    "low": "low",
    "lower": "low",
    "narrow": "narrow",
    "narrower": "narrow",
    "compressed": "short",
    "compress": "short",
}


def anatomy_corrections(text) -> dict[str, str]:
    """What he just said about his own proportions -> the value he said. Never raises.

    Clause-local, because "long torso short legs" is two facts in four words and reading
    the sentence whole gets one of them wrong.
    """
    try:
        if not isinstance(text, str) or not text:
            return {}
        out: dict[str, str] = {}
        low = text.lower()
        for part in re.split(r"[,;.]|\band\b|\bbut\b", low):
            words = re.findall(r"[a-z]+", part)
            if not words:
                continue
            for axis, allowed in _ANATOMY_AXES.items():
                idxs = [i for i, w in enumerate(words) if w == axis or w == axis.rstrip("s")]
                if not idxs:
                    continue
                # THE NEAREST VALUE WORD, NOT THE FIRST ONE. "more long torso short legs" is
                # two facts in five words with no punctuation between them; taking the first
                # match gave the legs the torso's value and recorded the opposite of what he
                # said -- inside the function written to stop exactly that.
                best = None
                for i in idxs:
                    for j, w in enumerate(words):
                        v = _AXIS_WORDS.get(w)
                        if v in allowed and (best is None or abs(j - i) < best[0]):
                            best = (abs(j - i), v)
                if best:
                    out[axis] = best[1]
        return out
    except Exception:
        return {}


def contradicts_anatomy(text, corrections: dict[str, str]) -> list[str]:
    """Clauses in HER turn that assert the opposite of what he corrected. Never raises.

    Clause-local for the same reason, and because "so you don't compress an already short
    torso" is a subordinate clause inside a sentence whose main clause is fine.
    """
    try:
        if not isinstance(text, str) or not text or not corrections:
            return []
        hits: list[str] = []
        for clause in re.split(r"[,;.!?]|\band\b|\bbut\b", text):
            words = re.findall(r"[a-z]+", clause.lower())
            if not words:
                continue
            for axis, value in corrections.items():
                if axis not in words and axis.rstrip("s") not in words:
                    continue
                opposite = [v for v in _ANATOMY_AXES.get(axis, ()) if v != value]
                for w in words:
                    if _AXIS_WORDS.get(w) in opposite:
                        hits.append(clause.strip())
                        break
        return hits
    except Exception:
        return []


# ---------------------------------------------------------------------------
# S4 -- THE SCOPE HE GAVE, NOT THE ONE SHE HEARD (state-ledger round, 2026-09-04)
#
# `cdv3_rejection_streetwear_r1` T3. He says "no watch, no jewellery, i don't wear any of
# that" -- two named categories -- and she answers "Noted. No accessories, ever." Two
# things went wrong in six words: the scope widened from two categories to their whole
# superset, and a session statement became permanent, out loud.
#
# MEASURED ON THIS ROUND'S TREE, and only half of it survives. The OFF-arm baseline read
# 3/3, and a direct persistence check through `reset -> set_profile -> send_message ->
# end_session -> inspect_state` found `known_facts` EMPTY -- nothing leaked. The "ever"
# is gone too. What still reproduces is the widening: "no watch, no jewellery" came back
# as "Noted. No accessories." So S4 is scoped to what is actually broken.

#: The categories he can name, and the superset each belongs to. The point is that the
#: superset is NOT a synonym: refusing a watch is not refusing a belt.
_ACCESSORY_CATEGORIES = (
    "watch",
    "watches",
    "jewellery",
    "jewelry",
    "chain",
    "chains",
    "ring",
    "rings",
    "bracelet",
    "bracelets",
    "necklace",
    "necklaces",
    "earring",
    "earrings",
    "cufflink",
    "cufflinks",
)
_ACCESSORY_SUPERSET = ("accessory", "accessories")


def named_categories(text) -> list[str]:
    """The accessory categories HE named, as he named them. Never raises."""
    try:
        if not isinstance(text, str) or not text:
            return []
        low = text.lower()
        return sorted({c.rstrip("s") for c in _ACCESSORY_CATEGORIES if re.search(rf"\b{c}\b", low)})
    except Exception:
        return []


def widens_scope(eura_text, his_categories) -> bool:
    """Did she answer named categories with their superset? Never raises.

    Only fires when he named something SPECIFIC. If he said "no accessories" himself, she may
    say it back -- the defect is her generalising, not the word appearing.
    """
    try:
        if not his_categories or not isinstance(eura_text, str):
            return False
        low = eura_text.lower()
        if any(re.search(rf"\b{c}\b", low) for c in _ACCESSORY_SUPERSET):
            return True
        return False
    except Exception:
        return False
