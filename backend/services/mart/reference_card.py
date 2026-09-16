"""The visual reference card — what Eura MEANT, shown while she says it.

When she names a piece mid-coaching ("a camp collar shirt would work here", "swap the
sneakers for a loafer"), the phone shows one lightweight card: image + item name, no price,
no shop CTA. The job is COMPREHENSION, not commerce — a user who has never seen a camp collar
cannot act on the advice, and a card answers that in a way another sentence cannot.

This is NOT the shop card. `card_contract.SHOP_CARD_FIELDS` carries price, source and
source_type because a shop turn is a buying decision; a reference card carries none of them
on purpose. Two field sets, deliberately, so the lighter card cannot drift into a storefront
one field at a time.

WHY THE GATE IS BUILT ON NOVELTY RATHER THAN ON RECOMMENDATION VERBS
--------------------------------------------------------------------
The first design required a recommendation verb ("try", "swap", "go for", "would work", ...).
Measured against 288 real replies in planning/Pass7*_Transcripts.txt, that fires on 17% of the
garment-bearing turns — and, worse, the dominant miss is not phrasing variety. It is RECAP:

    "Perfect. That's your fit — graphic tee, wide cargos, chunky sneakers. You're set."

`_extract_offered_garment` happily returns 'tee' there. It is a list of what the user already
told her he owns, and no verb allowlist separates it from a recommendation, because the
difference is not in the verb. It is that a recap REPEATS THE USER'S OWN WORDS.

So novelty is the load-bearing test: card only a garment the user has not just said. That also
subsumes the back-reference case the verb design needed a separate rule for — "the blazer",
"that jacket" are back-references, so the noun is by construction already in the user's recent
turns and novelty rejects them without a demonstrative/article rule of its own (which would
have wrongly rejected "the right pair of boots", where the noun's neighbour is "of").

CALIBRATION, on 288 replies / 210 garment-bearing (planning/Pass7*_Transcripts.txt):

    verb allowlist (the design this replaced)          17% fire
    novelty alone                                      51%   <- questions + recaps leak
    novelty + not-recap + not-interrogative (SHIPPED)   37%   fire

    of the 210:  interrogative 29 (13%) | recap 27 (12%) | not_novel 76 (36%) | CARD 78 (37%)

Every rejection bucket was sampled by hand and every rejection is correct — interrogatives are
all her asking what he owns ("What shoes are you working with?"), recaps are all read-backs
("That's your fit — graphic tee, wide cargos, chunky sneakers"), and not_novel is all her
affirming pieces HE named ("Navy oxford and grey trousers is a solid foundation"). The fire set
contains no recap and no interrogative. So the ~64% that do not card are, to the sample, not
recommendations at all — the fire rate is not a recall ceiling.

Re-run the calibration if you touch a pattern here; the numbers are the reason to trust it.

COST, measured against the live 10,415-row index rather than estimated: the lookup is ONE indexed
round trip (a second only when the subtype pass finds nothing and it falls back to the family).
The query itself is ~11ms; the ~335ms seen from a dev laptop is entirely network RTT to the remote
Postgres — a bare `SELECT 1` on the same pool measures 324ms. In prod the backend sits beside the
database and the coaching turn already makes several reads on this same pool, so this is one more
of the same rather than a new class of cost. The `title ILIKE` filter measures free (marginally
faster than without, since it returns fewer rows).

EVERY PATH LOGS ITS OUTCOME. A gate that silently declines is indistinguishable from a feature
that is switched off, and sizing the v2 SerpAPI fallback needs the real hit rate rather than an
estimate. One line, `[REFCARD] outcome=...`, on every call including the ones that card nothing.
"""

from __future__ import annotations

import contextvars
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# Exactly the fields a reference card renders. Frontend mirror: `ReferenceCard` in
# frontend/src/services/api/types.ts — keep the two in step.
#
# NO price, NO source, NO source_type. See the module docstring: the omission is the contract.
#
# `product_url` AND `brand` LEFT ON 2026-08-26, and the module docstring's fear turned out to be
# right: the card drifted into a storefront one field at a time anyway, because the two it kept
# were the two that make a picture an OFFER. A 20-run batch found it selling users clothes they
# had just been told they already owned, a $1,500 boot to a user with $40, and a womenswear jean
# to a man. Under illustration-only none of those are defects of the picture — they are defects
# of the offer, and removing the offer dissolves them.
#
# The brand goes for a second reason (CD, board 13): a visible brand on every card reveals that
# the same twenty houses recur across every conversation, and it manufactures a contradiction
# out of nothing when she says "Uniqlo" over a picture sourced from Stan Ray. With no label
# there is nothing to mismatch.
REFERENCE_CARD_FIELDS: tuple[str, ...] = (
    "item_name",
    "image_url",
)

# How many of the user's own recent turns count as "just said" for the novelty test. Five is
# what SessionState.add_to_history keeps, so 3 is a real window rather than the whole session:
# a garment the user named six turns ago is fair to re-introduce as a recommendation.
NOVELTY_WINDOW_TURNS = 3

# How many prior CARDING turns' pictures suppress a repeat. Three, matching the novelty window
# above and for the same reason: a picture she showed six turns ago is fair to show again, and a
# session-long memory would empty a thin index on any conversation that circles back.
CARD_MEMORY_TURNS = 3

# Eura's replies come back with TYPOGRAPHIC apostrophes (U+2019), not ASCII ones — every
# pattern below that spans a contraction has to see both or it silently never fires. Found in
# calibration: `you're all set` matched nothing across the whole corpus because the corpus says
# U+2019 instead, so the recap gate was dead on exactly the turns it existed for.
_APOSTROPHES = str.maketrans({"\u2019": "'", "\u02bc": "'", "\u2018": "'"})


def _norm(text: str) -> str:
    """Fold typographic punctuation so the patterns below match real LLM output."""
    return (text or "").translate(_APOSTROPHES)


# A recap — Eura reading back the fit they just assembled together. Every one of these is
# followed by a list of the user's OWN pieces, so the garments in the sentence are his, not
# hers. Novelty catches most of these on its own; this catches the ones where he never said the
# word himself (she named it two turns ago and is now closing the loop).
_RECAP_RE = re.compile(
    r"\b(?:that'?s (?:your|the) (?:fit|base|look|core|combo)"
    r"|you'?re (?:all )?set"
    r"|locked in"
    r"|you'?re good to go"
    r"|that'?s the (?:base|combo|move)"
    # "You're good to go. The chore coat over the henley IS THE WHOLE LOOK." — the cue sat in the
    # PRECEDING sentence, and `_is_recap` is scoped to the sentence the noun is in on purpose (so a
    # recommendation that follows a question still cards). Caught by the read-back phrase in the
    # sentence itself rather than by widening the window, which would suppress "You're good to go.
    # Add a leather belt to finish it." — a real recommendation with the same lead-in.
    r"|is the whole (?:look|fit)"
    r"|is the look)\b",
    re.IGNORECASE,
)

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z\-']*")


# WHERE A GARMENT SITS ON THE BODY, used to order the strip head-to-toe.
#
# The names are the EXISTING `layer_position` vocabulary from services/clothing_taxonomy.py
# (under/base/mid/outer/bottom/full/feet/accent) rather than a second ordering scheme invented
# here — that module documents them innermost-to-outermost and the closet stores them per item.
# One addition: `head`, because taxonomy files caps and beanies under `accent` with belts, and a
# strip read top-to-bottom has to put a beanie first and a belt last.
#
# `derive_layer_position` is NOT reused: it maps the CLOSET taxonomy's (category, subcategory),
# and what arrives here is a `canonical_garment` key ("chino", "overshirt", "loafer"). Different
# vocabulary, same target names.
SLOT_ORDER: tuple[str, ...] = ("head", "outer", "mid", "base", "under", "full", "bottom", "feet", "accent")

_SLOT_OF: dict[str, str] = {
    # head
    "cap": "head",
    "hat": "head",
    "beanie": "head",
    # outer
    "jacket": "outer",
    "coat": "outer",
    "blazer": "outer",
    "bomber": "outer",
    "parka": "outer",
    "overshirt": "outer",
    "vest": "outer",
    "windbreaker": "outer",
    "anorak": "outer",
    "puffer": "outer",
    "trench": "outer",
    "raincoat": "outer",
    "peacoat": "outer",
    "overcoat": "outer",
    "gilet": "outer",
    # mid — layered over the base
    "sweater": "mid",
    # See the note in `garment_vocab`: the vocabulary had no British sweater word at all, which
    # is how a jumper named Watch carded for `watch`.
    "jumper": "mid",
    # Jewellery sits on `accent` with the watch and the belt. See the note in `garment_vocab`:
    # these were absent entirely, and they are what Marcus's labels actually ask for.
    "chain": "accent",
    "chains": "accent",
    "necklace": "accent",
    "necklaces": "accent",
    "bracelet": "accent",
    "bracelets": "accent",
    "ring": "accent",
    "rings": "accent",
    "sunglasses": "accent",
    "jumpers": "mid",
    "rollneck": "mid",
    "rollnecks": "mid",
    "roll-neck": "mid",
    "hoodie": "mid",
    "cardigan": "mid",
    "knit": "mid",
    "sweatshirt": "mid",
    "fleece": "mid",
    "flannel": "mid",
    # base — the primary visible top
    "tee": "base",
    "shirt": "base",
    "polo": "base",
    "henley": "base",
    "oxford": "base",
    "blouse": "base",
    "turtleneck": "base",
    # under
    "tank": "under",
    "undershirt": "under",
    # full
    "dress": "full",
    "jumpsuit": "full",
    "romper": "full",
    "suit": "full",
    # bottom
    "jeans": "bottom",
    "chino": "bottom",
    "trousers": "bottom",
    "pant": "bottom",
    "pants": "bottom",
    "shorts": "bottom",
    "skirt": "bottom",
    "sweatpant": "bottom",
    "cargo": "bottom",
    "joggers": "bottom",
    # feet
    "shoe": "feet",
    "sneaker": "feet",
    "boot": "feet",
    "loafer": "feet",
    "sandal": "feet",
    "derby": "feet",
    "oxfords": "feet",
    "chukka": "feet",
    # accent
    "belt": "accent",
    "watch": "accent",
    "scarf": "accent",
    "bag": "accent",
    "tie": "accent",
    "sunglasses": "accent",
    "glove": "accent",
    "sock": "accent",
    "jewelry": "accent",
}

# Unknown categories sort just before accessories: they are real garments we have no slot for,
# and burying them after belts would read as an afterthought.
_SLOT_FALLBACK = "full"

# Sentence split that KEEPS the terminator, so the interrogative test can read it. Em-dash is
# deliberately not a boundary — "One thing to finish it — you wearing a watch tonight?" is one
# question, and splitting on the dash would hand the test a terminator-less first half.
_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]?")


# Words that turn a garment noun into something that is not a garment. Measured in prod on a
# men's wedding thread: "do you know the dress code?" extracts `dress`, and twice it was only the
# interrogative gate that stopped a man being shown a dress. Phrase the same turn as a statement
# and nothing else catches it.
# In GARMENT_NOUNS, but never a specific piece. She says "and something on top" in almost every
# outfit reply, and "top"/"bottom" are positions there, not garments — carding one shows a random
# shirt for a word that named nothing. (Corpus check: `top` was already the worst-performing
# phrase of the fires.)
_TOO_GENERIC: frozenset[str] = frozenset({"top", "tops", "bottom", "bottoms", "piece", "pieces", "layer", "layers"})

_NOT_A_GARMENT_BEFORE: dict[str, frozenset[str]] = {
    "dress": frozenset({"code", "codes"}),
    # "black cap toe oxfords" is a SHOE. `cap` is a real garment noun (the hat family), so the
    # scan pulled `black cap` out as its own piece, slotted it `head`, and put a BLACK BASEBALL
    # CAP at the top of a wedding-suit strip — measured live, first card in the reply to
    # "charcoal wool suit, white spread collar shirt, and black cap toe oxfords".
    "cap": frozenset({"toe"}),
    "caps": frozenset({"toe"}),
}

# Shoe-construction words. A phrase carrying one of these names FOOTWEAR whatever its head noun
# resolves to: "cap toe oxfords" head-nouns to `oxford`, which the taxonomy reads as a SHIRT
# fabric, so the card was slotted `base` — a torso slot — and an oxford shoe would have been
# shown among the shirts. Kept as an explicit list rather than a heuristic, per this module's
# calibration discipline.
_SHOE_CONSTRUCTION: frozenset[str] = frozenset(
    {
        "wingtip",
        "brogue",
        "moc-toe",
        "captoe",
        "longwing",
        "monkstrap",
        "penny",
        "tassel",
    }
)


# A GARMENT NOUN THAT IS ALSO A COMMON VERB (2026-08-27, Codex review via CD).
#
# `rejects_taste` T2: "Personality suits you way better than minimal anyway." — `suits`
# reached the vocabulary through the plural rule (`suit` is a garment noun), the walk took
# "personality" as its modifier, and a literal SUIT was carded to a man who had just said he
# does not want to look like an accountant. The card argued the opposite of the sentence, on
# the pack whose whole subject is him rejecting a lane.
#
# THIS IS THE THIRD TIME THIS ROUND THE CLOSED-CLASS RULE HAS APPLIED, and it is why this is
# a set rather than one entry for `suit`. The words that are BOTH a garment and a verb are
# enumerable — there are about fifteen — where the modifiers around them are not.
_POLYSEMOUS_GARMENTS: frozenset[str] = frozenset(
    {
        "belt",
        "belts",
        "boot",
        "boots",
        "cap",
        "caps",
        "coat",
        "coats",
        "dress",
        "dresses",
        "pant",
        "pants",
        "short",
        "shorts",
        # `tie` IS A GARMENT AND A VERB IN THE SAME PACK: "a navy knit tie" and "a leather belt
        # ... to tie the loafers together". It joins the vocabulary and this set together, or the
        # card path sells a necktie out of a clause about a belt.
        "tie",
        "ties",
        "suit",
        "suits",
        "tank",
        "tanks",
        "tie",
        "ties",
        "top",
        "tops",
        "trainer",
        "trainers",
        "vest",
        "vests",
        "pump",
        "pumps",
        "sock",
        "socks",
        "jean",
        "jeans",
    }
)

# What follows a VERB and never follows a garment. An object pronoun or a particle: "suits
# YOU", "boot UP", "dress THE issue", "tie IT together", "top THE look off".
#
# Chosen over a part-of-speech tagger deliberately. A tagger is a dependency and a latency
# cost on the coaching path for a decision this local, and the frame is the whole signal —
# "a navy suit WORKS here" and "lace up boots AND a chore coat" both survive because `works`
# and `and` are not in this set.
#: What an infinitive's object starts with. Used only by the `to <polysemous>` test in
#: `_used_as_a_verb`, and deliberately determiners only: a bare noun after `to` ("switch to
#: boots") is a prepositional phrase and its head is a garment.
#: A wh-word standing in for the object of a finite verb: "suits WHAT you've got on". Separate
#: from the determiners because a wh-word is never an article and folding them into one set would
#: read as though it were.
_WH_OBJECTS: frozenset[str] = frozenset({"what", "whatever", "whichever", "who", "whom", "how"})

_OBJECT_DETERMINERS: frozenset[str] = frozenset(
    {"the", "it", "them", "this", "that", "these", "those", "your", "his", "her", "a", "an", "one"}
)

_VERB_OBJECT_MARKER: frozenset[str] = frozenset(
    {
        "you",
        "it",
        "them",
        "me",
        "us",
        "him",
        "her",
        "yourself",
        "itself",
        "up",
        "out",
        "off",
        "down",
        "together",
        "into",
        "onto",
        "over",
        "the",
        "a",
        "an",
        "this",
        "that",
        "these",
        "those",
    }
)


#: Pronouns that complete a subject noun phrase. "the weight of THEM suits ..." — the
#: pronoun ends the NP, so the next word is the verb. Object pronouns are here too because
#: an oblique NP ("of them", "for us") ends the same way.
#: DEMONSTRATIVES ARE DELIBERATELY ABSENT. "those", "these", "one" and "ones" can all be
#: DETERMINERS, so "I like those boots" would read as subject-plus-verb and lose a perfectly
#: good card — caught by the fixture, having been a regression I introduced rather than one
#: I found. Only pronouns that can NEVER precede a noun are here.
_SUBJECT_PRONOUNS = frozenset({"them", "they", "it", "us", "you", "he", "she", "we", "i", "him", "her"})


def _used_as_a_verb(toks: list[str], head: int, mods_start: int) -> bool:
    """Is the garment noun at `head` being used as a VERB in this clause?

    Two signals, and BOTH are required, because either alone is wrong:

      the word is followed by an object pronoun or a particle   ("suits you", "boot up")
      and it is NOT preceded by a determiner or possessive      (so "the boots up front" is
                                                                 still a boot)

    The second half is what keeps ordinary styling prose intact: a garment almost always
    arrives behind an article, a possessive or a colour, and a verb almost never does.
    """
    word = toks[head].lower()
    if word not in _POLYSEMOUS_GARMENTS:
        return False
    # A COMPLETE SUBJECT IN FRONT MAKES IT A FINITE VERB, whatever follows. Two live defects
    # were the same shape from opposite sides:
    #
    #   "[CARD] them suits"  from "The weight of them suits what you've got on."
    #   "[CARD] boots suit"  from "His boots suit the coat."
    #
    # The forward test below cannot see either, because what follows is "what" and "the" —
    # neither an object marker. What both have in common is BEHIND the word: a complete noun
    # phrase, so the polysemous word is occupying the verb slot.
    #
    # A GARMENT NOUN NEVER MODIFIES ANOTHER GARMENT NOUN ACROSS A FINITE-VERB SLOT, which is
    # why this is a rule and not a stopword. Material and colour modifiers are untouched —
    # "that wool suit" and "the navy top" still read as nouns, because `wool` and `navy` are
    # not garments. And no compound is broken: `_POLYSEMOUS_GARMENTS` carries none of the
    # words that head a real garment compound, so "shirt jacket" is not reachable from here.
    if head > 0:
        # Local import: `GARMENT_NOUNS` is imported at the FOOT of this module (it re-exports
        # for callers and tests), so a module-level reference here would run before the name
        # exists. `refine_phrase` imports it locally for the same reason.
        from services.mart.garment_vocab import GARMENT_NOUNS

        prev = toks[head - 1].lower()
        prev_singular = prev[:-1] if prev.endswith("s") and prev[:-1] in GARMENT_NOUNS else prev
        if prev in _SUBJECT_PRONOUNS or (
            (prev in GARMENT_NOUNS or prev_singular in GARMENT_NOUNS) and prev not in _MODIFIER_STOP
        ):
            # A FINITE VERB TAKES SOMETHING; A COMPOUND HEAD DOES NOT, and this is the half the
            # rule was missing. Its own comment claimed the invariant "`_POLYSEMOUS_GARMENTS`
            # carries none of the words that head a real garment compound" -- which held only
            # because `tie` was absent from the vocabulary, and `tie` being absent is what carded
            # a GREATS ROYALE KNIT SNEAKER for "a navy knit tie" (the report's runs 68 and 72).
            #
            # "his boots SUIT the coat" and "a navy knit TIE." are the same three tokens in the
            # same order -- determiner, garment noun, polysemous garment noun -- so nothing to the
            # LEFT can separate them. What separates them is to the right: a finite verb has an
            # object or a complement behind it, and a noun ending a phrase has nothing.
            #
            #   "The weight of them SUITS what you've got on."  -> `what`  -> verb
            #   "His boots SUIT the coat."                      -> `the`   -> verb
            #   "A navy knit TIE."                              -> end     -> noun
            nxt = toks[head + 1].lower() if head + 1 < len(toks) else ""
            return nxt in _VERB_OBJECT_MARKER or nxt in _OBJECT_DETERMINERS or nxt in _WH_OBJECTS
    # AN INFINITIVE WITH AN OBJECT BEHIND IT. "a leather belt in tan to TIE the loafers together"
    # is the sentence that made `tie` unsafe to add to the vocabulary at all, and it is the reason
    # `tie` was missing from it: without this the card path would have sold him a necktie out of a
    # clause about a belt.
    #
    # BOTH HALVES ARE REQUIRED, and the second is what keeps "switch TO BOOTS" a boot: `to` before
    # a polysemous word is an infinitive marker only when a noun phrase follows it. "to tie THE
    # loafers" takes an object; "to boots" does not.
    if head > 0 and toks[head - 1].lower() == "to":
        nxt = toks[head + 1].lower() if head + 1 < len(toks) else ""
        if nxt in _OBJECT_DETERMINERS:
            return True
    if head + 1 >= len(toks) or toks[head + 1].lower() not in _VERB_OBJECT_MARKER:
        return False
    # A determiner, possessive or any collected modifier in front means it is a noun.
    return head == mods_start


class Outcome:
    """Why this call did or did not produce a card. The values are log tokens — grep-stable,
    so the hit rate can be read off Railway without a parser."""

    FLAG_OFF = "flag_off"
    # THE THREE PRE-RESOLVER SUPPRESSIONS (2026-08-30). `_maybe_reference_cards` declines on
    # three conditions BEFORE `resolve_reference_cards` is called, so none of them recorded an
    # outcome and the strip came back empty with no reason attached -- which is the exact
    # "three indistinguishable silences" this module's docstring says it exists to prevent.
    # Found by CD asking which channel the wave-3 products came through, on a turn where the
    # answer was in the artifact and unreadable.
    SHOP_OWNS_SURFACE = "shop_owns_surface"
    LOOK_FORBIDS_CLAIMS = "look_forbids_claims"
    USER_PHOTO_PRIMARY = "user_photo_primary"
    #: B1 (Phase G, wave 1) -- THE SENTENCE SAID HE ALREADY OWNS ALL OF IT.
    #:
    #: Distinct from ALREADY_OWNED, which is PER GARMENT and resolved against his closet. This is
    #: a claim about the WHOLE outfit, made in the sentence itself, and it is the one the closet
    #: check cannot see: "nothing different from what you already wear" names no garment, so every
    #: per-garment check passes and three buy-links ship under a sentence saying he owns them.
    CLAIMED_ALL_OWNED = "claimed_all_owned"
    NO_GARMENT = "no_garment"
    INTERROGATIVE = "interrogative"
    RECAP = "recap"
    #: W6 — she was teaching a rule, not suggesting a piece. A card is an illustration of
    #: something she wants him to WEAR, and "a blazer should end at the knuckle" is neither.
    GENERIC_RULE = "generic_rule"
    NOT_NOVEL = "not_novel"
    # The three added on 2026-08-26. Every one of them is a card that would have illustrated the
    # OPPOSITE of the sentence beside it, which is the failure this whole round is about.
    NEGATED = "negated"
    ALREADY_OWNED = "already_owned"
    DESCRIBES_ANOTHER = "describes_another"
    REPEATED = "repeated"
    # 2026-08-27 — a garment noun used as a verb ("personality suits you").
    VERB_NOT_GARMENT = "verb_not_garment"
    #: The word names a LOOK, not a piece -- "That's very Oxford", "very letterman jacket" -- or
    #: carried a one-letter fragment as its modifier ("1950s Oxford dons" -> `s oxford`). Its own
    #: token rather than folding into VERB_NOT_GARMENT: both are a garment noun doing a non-garment
    #: job, but they are different jobs and the hit rates want reading apart.
    AESTHETIC_LABEL = "aesthetic_label"
    #: A8 (Phase F, W2.4) — the picture is of the wrong KIND of thing. The "white sneakers" card
    #: rendered a photo of white replacement laces: right words, right colour, not a shoe.
    WRONG_CATEGORY = "wrong_category"
    INDEX_MISS = "index_miss"
    NO_IMAGE = "no_image"
    CARDED = "carded"


def is_verified_owned(phrase: str, owned: Any = ()) -> bool:
    """Is this garment one he ACTUALLY HAS, per the internal closet?

    A4 (Phase F, W1.4). `exploration` T4:

        EURA  Try swapping the denim jacket for a chore coat. ... You already own everything
              else.
        [CARD-GATE] carded · denim jacket, chore coat  cards=2
        [STATE]  owns burgundy pants, black tee, white tee, white sneakers, grey hoodie,
                 DENIM JACKET

    A card is a buy-link. He already has the denim jacket. The chore coat beside it is a
    genuine proposal and must still card, which is why this is per-garment and not per-turn.

    KEYED ON CLOSET STATE, NOT ON WHAT SHE SAID, and that distinction is the whole design. The
    action plan words A4's card half as "no card on a garment ASSERTED as already-owned", and
    that keys on the bug: today her assertion is false, so it happens to catch this turn, but
    the moment the provenance fix lands the assertion becomes honest, the tee she proposes is
    correctly labelled a proposal, and carding it is the FEATURE WORKING. An assertion-keyed
    gate then misfires in both directions at once.

    Matched on the head noun plus a modifier, because a bare noun makes carpenter pants the
    same garment as burgundy pants -- the same trap `unowned_in_claim` fell into on the
    instrument side of this item.
    """
    target = (phrase or "").strip().lower()
    if not target:
        return False
    t_head = _head_noun(target)
    t_words = set(_WORD_RE.findall(target))
    for item in owned or ():
        owned_low = str(item or "").strip().lower()
        if not owned_low:
            continue
        if _head_noun(owned_low) != t_head:
            continue  # a different part of the wardrobe entirely
        o_words = set(_WORD_RE.findall(owned_low))
        # Head noun agrees. It is the SAME garment only if nothing distinguishes them --
        # "denim jacket" vs "denim jacket" yes, "carpenter pants" vs "burgundy pants" no.
        if not (t_words - o_words) or not (o_words - t_words):
            return True
    return False


def _names_a_real_garment(title: str) -> bool:
    """Does this product title name something that sits on a garment slot, anywhere in it?

    Token-wise rather than head-noun-wise, because the head noun is exactly what a model name
    hijacks: `WATCH_ROLLNECK_JUMPER_PALE_STONE` resolves to `watch` and the jumper is three
    words later. Never raises.
    """
    try:
        from services.mart.garment_vocab import canonical_garment

        for tok in re.findall(r"[a-z][a-z-]*", (title or "").lower()):
            if _SLOT_OF.get(canonical_garment(tok) or tok) in _CATEGORY_STRICT_SLOTS:
                return True
    except Exception:  # noqa: BLE001 -- a gate must never cost the card
        return False
    return False


def category_matches(phrase: str, product_title: str) -> bool:
    """Is the product the same KIND of thing she named?

    A8 and A7(ii) are one defect in two surfaces, so they get one predicate:

        "white sneakers"  ->  a photo of white replacement LACES        (a card)
        a hoodie query    ->  hiking shoes and slide sandals            (products)

    Both are right words, wrong object. `slot_of` already answers "where does this sit on the
    body" and it already fails safe on garments it does not recognise, so the comparison is
    between the slot she asked for and the slot the result actually occupies.

    FAILS OPEN, DELIBERATELY. An unrecognised title resolves to the same catch-all as an
    unrecognised phrase and the pair matches, so a product this module has no vocabulary for is
    shown rather than suppressed. Suppressing what we cannot classify would quietly shrink the
    catalogue to the words in `garment_vocab`, which is the failure the brand-noun gate already
    taught this codebase once.
    """
    # A PART IS NOT THE THING. Checked first, because laces and the sneaker they belong to sit
    # on the same slot and no slot comparison can separate them.
    if _NOT_A_GARMENT_RE.search(product_title or "") and not _NOT_A_GARMENT_RE.search(phrase or ""):
        return False
    want = slot_of(phrase or "")
    got = slot_of(product_title or "")
    # C4 — CHECKED BEFORE THE `want == got` SHORT-CIRCUIT, and that ordering is the fix.
    # `WATCH_ROLLNECK_JUMPER_PALE_STONE` carded for `watch` in three runs: it is a JUMPER whose
    # model name is Watch, `slot_of` resolves a title by its first recognised garment word, so
    # BOTH sides read `accent` and the pair matched on equality before any mismatch test ran.
    #
    # THE ASYMMETRY IS WHY `accent` CAN STAY OUT OF THE STRICT SET. The docstring's worry is
    # real in one direction only -- a belt reads as `waist`, so a belt against a trouser slot is
    # ambiguous and must fail open. It is not ambiguous the other way: a jumper is not a watch.
    # So when she asked for an accessory and the title names a strict-slot garment ANYWHERE,
    # that is a mismatch regardless of what the title's head noun resolved to.
    if want == "accent" and _names_a_real_garment(product_title):
        return False
    if not want or not got or want == got:
        return True
    # An accessory sitting on a garment's slot is the ambiguous case ("belt" reads as waist,
    # "watch" as wrist) and is not what this is for. Only a confident, different BODY REGION
    # counts as a mismatch.
    return want not in _CATEGORY_STRICT_SLOTS or got not in _CATEGORY_STRICT_SLOTS


#: The regions a mismatch between is unambiguous. A hoodie is not a sandal, and no amount of
#: vocabulary drift makes it one. `accent` is excluded because accessory nouns overlap garments'
#: -- a belt and a watch both read as ambiguous and neither is what this is for.
#:
#: THE NAMES ARE `SLOT_ORDER`'s, CHECKED AGAINST IT. My first version wrote "top", which is not
#: a slot this module uses (it is `mid`), so every top-vs-footwear mismatch failed open and the
#: gate did nothing on the exact case it was built for.
_CATEGORY_STRICT_SLOTS = frozenset({"mid", "bottom", "feet", "outer"})

#: NOT A GARMENT AT ALL -- a part, a consumable, or care equipment sold in the same aisle. The
#: "white sneakers" card rendered white replacement LACES: same slot, same colour, right words,
#: not a shoe. A slot comparison cannot see this because laces ARE footwear-adjacent, so it is
#: its own test. A closed class of non-garment product types, which is finite in a way that "all
#: the garments" is not.
_NOT_A_GARMENT_RE = re.compile(
    r"\b(?:lace|laces|shoelace|shoelaces|insole|insoles|inserts?|shoe\s+trees?|polish"
    r"|cleaner|cleaning\s+kit|care\s+kit|protector|spray|brush|deodoriser|deodorizer"
    r"|hanger|hangers|garment\s+bag|shoe\s+horn|replacement\s+\w+|refill|gift\s+card"
    # C3 — the stationery and homeware a lifestyle brand's catalogue carries beside its clothes.
    # `722d09b8` rendered a KATO PEN for `[CARD] jeans`. Phase E rendered laces for white
    # sneakers, and `ac352162` a shoe brush. All three came from one catalogue path, and the
    # answer is not a source blocklist -- it is that this filter has to know what it is looking at.
    r"|pen|pens|pencil|notebook|journal|candle|mug|tote\s+bag\s+print|poster|print"
    r"|sticker|stickers|patch|patches|keychain|lanyard)\b",
    re.I,
)


def product_is_not_a_garment(title: str) -> bool:
    """C3 — is this retrieved product a care item, an accessory or homeware rather than clothing?

    APPLIED TO THE PRODUCT'S OWN TITLE, which is the half that was missing. The class already
    existed and already listed `brush` and `polish`; it was only ever checked against the phrase
    SHE said, never against what the catalogue returned. So "brown shoes" retrieved a shoe brush
    and passed, because the phrase is a garment even when the product is not.

    NORMALISED FIRST, because product titles are not sentences. The real one that shipped is
    `1024x1024-PremiumBrush-Brown-1.jpg` -- hyphenated, camel-cased, no spaces -- and `\bbrush\b`
    does not match inside `PremiumBrush`. Splitting on case transitions and punctuation is what
    turns a filename into something a word-boundary pattern can read.
    """
    try:
        t = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(title or ""))
        t = re.sub(r"[^A-Za-z0-9]+", " ", t)
        return bool(_NOT_A_GARMENT_RE.search(t))
    except Exception:  # noqa: BLE001
        return False


def recent_user_text(user_input: str, conversation_history: list[dict] | None) -> str:
    """The user's own recent words, lowercased, for the novelty test.

    The CURRENT utterance is included and matters most — `SessionState.add_to_history` runs
    AFTER the handler, so at gate time this turn is not in history yet and reading history
    alone would treat "what do I wear with my chinos" as no mention of chinos at all.

    Only the `user` side is read. Eura's own prior turns are deliberately excluded: she may
    have recommended the piece last turn and be elaborating now, which is still a legitimate
    card, and folding her words in here would gate the feature on itself.
    """
    parts = [user_input or ""]
    for entry in (conversation_history or [])[-NOVELTY_WINDOW_TURNS:]:
        if isinstance(entry, dict):
            parts.append(str(entry.get("user") or ""))
    return " ".join(parts).lower()


def _head_noun(phrase: str) -> str:
    """The garment word in an extracted phrase — the last token, since `_extract_offered_garment`
    returns either a bare noun or `<color> <noun>`."""
    toks = _WORD_RE.findall(phrase or "")
    return toks[-1].lower() if toks else ""


def _is_novel(phrase: str, user_text: str) -> bool:
    """True when the user has not just said this garment himself.

    Matched on the HEAD NOUN with a word boundary, not on the whole phrase: she may answer
    "a navy polo" to his "what about a polo" and that is still his word, not a new suggestion.
    Singular/plural is folded, so his "chinos" blocks her "chino" and vice versa.
    """
    noun = _head_noun(phrase)
    if not noun:
        return False
    forms = {noun, noun.rstrip("s")} | {noun + "s"}
    return not any(re.search(rf"\b{re.escape(f)}\b", user_text) for f in forms if f)


def _sentence_with(response_text: str, phrase: str) -> str:
    """The sentence the garment is actually named in, or "".

    BOTH the recap and interrogative tests are scoped to it rather than to the whole reply.
    Scoping matters in both directions and calibration found a case each way:
    "That's the base. Add a simple leather belt to finish it off." is a RECOMMENDATION whose
    reply happens to open with a recap phrase, and "Add a leather belt. Want to show me?" is a
    recommendation whose reply happens to end in a question. Testing the whole reply blocks
    both; testing the noun's own sentence keeps both.
    """
    noun = _head_noun(phrase)
    if not noun:
        return ""
    for sentence in _SENTENCE_RE.findall(_norm(response_text)):
        if re.search(rf"\b{re.escape(noun)}s?\b", sentence, re.IGNORECASE):
            return sentence
    return ""


def _is_recap(response_text: str, phrase: str) -> bool:
    """True when the garment is named inside a read-back of the fit they already assembled."""
    return bool(_RECAP_RE.search(_sentence_with(response_text, phrase)))


#: A GENERAL STYLING RULE, not a recommendation about the outfit in play. The reported
#: defect: `jacket` and `shirt` carded on an abstract sleeve-length question with no garment
#: on the table at all. She was teaching, and a card is an illustration of something she is
#: suggesting he wear.
#:
#: THE FRAME IS INDEFINITE + NORMATIVE, and both halves are load-bearing. A rule generalises,
#: so it takes a bare or indefinite noun ("a blazer", "blazers") and a normative modal
#: ("should", "wants to", "needs to"). A recommendation is definite ("the blazer", "your
#: blazer", "that blazer") because it is about a specific piece — so nothing she suggests he
#: wear can match this, which is the conservative direction: a missed suppression is one
#: stray card, a false one silently drops an illustration she meant to show him.
_GENERIC_RULE_RE = re.compile(
    r"(?:^|[.!?:;,]|\b(?:and|but|so|because)\b)\s*"
    # UP TO A THREE-WORD SUBJECT, because a bare compound is the commonest rule subject
    # there is — "shirt cuffs want to sit at the wrist bone" has two words before the modal
    # and the one-word version missed it. The definite check below is what keeps the extra
    # width safe; it tests the determiner on the GARMENT rather than on the span.
    r"(?:a|an)?\s*(?:\b\w+\b\s+){0,2}\b\w+\b\s*"
    r"\b(?:should|shoud|ought\s+to|needs?\s+to|wants?\s+to|has\s+to|have\s+to|is\s+meant\s+to)\b",
    re.IGNORECASE,
)


#: A definite determiner ON THE GARMENT means she is talking about a piece in play.
#:
#: ON THE GARMENT, not anywhere in the sentence — the first version scanned the whole
#: sentence and "a blazer should end at THE KNUCKLE" matched on a body part, so every
#: positive case failed. The determiner that decides this is the one in front of the noun.
def _definite_before(sentence: str, noun: str) -> bool:
    return bool(
        re.search(
            rf"\b(?:the|your|his|her|their|this|that|these|those|my)\s+(?:\w+\s+){{0,2}}{re.escape(noun)}s?\b",
            sentence,
            re.IGNORECASE,
        )
    )


def _is_generic_rule(response_text: str, phrase: str) -> bool:
    """True when the garment is named inside a general rule rather than a suggestion.

    Scoped to the noun's OWN sentence, the same scoping `_is_recap` uses and for the same
    reason: a turn that teaches a rule and then recommends a piece must keep the piece.

    THE MODAL HAS TO BE ABOUT THIS GARMENT. Found on a real voice run (2026-09-02), on a turn
    that was pure recommendation:

        "The jersey's the statement, so everything else should stay quiet: dark joggers or
         cargos, clean white sneakers."

    All THREE garments were declined. The sentence does contain `<subject> should`, but the
    subject is "everything else" — the pieces after the colon are the recommendation the rule is
    introducing, which is the single most natural shape for this kind of advice. Checking only
    "is there a modal in this sentence" reads a rule-plus-recommendation as rule-only and drops
    every illustration on the turn, and this module says twice over that a false suppression is
    the expensive direction: a missed one is a stray card, a false one silently withholds a
    picture she meant to show him.

    So the noun must appear in the matched SUBJECT span. "Shirt cuffs want to sit at the wrist
    bone" still suppresses — "cuffs" is what the modal is about. "...everything else should stay
    quiet: dark joggers" no longer does.
    """
    sentence = _sentence_with(response_text, phrase)
    noun = _head_noun(phrase)
    if not sentence or not noun or _definite_before(sentence, noun):
        return False
    m = _GENERIC_RULE_RE.search(sentence)
    if not m:
        return False
    # `m.group(0)` is the subject-plus-modal span, which is exactly the scope this test wants —
    # the same discipline as `_definite_before` reading the determiner off the garment rather
    # than off the whole sentence, and it is the same class of bug that fixed.
    return bool(re.search(rf"\b{re.escape(noun)}s?\b", m.group(0), re.IGNORECASE))


def _is_the_photographed_garment(phrase: str, shown_in_photo: str | None) -> bool:
    """Is this the piece he is holding up, rather than something to pair with it?

    Head-noun identity, the same notion `card_identity` uses elsewhere: "blue football jersey" in
    the photo suppresses a card for "jersey" or "the football jersey", and leaves "dark jeans"
    alone. Deliberately NOT a substring test — "tee" is inside "steel-toe" and a looser match
    would silently reinstate the blackout it replaces.
    """
    if not shown_in_photo:
        return False
    subject_noun = _head_noun(shown_in_photo)
    noun = _head_noun(phrase)
    return bool(subject_noun) and bool(noun) and subject_noun.lower() == noun.lower()


def _is_interrogative(response_text: str, phrase: str) -> bool:
    """True when the garment is named inside a QUESTION rather than a recommendation.

    "What shoes are you thinking?" and "you wearing a watch tonight?" both survive the novelty
    test — she has not said those words before and neither has he — but she is ASKING about his
    wardrobe, not naming something for him to look at. Carding those is the most visible way
    this feature can be wrong, because the user is being asked a question and answered with a
    product.

    Scoped to the sentence the noun actually sits in, so a recommendation that happens to be
    followed by a question ("Add a leather belt to finish it. Want to show me?") still cards.
    """
    return _sentence_with(response_text, phrase).rstrip().endswith("?")


# "Swap the sneakers for a loafer", "trade the tee out for a knit". The garment she is
# RECOMMENDING is the one after the preposition; the one before it is what he is already wearing.
# `_extract_offered_garment` returns the FIRST un-owned noun, which on these replies is the wrong
# side of the swap — and no ownership cue marks it, because "the sneakers" is not possessive.
# Measured on the live index: "Swap the sneakers for a loafer" carded a pair of sneakers.
_SWAP_RE = re.compile(
    r"\b(?:swap|switch|trade|change|sub|substitute|replace)\b[^.!?]*?\b(?:for|to|with|out for)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# NEGATION AND ATTRIBUTED OWNERSHIP (2026-08-26). Both are the same defect in opposite
# directions: a garment she NAMED is not necessarily a garment she RECOMMENDED, and a card is
# only honest for the second kind.
#
# Measured against the live extractor before the fix:
#
#   "Lose the blazer. The shirt is doing the work."            -> ['blazer', 'shirt']
#   "Skip the watch."                                          -> ['watch']
#   "No blazer. A chore coat instead."                         -> ['no blazer', 'chore coat']
#   "You've got the white oxford, the navy polo, brown loafers."-> all three
#
# The last one is not hypothetical: it is turn 4 of the directness re-baseline run
# coach-directness-warm-e1608fe5, where she answered "do i need to buy anything" with
# "Nothing." and the strip showed three cards for pieces she had just said he already owns.
# Under illustration-only that stops being an upsell, but it is still the WRONG PICTURE — the
# card illustrates the opposite of the sentence. "Lose the blazer" over a photograph of a
# blazer is worse as an illustration than it ever was as an offer.
#
# `OWNERSHIP_CUES` already carried "got"/"have"/"own", and the possessive lookback in
# `extract_garments` still missed all of it: the walk skips COLOUR words only, so "the" in
# "you've got THE white oxford" ended it, and for the second and third items in a list the
# cue is not in lookback range at all. A per-token walk cannot see a scope; these are scopes.
#
# TWO BOUNDARY SETS, deliberately.
#
#   The VERB cues ("lose the", "skip the") are unambiguous, so their scope runs to the end of
#   the sentence or dash-clause and a COMMA DOES NOT END IT — "lose the blazer, the tie and the
#   pocket square" negates all three.
#
#   The ADVERBIAL cues ("no", "not", "never", "don't") are ambiguous — "No question, the navy
#   blazer works" is not a negated blazer — so their scope stops at the first comma too.
#
# Where the two disagree the failure is a MISSING card, which this module has said twice is the
# correct direction to fail in: a card that argues with the advice is worse than no card.
_CLAUSE_END = r"[^.!?:;\u2014\u2013]*"
_CLAUSE_END_TIGHT = r"[^.!?:;,\u2014\u2013]*"

#: C4 — CONTRASTIVE SUBSTITUTION, AND IT SCOPES BACKWARD.
#:
#: `722d09b8` T3 shipped `[CARD] jeans` under "just worn together INSTEAD OF DEFAULTING TO JEANS
#: every time" -- a card illustrating the exact thing she told him to stop doing. Three reasons the
#: existing classes missed it: `instead` is in no pattern (`_NEGATION_RE` is a closed verb list plus
#: a closed adverbial list); `_POSTPOSED_NEGATION_RE` is auxiliary-anchored and `instead of` is a
#: preposition; and both scope FORWARD from the negator while the garment sits after it here.
#:
#: So this is its own class rather than a word added to an existing one: a contrastive preposition
#: whose OBJECT is the rejected garment. The object follows the preposition, so the span runs
#: forward from `instead of` -- which is the opposite direction from `_NEGATION_RE` and the reason
#: bolting it on would not have worked.
_CONTRASTIVE_RE = re.compile(
    r"\b(?:instead\s+of|rather\s+than|in\s+place\s+of|as\s+opposed\s+to|not\s+just)\s+" + _CLAUSE_END_TIGHT,
    re.I,
)


_NEGATION_RE = re.compile(
    # verb + determiner. The determiner is required: without it "drop" matches inside
    # "drop-shoulder tee", which is a silhouette word and a real recommendation.
    r"\b(?:lose|skip|ditch|forget|avoid|drop)\s+(?:the|that|those|your|it|a|an)\b"
    + _CLAUSE_END
    # "leave" is DELIBERATELY ABSENT. "Leave the top button undone" and "leave the jacket open"
    # are instructions ABOUT a piece she is recommending, not instructions to omit it.
    + r"|\b(?:no|not|never|without|nothing|don'?t|do not|won'?t|wouldn'?t)\b"
    + _CLAUSE_END_TIGHT,
    re.IGNORECASE,
)

#: NEGATION THAT ARRIVES AFTER THE GARMENT. `_NEGATION_RE` above scopes FORWARD only — the
#: negator has to precede the piece — so "the white sneakers do not work here" carded the
#: sneakers while she was recommending against them. That is the negation defect the board
#: named, and it is a scope direction rather than a missing word.
#:
#: English puts the negator after the subject in the commonest frame there is: SUBJECT +
#: do/does/did not + VERB. So this matches from the START of the clause up to a post-posed
#: negator, and the whole span is suppressed.
#:
#: TIGHT CLAUSE END ON BOTH SIDES, so it cannot reach back across a comma into a clause that
#: was a genuine recommendation: "the boots ground it, the sneakers do not work" keeps the
#: boots. That is the failure mode a greedier version has, and it is the expensive one — a
#: recommendation silently dropped is invisible, where a stray card is merely wrong.
_POSTPOSED_NEGATION_RE = re.compile(
    r"(?:^|[.!?:;,\u2014\u2013])"
    + _CLAUSE_END_TIGHT
    + r"\b(?:do|does|did|would|will|is|are|was|were|ca|could|should)\s*n[o']t\b"
    r"|(?:^|[.!?:;,\u2014\u2013])" + _CLAUSE_END_TIGHT + r"\b(?:do|does|did|would|will|is|are|was|were)\s+not\b",
    re.IGNORECASE,
)

# Her saying HE owns it. Distinct from `OWNERSHIP_CUES`, which is a token test — this is the
# scope, so every item in a list is covered rather than only the one next to the cue.
_ATTRIBUTED_OWNERSHIP_RE = re.compile(
    r"\byou(?:'|\u2019)?(?:ve|re)?\s+(?:already\s+)?(?:got|own|owns|owned|have|had|wearing)\b"
    + _CLAUSE_END
    + r"|\byou\s+already\s+(?:own|have)\b"
    + _CLAUSE_END,
    re.IGNORECASE,
)

# The same claim as a POSTMODIFIER, which the forward scan above cannot see: "the chore coat in
# your closet works here" puts the cue AFTER the garment, so a span that runs rightwards from
# the cue covers nothing. This one runs leftwards from the cue to the start of its clause, and
# uses the TIGHT boundary so it cannot reach back over a comma into a different piece — "you
# need a jacket, and the chore coat in your closet works" must keep the jacket.
_OWNED_POSTMODIFIER_RE = re.compile(
    _CLAUSE_END_TIGHT
    + r"\b(?:in\s+your\s+(?:closet|wardrobe|rotation)"
    + r"|that\s+you\s+(?:already\s+)?(?:own|have))\b",
    re.IGNORECASE,
)

# The copula that turns a second garment into a DESCRIPTION of the first. "Boots are the natural
# shoe for all of it" names one piece, and the extractor lifted "shoe" as a second — which then
# matched a MULE, because `shoe` is the umbrella category the mule was filed under. The card
# illustrated a garment she was explicitly contrasting boots with.
#
# Scoped by SLOT rather than by position, which is what keeps it from eating real
# recommendations: a post-copula garment is dropped only when it sits on the SAME PART OF THE
# BODY as the pre-copula one, because that is what "is a description of the same piece" means.
# "A tee is fine under the jacket" keeps the jacket — different slot, different piece.
_COPULA_RE = re.compile(r"\b(?:is|are|was|were)\b|(?:\u2019|')(?:s|re)\b", re.IGNORECASE)

_OUTFIT_MONOCHROME_RE = re.compile(
    r"\b(?:monochrome|head[- ]to[- ]toe|all the way through|from top to bottom|all[- ](?:black|navy|charcoal|white))\b",
    re.IGNORECASE,
)
_NEGATED_MONOCHROME_RE = re.compile(r"\b(?:not|non[- ]?|less)\s*monochrome\b", re.IGNORECASE)


def _outfit_monochrome_requested(response_text: str, user_text: str) -> bool:
    """Carry an explicit tonal direction through model paraphrasing.

    The final response may say "charcoal from top to bottom" after the user said
    "monochrome". Reading both sides keeps the image resolver bound to that
    constraint instead of treating each uncoloured extracted phrase as open.
    """
    combined = f"{user_text or ''}\n{response_text or ''}"
    return not _NEGATED_MONOCHROME_RE.search(combined) and bool(_OUTFIT_MONOCHROME_RE.search(combined))


# Words that end a modifier run to the left of the head noun. Articles, prepositions,
# possessives and the verbs she recommends with — everything that is not part of the garment's
# name. Kept small on purpose: anything not here is treated as a modifier, which is the right
# default ("camp", "collar", "heavyweight", "cropped" will never all be enumerable).
# Punctuation that ends a modifier run. Sentence terminators are not enough: measured in prod,
# "Casual works — dark jeans" produced `works dark jeans` and "here's a direction: dark trousers"
# produced `direction dark trousers`, because an em-dash and a colon are not `.!?` and the words
# before them are not stop-words. Both polluted the title match with a word she never used as a
# modifier. Commas and semicolons are here for the same reason.
_MODIFIER_BOUNDARY = ".!?:;," + "\u2014\u2013"  # + em dash, en dash

# "Women's" contains "men's", so the women pattern must be tested first wherever both are used.
# Mirrors services/shopify/normalize._TITLE_GENDER — same job at the other end of the pipe.
_TITLE_WOMENS = re.compile(r"\b(?:wo?m[ae]n(?:'|\u2019)?s|womens|ladies)\b", re.IGNORECASE)
_TITLE_MENS = re.compile(r"\bm[ae]n(?:'|\u2019)?s\b", re.IGNORECASE)

_MODIFIER_STOP = frozenset(
    {
        # C3 — RELATIVE AND WH-WORDS STOP THE MODIFIER WALK.
        #
        # `ac352162` shipped a card titled "occasion where brown shoes" -- a fragment of her own
        # sentence, "the one OCCASION WHERE BROWN SHOES actually beat black". The walk takes up to
        # three tokens leftward from the head noun and stops only on punctuation and this set, and
        # `where` was in neither, so it crossed a RELATIVE-CLAUSE BOUNDARY and swallowed the clause.
        # A relative pronoun is a syntactic wall: nothing left of it modifies the noun right of it.
        "where",
        "when",
        "which",
        "who",
        "whose",
        "that",
        "why",
        "how",
        "a",
        "an",
        "the",
        "and",
        "or",
        "with",
        "for",
        "to",
        "of",
        "in",
        "on",
        "at",
        "but",
        "your",
        "my",
        "his",
        "her",
        "their",
        "some",
        "any",
        "that",
        "this",
        "those",
        "these",
        # CONTRACTIONS AND COMPARATIVES (2026-08-26). `celebrity_decode` f75e9257 lifted
        # "that's black cargos" and "than the cargos" into garment phrases — "that" and "the"
        # were already here and "that's" and "than" are separate tokens to `_WORD_RE`, which
        # treats an apostrophe as part of a word. Every one of those three was suppressed
        # downstream so nothing shipped, and that is the problem: the suppressions were
        # covering for the extraction rather than the extraction being right, and a phrase
        # this noisy reaches the index as a query nobody can debug.
        "that's",
        "thats",
        "it's",
        "its",
        "what's",
        "whats",
        "here's",
        "there's",
        "than",
        "then",
        "so",
        "is",
        "are",
        "was",
        "were",
        "be",
        "as",
        "like",
        # CLOSED-CLASS FUNCTION WORDS, COMPLETED (2026-08-26). The module's calibration note
        # is right that garment MODIFIERS cannot be enumerated — "camp", "collar",
        # "heavyweight", "cropped" have no end — so the default of treating an unknown word as
        # a modifier stays. But the words that must STOP the walk are prepositions,
        # auxiliaries and participles, and those ARE a closed class. Listing them piecemeal is
        # the same trap as enumerating durability phrasings: I added "that's" and "than" from
        # one run and the next run produced "built around oversized blazers", which carded.
        #
        # So the list is completed over function words rather than extended by one more
        # observation. An open class is defaulted; a closed one is finished.
        "up",
        "down",
        "over",
        "under",
        "into",
        "onto",
        "from",
        "about",
        "around",
        "through",
        "across",
        "against",
        "between",
        "before",
        "after",
        "during",
        "without",
        "within",
        "toward",
        "towards",
        "off",
        "out",
        "near",
        "per",
        "via",
        "built",
        "based",
        "centred",
        "centered",
        "anchored",
        "paired",
        "worn",
        "made",
        "done",
        "got",
        "get",
        "gets",
        "go",
        "goes",
        "want",
        "wants",
        "need",
        "needs",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "can",
        "could",
        "would",
        "should",
        "will",
        "if",
        "when",
        "while",
        "because",
        "though",
        "although",
        "not",
        "no",
        "try",
        "wear",
        "add",
        "grab",
        "throw",
        "pair",
        "swap",
        "go",
        "get",
        "pick",
        "reach",
        "is",
        "are",
        "was",
        "were",
        "it",
        "up",
        "if",
        "you",
        "i",
        "think",
        "lean",
        "into",
        "something",
        "anything",
        "one",
        "would",
        "could",
        "want",
        "like",
        "keep",
        "run",
        # Connectives and sentence furniture. Added with the two-to-three modifier widening: at
        # two the walk could not reach them, and at three "plus suede chukka boots" arrived at the
        # index with `plus` as a search token. Every one of these is a word she uses to JOIN
        # pieces, never to describe one.
        "plus",
        "then",
        "also",
        "over",
        "under",
        "too",
        "finish",
        "start",
        "whole",
        "thing",
        "work",
        "works",
        "maybe",
        "just",
        "really",
        "even",
        "still",
        "about",
        # DEGREE ADVERBS, COMPLETED (2026-09-03). `really`, `just`, `so`, `even` and `still` were
        # already here and `very` simply was not, which is how prod carded a WHITE OXFORD SHIRT
        # for "very oxford" -- lifted out of "Very Oxford common room" in a reply about dark
        # academia. It also displaced two real cards: the strip caps by WHOLE SLOT, so the bogus
        # `mid` entry pushed `loafers` and `boots` off the end of a four-card strip.
        #
        # Same argument the closed-class comment above makes: a degree adverb never describes a
        # garment, it grades whatever follows. `pretty` is here too but is deliberately ABSENT
        # from `_DEGREE_ADVERBS` below -- the two sets do different jobs. See there.
        "very",
        "super",
        "extremely",
        "quite",
        "totally",
        "fully",
        "highly",
        "slightly",
        "somewhat",
        "rather",
        "kinda",
        "sorta",
        "mad",
        "well",
        "pretty",
    }
)

#: Words that make the noun after them a DESCRIPTION rather than a piece -- read by
#: `_used_as_an_aesthetic_label`. Deliberately NOT the same set as `_MODIFIER_STOP` above.
#:
#: `pretty` is stopped as a modifier (it must never reach the index as a search token) and is
#: absent here, because unlike the rest it is also an ordinary garment adjective: "a pretty
#: blouse" names a real piece and has to keep carding. The others cannot do that job -- there is
#: no such garment as a "very blouse", so treating the noun after them as a label is always safe.
_DEGREE_ADVERBS = frozenset(
    {
        "very",
        "super",
        "extremely",
        "quite",
        "totally",
        "fully",
        "highly",
        "somewhat",
        "rather",
        "kinda",
        "sorta",
        "mad",
        "well",
        "so",
        "really",
    }
)

#: A determiner, possessive or colour in front means a real piece is being named. Mirrors the
#: second half of `_used_as_a_verb`'s test and exists for the same reason: a garment almost
#: always arrives behind one of these, and a label almost never does.
_LABEL_BLOCKERS = frozenset(
    {
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "your",
        "my",
        "his",
        "her",
        "their",
        "some",
        "any",
        "one",
        "another",
    }
)


def _used_as_an_aesthetic_label(toks: list[str], head: int) -> bool:
    """Is the garment noun at `head` naming a LOOK rather than a piece?

    "That's very Oxford." and "The vibe is very varsity, very letterman jacket." are not
    recommendations of an oxford shirt or a letterman jacket. They use the noun the way English
    uses any proper noun or subculture word -- as a description of a register -- and a card under
    one of them sells the user a shirt she never suggested. Prod did exactly that: `very oxford`
    carded a white Taylor Stitch oxford in a reply about dark academia.

    STOPWORDS ALONE CANNOT FIX THIS, which is why the rule exists on top of them. With `very` in
    `_MODIFIER_STOP` the modifier walk stops early and the phrase becomes a bare `oxford` -- still
    a garment, still novel, still carded. The adverb has to be read as evidence ABOUT the noun
    rather than merely skipped as a word.

    Two signals, and BOTH are required, in the shape `_used_as_a_verb` already established here:

      the token before the noun is a degree adverb          ("very Oxford", "so preppy")
      and nothing before THAT makes it a real noun phrase   (so "a very pretty blouse" and
                                                             "that very oxford shirt" survive)

    The second half is what keeps ordinary styling prose intact. A garment arrives behind an
    article, a possessive or a colour; a label arrives bare. `1950s Oxford dons` is caught by the
    same test from the other side -- `_WORD_RE` yields `s` as the preceding token, which is
    neither a blocker nor a colour, and a bare digit-fragment is handled by the caller.
    """
    if head <= 0:
        return False
    # WALK THE MODIFIER RUN FIRST, because the adverb is not always adjacent to the noun. The
    # first version tested only `toks[head - 1]` and so missed "very letterman jacket" -- one
    # modifier sits between the adverb and the head, and that is the commoner shape of the
    # defect, not the rarer one. Same bound as the real walk in `extract_garments` (3), and the
    # same stop set, so this sees exactly the tokens the phrase would have been built from.
    k = head - 1
    while k >= 0 and (head - 1 - k) < 3 and toks[k].lower() not in _MODIFIER_STOP:
        k -= 1
    if k < 0 or toks[k].lower() not in _DEGREE_ADVERBS:
        return False
    # What sits in front of the adverb decides it. A determiner/possessive/colour there means she
    # is naming a piece and merely grading an adjective of it ("that very oxford shirt"); nothing,
    # or a copula, means the noun IS the description.
    if k - 1 >= 0:
        from services.mart.garment_vocab import COLOR_WORDS

        before = toks[k - 1].lower()
        if before in _LABEL_BLOCKERS or before in COLOR_WORDS:
            return False
    return True


def refine_phrase(phrase: str, response_text: str) -> str:
    """Sharpen the extracted phrase into what she actually RECOMMENDED.

    Three corrections, every one of them found by running the gate against the live 10k-row index
    rather than reasoned about. `_extract_offered_garment` is shared with the shop-offer path and
    is deliberately NOT changed to fix these — the corrections live here, on the card path only.

      SWAP DIRECTION  "Swap the sneakers for a loafer" carded SNEAKERS. The extractor returns the
                      first un-owned noun and no ownership cue marks "the sneakers", so the piece
                      being replaced won over the piece being recommended. Re-pick after the
                      preposition. (See `_SWAP_RE`.)

      COMPOUND HEAD   "Try a dark knit polo" carded a KNIT. `knit` is itself in GARMENT_NOUNS and
                      comes first, so it shadowed the real head noun. English compound nouns head
                      RIGHTMOST, so walk right through adjacent garment nouns: knit polo -> polo.

      MODIFIERS       "A camp collar shirt" carded a work shirt. The extractor keeps only an
                      adjacent COLOUR, so every other distinguishing word was dropped before the
                      lookup ever saw it — and for a comprehension aid, showing the wrong subtype
                      is worse than showing nothing. Walk left over adjacent non-stopwords.
                      Adjacency matters and is why `reinject_modifiers` (the shop path's answer to
                      the same problem) is NOT reused: it is bag-of-words, so "chinos or trousers
                      with a knit" came back as "knit chinos" — a garment she never named.

    Returns `phrase` unchanged when none applies.
    """
    from services.mart.garment_vocab import GARMENT_NOUNS

    def _is_garment(tok: str) -> bool:
        low = tok.lower()
        return low in GARMENT_NOUNS or (low.endswith("s") and low[:-1] in GARMENT_NOUNS)

    text = _norm(response_text or "")
    spans = list(_WORD_RE.finditer(text))
    toks = [m.group() for m in spans]
    if not toks:
        return phrase

    head = _head_noun(phrase)
    search_from = 0
    m = _SWAP_RE.search(text)
    if m:
        # Count the tokens before the preposition so the scan starts on the recommended side.
        search_from = len(_WORD_RE.findall(text[: m.end()]))

    idx = next(
        (i for i in range(search_from, len(toks)) if (_is_garment(toks[i]) if m else toks[i].lower() == head)),
        None,
    )
    if idx is None:
        return phrase

    # Compound head: rightmost adjacent garment noun wins.
    #
    # BOUNDED BY PUNCTUATION, for the same reason the modifier walk below is. `toks` is flat across
    # the whole reply, so "Try a heavyweight knit. Chinos work too." walked `knit` -> `chinos`
    # straight through the full stop: the knit card became a CHINOS card, and since the reply also
    # names chinos on its own the strip rendered the same garment twice and dropped the knit
    # entirely. Adjacency in a token list is not adjacency in a sentence.
    while (
        idx + 1 < len(toks)
        and _is_garment(toks[idx + 1])
        and not any(ch in _MODIFIER_BOUNDARY for ch in text[spans[idx].end() : spans[idx + 1].start()])
    ):
        idx += 1

    # Modifiers: up to two adjacent words to the left that are not sentence furniture.
    #
    # THE WALK STOPS AT A SENTENCE BOUNDARY. `toks` is flat across the whole reply, so without
    # this the left-walk reads back through a full stop and builds a garment she never named:
    # "Try a heavyweight knit. Chinos work too." came out as "heavyweight knit chinos". Same
    # class of error as the preposition case below — adjacency in a token list is not adjacency
    # in a sentence.
    # THREE, matching `extract_garments`. This walk RE-BUILDS the phrase and `_lookup` runs it
    # before anything else, so its cap is the one that actually decides what reaches the index —
    # a narrower cap here silently undoes a wider one there. At two, "a white spread collar shirt"
    # rebuilt as "spread collar shirt" and carded a SKY BLUE one, and "black cap toe oxfords" lost
    # its colour the same way. Both dropped words are COLOURS, which `constraint_modifiers` treats
    # as contradictable — so losing them did not merely under-specify the card, it let a
    # contradicting one through.
    mods: list[str] = []
    j = idx - 1
    while j >= 0 and len(mods) < 3 and toks[j].lower() not in _MODIFIER_STOP:
        if any(ch in _MODIFIER_BOUNDARY for ch in text[spans[j].end() : spans[j + 1].start()]):
            break
        mods.insert(0, toks[j].lower())
        j -= 1

    return " ".join([*mods, toks[idx].lower()])


def _drop_unsuitable(rows: list[dict], gender: str) -> list[dict]:
    """Rows that are for a different PERSON than the one being coached — wrong gender, or a child.

    Both are title-level facts the index gets wrong at ingestion, and both produce the most
    obviously broken card this feature can show. A men's profile was served a "Women's Wool
    Cruiser Coat"; a streetwear ask was served a "Kith BABY Sunset Palm Graphic Tee".

    `is_age_class` is the shop path's existing predicate, reused rather than re-expressed. Its
    wrapper `drop_age_items` is NOT used: that has a never-empty floor which is correct when the
    result feeds narration and wrong here, where showing nothing beats showing a baby tee.
    """
    from services.mart.audience import is_age_class

    rows = [r for r in rows if not is_age_class(str(r.get("title") or ""))]
    return _drop_wrong_gender(rows, gender)


def _drop_wrong_gender(rows: list[dict], gender: str) -> list[dict]:
    """Rows whose TITLE names the other gender, dropped.

    Belt for the sync's braces. `normalize._extract_gender` now reads the title, so new rows are
    tagged correctly — but the index is rebuilt daily, and until it is, 546 of the 9,903 men/unisex
    rows are titled "Women's" (stores that tag nothing inherit `brand.default_gender` for their
    whole catalogue). Showing a man a "Women's Wool Cruiser Coat" is the most obviously wrong card
    this feature can produce, so it is worth checking here as well rather than only at ingestion.

    Deliberately NOT pushed into `query_local_products`: that is shared with the feed and the looks
    path, both of which have frozen fixtures, and this is a stopgap with a known expiry.
    """
    if gender not in ("men", "women"):
        return rows
    other = _TITLE_WOMENS if gender == "men" else _TITLE_MENS
    kept = [r for r in rows if not other.search(str(r.get("title") or ""))]
    if len(kept) != len(rows):
        logger.info("[REFCARD] dropped %d mis-gendered row(s) for gender=%s", len(rows) - len(kept), gender)
    return kept


# `_TONE_MODIFIERS`, `_FUNCTIONAL_MODIFIERS` and `constraint_modifiers` MOVED to
# services/mart/garment_vocab.py so the conversational shop path can enforce the same
# contradicts-vs-under-specifies rule this module invented. Re-imported here under their original
# names so every call site and test in this file is unchanged.
from services.mart.garment_vocab import (  # noqa: E402,F401 — re-exported for callers/tests
    _FUNCTIONAL_MODIFIERS,
    _TONE_MODIFIERS,
    constraint_modifiers,
)


def _matches_palette(row: dict, palette: tuple[str, ...]) -> bool:
    """Does this row wear any colour the reply named?

    Reads `extensions` FIRST, because that is where the colour actually lives: `row_to_feed_dict`
    puts the indexed `colors` array there title-cased, precisely so a colour-less title can still
    be scored. Falls back to the title for rows from sources that carry no colour array.
    """
    ext = " ".join(str(x) for x in (row.get("extensions") or [])).lower()
    hay = f"{ext} {str(row.get('title') or '').lower()}"
    return any(re.search(rf"\b{re.escape(c)}\b", hay) for c in palette)


def _best_row(rows: list[dict], phrase: str, ctx: Any = None, palette: tuple[str, ...] = ()) -> dict | None:
    """The row that best MATCHES what she named, preferring one whose title carries her modifiers.

    `query_local_products` filters on `canonical_category` — the coarse family — so "camp collar
    shirt" and "shirt" select the same pool, and taking rows[0] cards whichever shirt sorts first.
    For a comprehension aid that is the whole ballgame: a user asking what a camp collar shirt
    looks like, shown a work shirt, has been actively misinformed, which is worse than being shown
    nothing. So score on title overlap with the phrase's DISTINGUISHING tokens (everything except
    the head noun) and prefer the best; ties and total misses fall back to the first usable row,
    which is still the right family.
    """
    from services.mart.style_context import brand_taste_tags

    usable = [r for r in rows if isinstance(r, dict) and (r.get("image_url") or "").strip()]
    # C3 — DROP CARE PRODUCTS, STATIONERY AND HOMEWARE BEFORE SCORING, not after.
    #
    # `query_local_products` filters on `canonical_category`, so a query for "brown shoes" returns
    # everything a footwear brand's catalogue files under footwear -- INCLUDING ITS SHOE BRUSH.
    # `ac352162` carded that brush, `722d09b8` carded a KATO PEN for `jeans`, and Phase E carded
    # laces for white sneakers. Three instances, one shape.
    #
    # THE FIX IS NOT A SOURCE BLOCKLIST, and that is worth stating because the source was the
    # obvious suspect: all three came from one catalogue path. But a lifestyle brand selling both a
    # jacket and a candle is not a bad source -- the filter simply has to know what it is looking
    # at. `_NOT_A_GARMENT_RE` already knew; it was only ever asked about HER phrase, never about
    # what the catalogue returned.
    #
    # Filtered rather than rejected outright: dropping these leaves the real garments in the pool,
    # where rejecting the whole lookup would card nothing at all.
    _clothing = [r for r in usable if not product_is_not_a_garment(str(r.get("title") or ""))]
    if _clothing:
        usable = _clothing
    if not usable:
        return None
    tokens = [t.lower() for t in _WORD_RE.findall(phrase)][:-1]  # drop the head noun
    want = getattr(ctx, "taste_tags", frozenset()) or frozenset()

    def _score(r: dict) -> tuple[int, int, int]:
        # LANE FIRST, then wording, then the reply's palette. A streetwear ask answered with a
        # Belstaff moto tee was right on the word ("graphic" is in the title) and wrong on the
        # shelf, and the shelf is the thing the user actually noticed. Ties fall through to
        # `max`'s first-wins, which keeps the query's own ordering.
        lane = 1 if want and (brand_taste_tags(r.get("brand") or "") & want) else 0
        words = sum(1 for t in tokens if t in (r.get("title") or "").lower())
        # PALETTE RANKS LAST, BELOW THE PHRASE'S OWN WORDS, and that ordering is deliberate. A
        # colour SHE ATTACHED TO THIS GARMENT ("olive trousers") is already a hard SQL predicate
        # via `_spec_for`, and any other modifier she wrote about this piece is stronger evidence
        # than a colour she used about the outfit generally. So the palette only decides between
        # rows the phrase itself cannot separate -- which is exactly the defect case, where the
        # phrase carries no colour at all.
        pal = 1 if palette and _matches_palette(r, palette) else 0
        return (lane, words, pal)

    if not tokens and not want and not palette:
        return usable[0]
    return max(usable, key=_score)


def extract_garments(response_text: str) -> list[str]:
    """EVERY piece she named, in the order she named them, each with its own modifiers.

    `_extract_offered_garment` returns ONE noun by design — it exists to arm a single shop
    search. That is the wrong shape here and prod showed why: she answers an outfit ask with
    three or four pieces ("grey or black fitted tee, dark jeans or chinos, and a light jacket")
    and a single card for a four-piece outfit reads as broken rather than minimal. So this is a
    full scan rather than a call into that function.

    Shares the rules that were already right: rightmost head of a compound-noun run
    ("dark knit polo" -> polo), adjacent modifiers bounded by punctuation and stop-words, skip
    anything possessive-cued (`OWNERSHIP_CUES` — "your navy knit" is his), and skip a garment
    noun that is not one in context (`_NOT_A_GARMENT_BEFORE` — "dress code").

    Deduped by HEAD NOUN, keeping the first mention: "a tee, and the tee tucked in" is one piece.
    Alternatives are NOT deduped — "jeans or chinos" is two, deliberately (they are two options
    for one slot, and the caller groups them).
    """
    from services.mart.garment_vocab import COLOR_WORDS, GARMENT_NOUNS, OWNERSHIP_CUES

    text = _norm(response_text or "")
    spans = list(_WORD_RE.finditer(text))
    toks = [m.group() for m in spans]

    def _is_garment(i: int) -> bool:
        w = toks[i].lower()
        return w in GARMENT_NOUNS or (w.endswith("s") and w[:-1] in GARMENT_NOUNS)

    def _crossed(a: int, b: int) -> bool:
        """True when punctuation separates two adjacent tokens."""
        return any(ch in _MODIFIER_BOUNDARY for ch in text[spans[a].end() : spans[b].start()])

    # SWAP DIRECTION, per garment. "Swap the sneakers for a loafer" names two pieces and only one
    # is a recommendation — the other is what he is already wearing, and no possessive marks it.
    # Collect the token spans between each swap verb and its preposition; a garment whose head
    # falls inside one is the piece being replaced, and is dropped rather than carded back at him.
    def _token_span(m: re.Match) -> range:
        """The token indices a regex match covers. Word-count arithmetic, not offsets, because
        `toks` is the index space every rule below works in."""
        lo = len(_WORD_RE.findall(text[: m.start()]))
        hi = len(_WORD_RE.findall(text[: m.end()]))
        return range(lo, hi)

    replaced: set[int] = set()
    for m in _SWAP_RE.finditer(text):
        replaced.update(_token_span(m))

    # NOT A RECOMMENDATION: she told him to omit it, or she said he already owns it. Both are
    # scopes rather than adjacency tests — see the pattern definitions for why a per-token
    # lookback cannot see either one.
    suppressed: dict[int, str] = {}
    for m in _NEGATION_RE.finditer(text):
        for t in _token_span(m):
            suppressed.setdefault(t, "negated")
    for m in _POSTPOSED_NEGATION_RE.finditer(text):
        for t in _token_span(m):
            suppressed.setdefault(t, "negated")
    # C4 — the contrastive class. Same outcome as a negation: she is telling him NOT to reach for
    # this, so a card selling it argues with the sentence beside it.
    for m in _CONTRASTIVE_RE.finditer(text):
        for t in _token_span(m):
            suppressed.setdefault(t, "negated")
    for m in _ATTRIBUTED_OWNERSHIP_RE.finditer(text):
        for t in _token_span(m):
            suppressed.setdefault(t, "already_owned")
    for m in _OWNED_POSTMODIFIER_RE.finditer(text):
        for t in _token_span(m):
            suppressed.setdefault(t, "already_owned")

    # OWNERSHIP IS A FACT ABOUT THE GARMENT, NOT ABOUT THE WORD'S POSITION. Every suppression
    # above marks TOKEN SPANS, so a garment she names twice in one turn is suppressed on the
    # mention that carried the cue and free on the other one. Measured twice in the archive, both
    # on `own_then_buy`, and both shipped a buy-card under a sentence saying he already owns it:
    #
    #   "You do. The white oxford I flagged is in your wardrobe. Blazer, grey trousers, WHITE
    #    OXFORD, brown loafers."          -> already_owned on the first, CARDED on the recap list
    #   "You've already got the outfit. Blazer, trousers, loafers, WHITE OXFORD."
    #                                     -> the cue governs "the outfit"; the list is its own span
    #
    # So ownership is promoted to the whole turn: a garment marked owned ANYWHERE in the text is
    # owned EVERYWHERE in it. Only ownership is promoted -- a negation is genuinely local ("not
    # the black boots, the brown ones"), and promoting that would suppress the piece she is
    # actually recommending.
    _owned_words = {
        toks[t].lower().rstrip("s") for t, why in suppressed.items() if why == "already_owned" and t < len(toks)
    }
    if _owned_words:
        for idx, tok in enumerate(toks):
            if tok.lower().rstrip("s") in _owned_words:
                suppressed.setdefault(idx, "already_owned")

    out: list[str] = []
    heads: list[int] = []
    seen: set[str] = set()
    i = 0
    while i < len(toks):
        if not _is_garment(i):
            i += 1
            continue
        # Rightmost head of a compound run: "knit polo" -> polo.
        head = i
        while head + 1 < len(toks) and _is_garment(head + 1) and not _crossed(head, head + 1):
            head += 1
        low = toks[head].lower()

        # `.rstrip("s")` would turn "dress" into "dres" and match nothing — strip ONE trailing s.
        singular = low[:-1] if low.endswith("s") else low
        blocked = _NOT_A_GARMENT_BEFORE.get(low, frozenset()) | _NOT_A_GARMENT_BEFORE.get(singular, frozenset())
        if head + 1 < len(toks) and toks[head + 1].lower() in blocked:
            i = head + 1
            continue

        # Owned? Look back past colour words for a possessive, exactly as the shop path does.
        j = head - 1
        while j >= 0 and toks[j].lower() in COLOR_WORDS:
            j -= 1
        if j >= 0 and toks[j].lower() in OWNERSHIP_CUES:
            i = head + 1
            continue

        if head in replaced:
            i = head + 1
            continue

        # TOO-GENERIC RUNS FIRST (2026-08-26). It used to run after the suppression check, so
        # "olive up top" — head noun `top`, which is on this list — was reported as
        # `already_owned` rather than skipped as generic. Both outcomes decline the card and
        # the artifact named the wrong reason, which is the one thing an outcome token exists
        # not to do.
        # A VERB, NOT A GARMENT. See `_used_as_a_verb`: "personality suits you" carded a
        # literal suit. Checked before every other decline so the outcome token names the
        # real reason.
        # A noun at the end of one sentence cannot become a verb merely because
        # the next sentence starts with a determiner ("Chelsea boots. The tonal
        # contrast..."). The polysemy guard otherwise drops the specific first
        # mention and leaves a later generic "those boots" recap.
        if not (head + 1 < len(toks) and _crossed(head, head + 1)) and _used_as_a_verb(toks, head, i):
            _log(Outcome.VERB_NOT_GARMENT, " ".join(toks[head : head + 2]))
            i = head + 1
            continue

        # "It keeps this from looking like a suit" is a comparison to reject,
        # not a recommendation to wear a suit. A false full-body card would
        # otherwise erase the separately named shirt and trousers on the board.
        if (
            singular == "suit"
            and head >= 2
            and toks[head - 1].lower() in {"a", "an"}
            and toks[head - 2].lower() in {"like", "as"}
        ):
            _log(Outcome.GENERIC_RULE, " ".join(toks[head - 2 : head + 1]))
            i = head + 1
            continue

        # A LOOK, NOT A PIECE. "That's very Oxford." See `_used_as_an_aesthetic_label`. Sits
        # beside the verb test because it is the same class of mistake -- a garment word doing a
        # job that is not naming a garment -- and it gets its own outcome token for the same
        # reason: a decline that cannot say WHY is indistinguishable from the feature being off.
        if _used_as_an_aesthetic_label(toks, head):
            _log(Outcome.AESTHETIC_LABEL, " ".join(toks[max(0, head - 1) : head + 1]))
            i = head + 1
            continue

        # A DIGIT FRAGMENT IS NOT A MODIFIER. `_WORD_RE` matches letters only, so "1950s Oxford
        # dons" tokenizes the year's tail as a bare `s` and the walk collected it -- prod shape
        # `s oxford`, which then reached the index as the search token "s". One letter is never a
        # garment attribute.
        #
        # GUARDED ON `_MODIFIER_STOP`, and that guard is the whole rule. "a shirt" and "a tee"
        # also have a one-letter token in front; the difference is that `a` is a stop word, so the
        # walk would never have collected it. Only a single letter the walk WOULD take is a
        # fragment. Without this condition the check rejects every garment behind an article.
        _prev = toks[head - 1].lower() if head > 0 else ""
        if len(_prev) == 1 and _prev.isalpha() and _prev not in _MODIFIER_STOP:
            _log(Outcome.AESTHETIC_LABEL, " ".join(toks[head - 1 : head + 1]))
            i = head + 1
            continue

        if low in _TOO_GENERIC:
            i = head + 1
            continue

        if head in suppressed:
            _log(suppressed[head], " ".join(toks[max(0, head - 2) : head + 1]))
            i = head + 1
            continue

        if low in seen:
            i = head + 1
            continue
        seen.add(low)

        mods: list[str] = []
        k = head - 1
        # THREE, not two. At two, "a white spread collar shirt" collected ["spread", "collar"]
        # and dropped "white" — and neither survivor is a constraint modifier, so the wide
        # fallback accepted any shirt and carded a SKY BLUE one for a white ask. Colour is the
        # most visible error a card can make, and it was the one word being thrown away.
        #
        # SCOPED TO THIS SITE. The identical cap in `_extract_offered_garment` above arms the SHOP
        # search, which now takes its constraints from `recommend._query_constraints` reading the
        # raw utterance, so it does not need widening and is deliberately left alone.
        while k >= 0 and len(mods) < 3 and toks[k].lower() not in _MODIFIER_STOP:
            if _crossed(k, k + 1):
                break
            mods.insert(0, toks[k].lower())
            k -= 1
        # A TRAILING COLOUR COUNTS. This walk only goes LEFT, so "a camp collar shirt in olive"
        # reached the index as "camp collar shirt" and carded a WHITE seersucker one — the same
        # contradiction the modifier cap was producing, arriving from the other side. English puts
        # a colour after the noun freely ("a shirt in olive", "trousers in charcoal") and she
        # writes that way, so this is not an edge case.
        #
        # It lives HERE rather than in `refine_phrase`, which is where it looks like it belongs:
        # `_lookup` calls that as `refine_phrase(phrase, phrase)`, so it only ever sees the
        # extracted phrase and the words after the noun are already gone by then. This scan is the
        # only one that reads the reply.
        #
        # Narrow on purpose: only `in <colour>` immediately after the head noun, only a real
        # COLOR_WORD, only when no colour was collected already, and it stops at the first word
        # that is neither an article nor a tone word — so it cannot read into the next clause and
        # rebuild a garment she never named.
        # ANCHORED ON A LITERAL "in", AND BOUNDED BY PUNCTUATION. Both are load-bearing. Without
        # the anchor, "dark wash jeans, a white tee" walked past the article and stole the TEE's
        # colour for the jeans. Without the boundary, the same walk crosses the comma even when an
        # "in" follows it. The scan therefore starts only when the very next token is "in" and no
        # punctuation separates it from the noun.
        if (
            not any(m in COLOR_WORDS for m in mods)
            and head + 1 < len(toks)
            and toks[head + 1].lower() == "in"
            and not _crossed(head, head + 1)
        ):
            for offset in range(head + 2, min(head + 6, len(toks))):
                low_t = toks[offset].lower()
                if _crossed(offset - 1, offset):
                    break
                if low_t in COLOR_WORDS:
                    mods.insert(0, low_t)
                    break
                if low_t not in ("a", "an", "the") and low_t not in _TONE_MODIFIERS:
                    break

        out.append(" ".join([*mods, low]))
        heads.append(head)
        i = head + 1

    # A GARMENT THAT DESCRIBES ANOTHER GARMENT. Last, because it needs the slots, and the slot
    # of a phrase is only knowable once the phrase is assembled. See `_COPULA_RE`: within one
    # clause, a garment on the far side of a copula from a garment on the SAME BODY SLOT is a
    # description of that piece rather than a second piece. "Boots are the natural shoe for all
    # of it" is one recommendation; the extractor read two and the index answered the second
    # with a mule.
    if len(out) > 1:
        drop: set[int] = set()
        for b in range(1, len(out)):
            for a in range(b):
                lo, hi = spans[heads[a]].end(), spans[heads[b]].start()
                between = text[lo:hi]
                if any(ch in _MODIFIER_BOUNDARY for ch in between):
                    continue  # different clause — not a predicate about the first
                if not _COPULA_RE.search(between):
                    continue
                if slot_of(out[a]) != slot_of(out[b]):
                    continue  # a different part of the body is a different piece
                drop.add(b)
        if drop:
            for b in sorted(drop):
                _log(Outcome.DESCRIBES_ANOTHER, out[b])
            out = [g for k, g in enumerate(out) if k not in drop]
    return out


def slot_of(phrase: str) -> str:
    """Where `phrase` sits on the body — see `SLOT_ORDER`."""
    from services.mart.garment_vocab import canonical_garment

    low = (phrase or "").lower()
    # FOOTWEAR WINS OVER THE HEAD NOUN. "cap toe oxfords" resolves to `oxford`, which slots to the
    # shirt family, so the shoe was being shown among the tops. A construction word (or the
    # literal "cap toe" / "moc toe" written open) is unambiguous about what the piece is.
    if "cap toe" in low or "moc toe" in low or any(w in low for w in _SHOE_CONSTRUCTION):
        return "feet"
    noun = _head_noun(phrase)
    return _SLOT_OF.get(canonical_garment(phrase) or "", _SLOT_OF.get(noun, _SLOT_FALLBACK))


def reconcile_cards(cards: list | None, shipped_text: str) -> list:
    """Drop cards whose garment did not survive the rewrite chain.

    F5 — THE GATES READ PRE-REWRITE TEXT, AND THE USER HEARS THE POST-REWRITE LINE. Cards are
    resolved inside the handler, on the model's raw output; `trim_incomplete_tail`,
    `scrub_phrase_tics` and `reduce_em_dash_density` run afterwards in the controller and can
    delete or re-punctuate the sentence a gate keyed on. Run 3's puffer card is the case: the
    event was classified `interrogative` because of a trailing question that existed only in
    raw, and the shipped sentence was declarative.

    This is the SMALL half of the fix, deliberately. Moving card resolution after the chain
    would change a handler return contract; re-checking the shipped text does not, and it
    answers the same question — is the thing she carded still something she said.

    Matching is on the head noun, because the chain rewords: "the navy polo" can ship as "that
    polo" and it is the same garment. A card whose garment is gone entirely is dropped.
    """
    if not cards:
        return []
    text = (shipped_text or "").lower()
    if not text.strip():
        return []
    kept = []
    for card in cards:
        # `item_name` IS her phrase — the card's own contract says so ("the label is HER
        # phrase, not the SKU title"). The card is a strict {item_name, image_url} whitelist
        # on purpose, so nothing new may be hung on it to make this easier: it is a picture,
        # never an offer, and a field added here would ship to the phone.
        phrase = card.get("item_name") if isinstance(card, dict) else str(card)
        head = _head_noun(str(phrase or ""))
        if not head:
            kept.append(card)  # nothing to check — do not drop on a parse miss
            continue
        if head in text or head.rstrip("s") in text or f"{head}s" in text:
            kept.append(card)
    return kept


def slot_of_known(phrase: str) -> str | None:
    """`slot_of`, but `None` instead of the catch-all when nothing was recognised.

    WHY THIS EXISTS. `_SLOT_FALLBACK` is "full", so `slot_of` answers "full" for EVERY word it
    does not know — "white", "leather", "the", "xyzzy". That is right for its own callers, which
    need a slot to sort by and would rather put an unknown piece somewhere than nowhere.

    It is wrong for anything that GATES on the answer. D3's coverage instrument asks "did
    OBSERVATION see a garment in this slot", and a description containing any unrecognised word
    would have answered "full: visible" — a false VISIBLE, which is the one label F1 must never
    wrongly grant, since it is the only one that may ground a claim about the current look.

    Genuine full-body garments (dress, jumpsuit, romper, suit) still return "full" here; only
    the fallback becomes None. Callers that want the old permissive behaviour keep using
    `slot_of` — this is an addition, not a change.
    """
    low = (phrase or "").lower()
    if "cap toe" in low or "moc toe" in low or any(w in low for w in _SHOE_CONSTRUCTION):
        return "feet"
    from services.mart.garment_vocab import canonical_garment

    canon = canonical_garment(phrase) or ""
    if canon in _SLOT_OF:
        return _SLOT_OF[canon]
    noun = _head_noun(phrase)
    if noun in _SLOT_OF:
        return _SLOT_OF[noun]
    return None


def order_by_slot(items: list[dict]) -> list[dict]:
    """Head-to-toe, with every alternative for one slot kept adjacent.

    Sorting is STABLE on the slot index alone, so within a slot the pieces stay in the order she
    said them — "jeans or chinos" arrives as jeans then chinos, sitting next to each other, and a
    full outfit reads cap, jacket, tee, jeans, boots, belt down the strip.
    """
    return sorted(items, key=lambda it: SLOT_ORDER.index(it["_slot"]) if it["_slot"] in SLOT_ORDER else len(SLOT_ORDER))


def _spec_for(phrase: str) -> Any:
    """A ProductSpec carrying just enough for `query_local_products` to match.

    Lazy-imported exactly as `recommend.py` does it — the harness import chain is heavy and a
    coaching turn that cards nothing should not pay for it at module load.
    """
    from services.mart.garment_vocab import detected_color
    from services.mart.harness.specs import ProductSpec

    constraints: dict[str, Any] = {}
    color = detected_color(phrase)
    if color:
        # Feeds query._explicit_color -> the `colors && ARRAY[...]` predicate, so "olive
        # trousers" cards an olive pair rather than whichever colourway sorts first.
        constraints["color"] = color
    return ProductSpec(
        spec_id="reference_card",
        query=phrase,
        intent="vouched",
        constraints=constraints,
        user_context={},
    )


#: The outcomes of the turn currently being resolved, in order. Reset by
#: `resolve_reference_cards` and appended to by `_log`.
#:
#: WHY THIS EXISTS. Every path already logged its outcome, and the module docstring says why:
#: "a gate that silently declines is indistinguishable from a feature that is switched off".
#: That was true of Railway and untrue of the harness — a run artifact showed cards or it showed
#: nothing, so a turn where the index HAD NO ILLUSTRATION and a turn where a gate SUPPRESSED one
#: read identically, and so did a turn where the whole feature was off. The visual channel was
#: about to get five new suppression rules on top of that, which would have made every one of
#: them unattributable the moment it fired.
#:
#: A ContextVar rather than a bare module global: `resolve_reference_cards` gathers its lookups,
#: and the backend serves more than one user at a time. Each gathered task gets a COPY of the
#: context, so the var cannot be re-bound from inside one — but the copies share the list
#: OBJECT, which is why the reset assigns a fresh list and the appends mutate in place.
#: `default=None`, NOT `default=[]`. A mutable default on a ContextVar is one shared list for
#: every context that never calls `.set()`, so it accumulates forever and leaks between turns.
#: Proven in self-review: two direct `extract_garments` calls, never through the resolver, and
#: the second one's outcomes sat on top of the first's. Production always resets — the resolver
#: is `extract_garments`'s only prod caller — so the blast radius today is nil, which is
#: exactly why it would have gone unnoticed until something else called the extractor.
_CARD_OUTCOMES: contextvars.ContextVar[list[tuple[str, str]] | None] = contextvars.ContextVar(
    "reference_card_outcomes", default=None
)


#: THE CARD SURFACE IS NOT ALWAYS THE SHOP'S TO TAKE.
#:
#: Two gates in `_maybe_reference_cards` zero the strip on a photo turn, and both are right for the
#: case they were ruled for and wrong for this one:
#:   - `shop_pending_offered` — "a shop turn owns the card surface". But that flag means SHE OFFERED,
#:     not "products are on screen". On a turn whose reply ends "...want me to find some?" the
#:     surface is empty and the suppression buys nothing.
#:   - condition 9 — "no stock card while his own photo is the primary visual". Ruled for a turn
#:     where she is coaching the fit he is WEARING, where a catalogue photo is a worse picture of
#:     his own jacket. On a complementary turn the card shows the TROUSERS, not his jersey — it
#:     reinforces the recommendation, which is the same reasoning that already exempted a shop
#:     recommendation (ruling 1, 2026-08-30).
#:
#: So one narrow, opt-in exemption, set by the caller that has ruled for its own turn.
#:
#: A CONTEXTVAR, NOT AN ATTRIBUTE ON THE CONTROLLER. The controller is a TTLCache-shared object
#: serving overlapping turns (api/routes/conversation.py, and rating_handlers' R2 comment documents
#: the interleaving in detail). `self._flag = True` with a `finally` clear lets turn A's cleanup
#: clear turn B's flag mid-flight — which is `_reasoner_prewarm_inflight` again, under a new name.
#: A ContextVar is per-task by construction. `default=False` is immutable, so unlike `_CARD_OUTCOMES`
#: there is nothing to share; the reset is still by TOKEN, because nested use must restore what it
#: found rather than assume False.
_CARDS_OUTRANK_SHOP: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "reference_cards_outrank_shop_offer", default=False
)


def cards_outrank_shop_offer():
    """Context manager: on THIS turn, an armed shop offer and the user's own photo do not suppress
    reference cards. Scoped to the calling task; restores the previous value by token."""
    import contextlib

    @contextlib.contextmanager
    def _scope():
        token = _CARDS_OUTRANK_SHOP.set(True)
        try:
            yield
        finally:
            _CARDS_OUTRANK_SHOP.reset(token)

    return _scope()


def cards_outrank_shop() -> bool:
    """Has the caller ruled that cards win on this turn? (see _CARDS_OUTRANK_SHOP)"""
    return bool(_CARDS_OUTRANK_SHOP.get())


def card_outcomes() -> list[dict[str, str]]:
    """What happened to every garment on the turn just resolved, as `[{outcome, phrase}]`.

    Read by the harness capture path so a run artifact can say WHY a turn is quiet. Empty when
    `resolve_reference_cards` has not run in this context.
    """
    return [{"outcome": o, "phrase": p} for o, p in (_CARD_OUTCOMES.get() or [])]


def begin_card_turn() -> None:
    """Start a turn's outcome record. Call once, before any gate can decline.

    `resolve_reference_cards` resets the record when it starts — but a turn declined at the gate
    BEFORE the resolver never reaches that reset, so `note_suppressed` appended onto whatever the
    previous turn left behind. Surfaced by a test that asserted the exact outcome list for a
    suppressed turn and got the prior turn's decline sitting in front of its own. In prod this is
    an observability defect rather than a behavioural one — the strip is still correct — but the
    outcomes are the record we reach for when asking why a strip was empty, and one that quietly
    reports another turn's reasons is worse than no record. Exactly the leak `_CARD_OUTCOMES`'s own
    note warns about, from the one direction it did not cover.

    Fresh list, not `.clear()`, for the reason given on `_CARD_OUTCOMES`: gathered lookups share
    the list OBJECT, so rebinding is what isolates this turn.
    """
    _CARD_OUTCOMES.set([])


def note_suppressed(outcome: str, reason: str = "") -> None:
    """Record a decline made BEFORE the resolver ran.

    `_maybe_reference_cards` declines on three conditions without ever calling
    `resolve_reference_cards`, so the outcome channel stayed empty on exactly the turns a reader
    most wants a reason for. `_log` already handles a caller that did not come through the
    resolver -- it gives it its own list -- so this is a name for that path rather than new
    machinery.
    """
    _log(outcome, reason)


#: B1 -- A GLOBAL OWNERSHIP QUANTIFIER. A claim that the OUTFIT AS A WHOLE is already his.
#:
#: THE FIRST VERSION WAS A PHRASE LIST WEARING A RULE'S CLOTHES, AND THE FIRST LIVE FIRE PROVED IT.
#: I built it from the three instances in the wave -- nothing different from what you already wear,
#: same stuff you already own, you've got the pieces -- and one local run of `exploration` produced
#: a FOURTH phrasing it could not see:
#:
#:     Heavyweight tee, carpenter pants, boots. EXACTLY WHAT YOU ALREADY OWN.
#:     [CARD] heavyweight tee   [CARD] carpenter pants   carded cards=2
#:
#: Same defect, same turn shape, two buy-links, invisible. That is register entry 13 landing on my
#: own work inside the round that booked it, and it was caught by FIRING rather than by testing --
#: which is the tell Phase F named four times.
#:
#: SO THE RULE IS COMPOSITIONAL RATHER THAN ENUMERATED. A global ownership claim is a TOTALITY
#: WORD standing next to an OWNERSHIP PREDICATE, in either order, within one clause:
#:
#:   TOTALITY    nothing / all / everything / same / exactly / just / only / the pieces / the whole
#:   OWNERSHIP   you own / you have / you've got / you already wear / yours
#:
#: "Exactly what you already own" is `exactly` + `you already own`. "Same stuff you already own" is
#: `same` + `you already own`. "You've got the pieces" is `the pieces` + `you've got`. One rule,
#: four phrasings, and the fifth costs nothing.
#:
#: WHAT KEEPS IT NARROW is the totality word. "You've got a watch on already" has the ownership
#: predicate and no totality, so it stays a per-garment observation and still cards -- which is the
#: measurement that matters, because over-firing here suppresses legitimate commerce.
#: `the outfit` JOINED THE TOTALITY LIST, and the omission cost a measured card. `the whole \w+`
#: was here and matched "the whole thing"; the far more common way she says it -- "You've already
#: got THE OUTFIT. Blazer, trousers, loafers, white oxford." -- matched nothing, so B1 passed and
#: the recap list behind it carded the oxford he had just been told he owns.
_TOTALITY = (
    r"(?:nothing|not\s+a\s+thing|all|everything|every\s+piece|same|exactly|just|only"
    r"|the\s+pieces|the\s+whole\s+\w+|the\s+(?:outfit|fit|look)|anything\s+else)"
)
_OWNERSHIP = (
    r"(?:you\s+(?:already\s+)?(?:own|have|wear)|you(?:'ve|\s+have)\s+(?:already\s+)?got"
    r"|(?:is|are|it'?s|they'?re)\s+(?:all\s+)?(?:already\s+)?yours"
    r"|in\s+your\s+closet|in\s+your\s+rotation)"
)

#: EITHER ORDER, WITHIN ONE CLAUSE. The totality can lead ("nothing different from what you already
#: wear") or trail ("you've got the pieces"), and a clause boundary between them means they are
#: about different things.
_CLAUSE = r"[^.!?;:,\u2014\u2013]{0,40}"
_CLAIMS_ALL_OWNED_RE = re.compile(
    rf"\b{_TOTALITY}\b{_CLAUSE}\b{_OWNERSHIP}\b" rf"|\b{_OWNERSHIP}\b{_CLAUSE}\b{_TOTALITY}\b",
    re.I,
)


def claims_all_owned(response_text: str) -> bool:
    """B1 — does this sentence assert the whole outfit is already his? Never raises.

    Checked per SENTENCE so a global claim in one breath does not license cards in another, and an
    interrogative is exempt outright: "is there any chance you have a belt?" carries the verb and
    asserts nothing, and counting it punishes the thing she is supposed to do when she does not
    know. That false-positive class is what took the phantom-ownership count to 23.
    """
    if not response_text or not isinstance(response_text, str):
        return False
    try:
        for sentence in re.split(r"(?<=[.!?])\s+", response_text):
            sentence = sentence.strip()
            if not sentence or sentence.endswith("?"):
                continue
            if _CLAIMS_ALL_OWNED_RE.search(sentence):
                return True
        return False
    except Exception:  # noqa: BLE001 -- a gate check must never cost the turn
        return False


def _log(outcome: str, phrase: str, extra: str = "") -> None:
    logger.info("[REFCARD] outcome=%s phrase=%r%s", outcome, (phrase or "")[:60], extra)
    try:
        current = _CARD_OUTCOMES.get()
        if current is None:
            # A caller that did not come through `resolve_reference_cards`. Give it its own
            # list rather than a shared one — see `_CARD_OUTCOMES`.
            current = []
            _CARD_OUTCOMES.set(current)
        current.append((outcome, (phrase or "")[:60] + extra))
    except Exception:  # pragma: no cover - a diagnostic must never cost a card
        pass


#: Marker distinguishing a garment identity from an image URL inside the card-memory window.
#: The window is a list of strings on `SessionState`, and widening it to a list of dicts would
#: be a schema change across every reader for one extra field. A prefix no URL can carry keeps
#: both facts in the existing shape.
_IDENTITY_PREFIX = "id:"


def card_identity(phrase: str) -> str:
    """What makes two cards the SAME card. Head noun plus slot.

    Not the image URL, which was the old repeat suppressor's key and which two lookups of one
    garment can differ on. Not the raw phrase either: "the cream chinos" and "those chinos" are
    one garment, and a phrase-keyed memory re-cards on a rewording.
    """
    head = _head_noun(phrase or "")
    if not head:
        return ""
    # A phrase that resolves to no KNOWN slot is not a garment, whatever its head noun looks
    # like — `_head_noun("the")` returns "the", and `slot_of` would file it under the "full"
    # catch-all, minting an identity for a determiner. An identity that matches nothing real is
    # harmless; one that matches the wrong thing suppresses a card that should have shown.
    slot = slot_of_known(phrase)
    if slot is None:
        return ""
    return f"{head.rstrip('s')}|{slot}"


MAX_REFERENCE_CARDS = 4
"""Ceiling on one turn's strip.

WAS SIX, AND SIX WAS REASONED FROM THE OFFER MODEL: a full outfit is three or four slots and
she offers an alternative in one of them, so five would cut a real outfit short. That argument
was about a strip the user SHOPS from, where seeing every option matters.

An illustration is not shopped, it is glanced at. `celebrity_decode` f75e9257 shipped SIX
cards on turn 1 and five on turn 2 — eleven pictures against two spoken sentences — and a
screen with six photographs on one sentence is its own failure whatever it is selling. Nothing
bounded volume; six was the ceiling and she reached it.

Four, not three, and the ordering test is what settled it. A real outfit reply names four
slots — bottom, bottom, base, outer — and three cuts the case the whole-slot rule below exists
to protect. Four halves the observed strip, keeps a full outfit intact, and is the largest
number that cannot show a sixth picture for a single sentence.

The cap is still applied by WHOLE SLOT, never mid-slot: showing "jeans" without the "chinos"
she offered beside it turns a choice into an instruction, which is worse than one fewer card.
"""


async def resolve_reference_cards(
    response_text: str,
    user_text: str,
    *,
    gender: str = "men",
    style: Any = None,
    recent_card_images: list[list[str]] | None = None,
    owned_items: Any = (),
    shown_in_photo: str | None = None,
    visual_mode: str = "reference",
) -> list[dict]:
    """Cards for every piece she named, ordered head-to-toe. [] when nothing qualifies.

    Never raises. Each garment is gated on its own — a reply can card the trousers and decline
    the tee he already owns — and the surviving cards are ordered by `SLOT_ORDER` so tops sit
    together, bottoms sit together, and the strip reads down the body.
    """
    import utils.config as cfg

    # Fresh list, not `.clear()` — see `_CARD_OUTCOMES`. Assigning re-binds the var in THIS
    # context only, which is exactly the isolation wanted between concurrent turns.
    _CARD_OUTCOMES.set([])

    if not getattr(cfg, "EURA_VISUAL_CARDS_ENABLED", False):
        _log(Outcome.FLAG_OFF, "")
        return []

    # What lane this turn is asking for. Resolved here rather than passed in from the handler so
    # every caller gets it for free and none of them has to know the vocabulary; `style` is only
    # an injection point for tests.
    from services.mart.style_context import resolve_style_context

    ctx = style if style is not None else resolve_style_context(user_text, response_text)

    garments = extract_garments(response_text)
    if not garments:
        # Logged, not silent: this is almost certainly the most common outcome (she coaches
        # without naming a piece) and it was invisible in v1, which made the hit rate unknowable.
        _log(Outcome.NO_GARMENT, "")
        return []

    # Gate first — every check here is pure text and costs nothing, so a reply that survives none
    # of them never touches the database.
    survivors: list[str] = []
    # B1 (Phase G, wave 1) — SHE SAID HE ALREADY OWNS ALL OF IT. NO CARD MAY SHIP.
    #
    # Checked ONCE for the whole turn rather than per garment, because the claim is about the whole
    # outfit and the per-garment checks below are structurally unable to see it: "nothing different
    # from what you already wear" names no garment, so `is_verified_owned` is asked about
    # `heavyweight tee` and answers no, correctly, and the card ships under a sentence saying he
    # owns it. On `90602c49` T3 that produced ONE already_owned and THREE carded on one turn, with
    # the contradiction printed in the gate's own log.
    #
    # THE GATE ALREADY HELD BOTH HALVES OF THIS AND NOTHING JOINED THEM. Family 3.
    if claims_all_owned(response_text):
        for phrase in garments:
            _log(Outcome.CLAIMED_ALL_OWNED, phrase)
        return []

    for phrase in garments:
        if _is_interrogative(response_text, phrase):
            _log(Outcome.INTERROGATIVE, phrase)
        elif _is_recap(response_text, phrase):
            _log(Outcome.RECAP, phrase)
        elif _is_generic_rule(response_text, phrase):
            _log(Outcome.GENERIC_RULE, phrase)
        elif not _is_novel(phrase, user_text):
            _log(Outcome.NOT_NOVEL, phrase)
        elif _is_the_photographed_garment(phrase, shown_in_photo):
            # CONDITION 9, PER GARMENT (2026-09-02). The ruling — "no stock card while his own
            # photo is the primary visual" — was enforced as a TURN-LEVEL blackout: a verdict for
            # the frame in hand meant no cards at all. Measured on a real voice run, that cost the
            # whole strip on a turn of pure recommendation ("Clean tee, dark jeans, white
            # sneakers." over a photo of a jersey), and on voice it cost EVERY such turn, because
            # a camera invocation always prewarms the reasoner.
            #
            # The ruling's own words are about ONE garment: "a catalogue photo is a worse picture
            # of his own jacket". That is true of the jacket and false of the trousers he is not
            # wearing — a card for those illustrates the recommendation instead of competing with
            # his photo, which is exactly the case the shop-recommendation exemption was already
            # carved for (ruling 1, 2026-08-30). So the gate keeps its meaning and loses its blast
            # radius: the garment IN the photo is still never carded.
            #
            # Unknown photo contents fall back to the blackout — see `_maybe_reference_cards`.
            # If we cannot tell what he is holding, we cannot tell whether a card competes with it,
            # and suppressing is the conservative direction for a rule being narrowed.
            _log(Outcome.USER_PHOTO_PRIMARY, phrase)
        elif is_verified_owned(phrase, owned_items):
            # A4 — HE ALREADY HAS THIS ONE. `Outcome.ALREADY_OWNED` was declared on 2026-08-26
            # alongside NEGATED and DESCRIBES_ANOTHER, described in its own comment as "a card
            # that would have illustrated the OPPOSITE of the sentence beside it", and it has
            # had ZERO producers ever since. Family 1, built-but-not-routed, inside the gate
            # that needed it: `exploration` T4 carded the denim jacket in his own closet.
            _log(Outcome.ALREADY_OWNED, phrase)
        else:
            survivors.append(phrase)
    if not survivors:
        return []

    # Gathered because the lookups are independent — but MEASURED, this currently buys nothing:
    # `ClosetDatabase`'s shared pool serialises concurrent access end to end (1/2/4/8 concurrent
    # `SELECT 1` measure 331/648/1759/4013ms — exactly linear). So a strip of N cards costs N
    # queries of wall-clock, not one, and that is a property of the shared DB layer rather than
    # of this module. It is affordable at prod query times (~15-40ms co-located, against ~335ms
    # from a dev laptop where nearly all of it is RTT) and it is what `MAX_REFERENCE_CARDS`
    # bounds. Left as `gather` because it is the correct shape and costs nothing — if the pool
    # ever stops serialising, this becomes parallel for free.
    import asyncio

    # F10(b) — ONE IDENTITY FUNCTION, USED BY BOTH CHECKS.
    #
    # `_is_novel` asks "did HE just say this garment" against recent user text; the repeat
    # suppressor asked "have we shown this IMAGE" against recent card URLs. Two notions of the
    # same word, and they disagreed inside a single turn: run 7 suppressed `cream chinos` as a
    # repeat while re-carding `navy polo` beside it with a DIFFERENT image, because a different
    # URL for the same garment is invisible to a URL-keyed memory.
    #
    # The identity of a card is the GARMENT, not the picture of it. `card_identity` is that
    # function, and the memory now carries it alongside the URL so the same garment gets the
    # same suppression decision and, when it is shown again, the same image.
    seen_images = frozenset(
        u
        for turn in (recent_card_images or [])[-CARD_MEMORY_TURNS:]
        for u in (turn or [])
        if isinstance(u, str) and u.strip() and not u.startswith(_IDENTITY_PREFIX)
    )
    seen_identities = frozenset(
        u[len(_IDENTITY_PREFIX) :]
        for turn in (recent_card_images or [])[-CARD_MEMORY_TURNS:]
        for u in (turn or [])
        if isinstance(u, str) and u.startswith(_IDENTITY_PREFIX)
    )
    if seen_identities:
        _kept = []
        for phrase in survivors:
            if card_identity(phrase) in seen_identities:
                _log(Outcome.NOT_NOVEL, phrase)
                continue
            _kept.append(phrase)
        survivors = _kept
        if not survivors:
            return []
    # THE PALETTE IS THE WHOLE REPLY'S, NOT THE GARMENT'S SENTENCE. This module's usual idiom is
    # `_sentence_with` -- the recap and interrogative tests both scope to the noun's own sentence,
    # for good reasons documented there -- and it is the WRONG tool here. In the prod turn the
    # palette and the garments are in different sentences:
    #
    #     "Think deep burgundy, forest green, camel, and black. Lots of wool, tweed, and corduroy.
    #      Layered knits over collared shirts, wide-leg trousers, loafers or boots."
    #
    # Sentence scope sees no colour on any garment and the strip came back white and navy, against
    # a reply that had just named four colours. Do not "fix" this back to sentence scope.
    #
    # EVERY GARMENT IS SCORED AGAINST EVERY COLOUR, deliberately. For "burgundy knit, camel
    # trousers" a camel knit therefore scores as well as a burgundy one. Attributing each colour
    # to its own garment would need a binding the extractor does not produce, and on a strip of at
    # most four cards the cost of getting it approximately right is small against the cost of the
    # status quo, which is ignoring the palette entirely.
    from services.mart.garment_vocab import detected_colors

    palette = tuple(detected_colors(response_text))

    if visual_mode == "outfit" and getattr(cfg, "EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED", False):
        try:
            from services.look_board.retrieval import resolve_outfit_visuals

            outfit = await resolve_outfit_visuals(
                survivors,
                gender=gender,
                style=ctx,
                palette=palette,
                monochrome=_outfit_monochrome_requested(response_text, user_text),
                seen_images=seen_images,
            )
            for outcome in outfit.outcomes:
                logger.info("[OUTFIT_VISUAL] %s", outcome)
            logger.info(
                "[OUTFIT_VISUAL] terminal_reason=%s requested_slots=%d final_slots=%d "
                "local_query_ms=%s catalog_calls=%d catalog_ms=%s",
                outfit.terminal_reason,
                len(survivors),
                len(outfit.cards),
                outfit.local_query_ms,
                outfit.catalog_calls,
                outfit.catalog_ms,
            )
            if outfit.cards:
                _log(
                    Outcome.CARDED,
                    ", ".join(c["item_name"][:24] for c in outfit.cards),
                    extra=f" cards={len(outfit.cards)}",
                )
            return outfit.cards
        except Exception as exc:  # new visual path must never cost the turn
            logger.warning("[OUTFIT_VISUAL] batch resolver failed; falling back to cards: %s", exc)

    results = await asyncio.gather(
        *(_lookup(p, gender, ctx, seen_images, palette) for p in survivors), return_exceptions=True
    )

    picked: list[dict] = []
    for phrase, card in zip(survivors, results, strict=False):
        if isinstance(card, BaseException):
            logger.warning("[REFCARD] lookup raised for %r (no card): %s", phrase, card)
            continue
        if card is not None:
            # `_title` is the private carrier from `_lookup`; `title`/`name` keep working for any
            # caller that builds a card the old way.
            title = str(card.get("_title") or card.get("title") or card.get("name") or "")
            if title and not category_matches(phrase, title):
                # A8 — the picture is of the wrong kind of thing. Reported rather than silently
                # dropped, so a reader can tell "no honest illustration exists" from "the index
                # answered with a different object", which were one silence before this.
                _log(Outcome.WRONG_CATEGORY, f"{phrase} -> {title[:60]}")
                continue
            card["_slot"] = slot_of(phrase)
            picked.append(card)

    if not picked:
        return []

    ordered = order_by_slot(picked)

    # Cap by whole slot — see MAX_REFERENCE_CARDS.
    out: list[dict] = []
    for slot in SLOT_ORDER:
        group = [c for c in ordered if c["_slot"] == slot]
        if not group:
            continue
        if len(out) + len(group) > MAX_REFERENCE_CARDS:
            break
        out.extend(group)
    for c in out:
        c.pop("_slot", None)
        # `_title` is the SKU title and must not reach the client. The label is her phrase, and
        # the whole reason the title was dropped in the first place is that it carries the brand
        # ("Stan Ray Painter Pant"). It exists only so the A8 gate above can read it.
        c.pop("_title", None)
    _log(Outcome.CARDED, ", ".join(c["item_name"][:24] for c in out), extra=f" cards={len(out)}")
    return out


#: HOW A PIECE IS WORN, NOT WHAT IT IS. These describe an action the wearer takes; no product is
#: "a tucked". As search tokens they can only ever narrow to nothing -- "layered knits" AND-ed
#: `layered` against the knit family, matched zero rows, and fell through to the wide fallback,
#: which (with no constraint modifier to enforce) then took whichever row sorted first by
#: `shopify_id`. That is how a reply about dark academia carded a white-and-navy GREATS knit.
#:
#: MEMBERSHIP IS EVIDENCE-BASED, not intuition -- each candidate was counted against the live
#: index before being added or held back:
#:     layered  21 titles, all of them a DESIGN word on shirts/tees ("Layered Stripe Georgie
#:              Shirt"), never on a knit -- so it cannot serve the phrase she actually writes.
#:     tucked / rolled / draped / untucked  0 titles each. Pure instruction.
#: HELD BACK, deliberately, because the catalogue really does use them as product words:
#:     stacked   9 titles, all graphic names ("Stacked Logo Tee")
#:     buttoned  7 titles, all product names ("Buttoned Polar Sweatshirt")
#:     cuffed    1 title, and it is a genuine cut ("Cuffed Short")
#: Re-count before extending this set; a word that names products must not be in it.
_STYLING_MODIFIERS = frozenset(
    {
        "layered",
        "tucked",
        "untucked",
        "rolled",
        "draped",
        "open",
    }
)


def _search_tokens(phrase: str) -> list[str]:
    """The words to narrow on: the modifiers, plus the head noun when folding it lost meaning.

    `canonical_garment` folds variants onto the category the index actually keys ("cargos" ->
    `pant`), which is right for FINDING the shelf and wrong for choosing a row on it: every
    trouser in the catalogue is a `pant`, so "wide-leg cargos" came back a pleated herringbone
    trouser. The word "cargo" is the whole difference and it was being dropped as the head noun.

    So when the fold changes the word, the original comes back as a search token — and as a
    CONSTRAINT one (see `constraint_modifiers`), because a garment subtype is something a product
    either is or is not. A pleated trouser shown for "cargos" contradicts rather than
    under-specifies.
    """
    from services.mart.garment_vocab import subtype_token

    tokens = [t.lower() for t in _WORD_RE.findall(phrase)]
    mods = [t for t in tokens[:-1] if t not in _STYLING_MODIFIERS]
    # The head noun comes back ONLY when the family fold lost meaning ("cargos" -> `pant`, so
    # "cargo" is the whole difference); '' when the fold was lossless. The logic moved to
    # `garment_vocab.subtype_token` so the shop path can reuse the same rule — see its docstring
    # for why it returns the SINGULAR.
    subtype = subtype_token(phrase)
    if subtype:
        mods.append(subtype)
    return mods


async def _lookup(
    phrase: str,
    gender: str,
    ctx: Any = None,
    seen_images: frozenset[str] = frozenset(),
    palette: tuple[str, ...] = (),
) -> dict | None:
    """One garment -> one card, or None. Every failure path is a None, never a raise."""
    phrase = refine_phrase(phrase, phrase)  # normalise spacing/casing; text-level work is done

    try:
        import asyncio

        from services.shopify.query import query_local_products

        def _query(tokens: list[str] | None) -> list[dict]:
            return query_local_products(
                _spec_for(phrase),
                gender=gender,
                max_price=None,  # no price is shown, so nothing to keep honest against a budget
                limit=40,
                title_tokens=tokens,
            )

        # TWO PASSES, narrow then wide. The first asks for the SUBTYPE she named ("camp collar"),
        # which the category predicate alone cannot express; the second drops it. An over-specific
        # subtype must degrade to the right family rather than to silence.
        modifiers = _search_tokens(phrase)
        rows = _drop_unsuitable(await asyncio.to_thread(_query, modifiers or None), gender)
        if not rows and modifiers:
            # WIDE FALLBACK, BUT NOT UNCONDITIONAL. The narrow pass AND-s every modifier, so it
            # misses often and the fallback used to accept whatever sorted first in the family.
            # Measured, that is where every bad card came from: "insulated parka" returned a
            # LIGHTWEIGHT field parka and "merino knit" returned a SHORT SLEEVE knit — on a snow
            # trip. Each one contradicts the advice it is supposed to illustrate, which for a
            # comprehension aid is worse than showing nothing (this module says so twice and then
            # did the opposite here).
            #
            # So the fallback still widens, but the row must carry EVERY constraint modifier.
            #
            # This was `any` — at least one — which is right for a bag of loosely-related words and
            # wrong for this list, because `constraint_modifiers` has ALREADY narrowed it to
            # attributes a product can CONTRADICT. Lacking one is not under-specification, it is
            # disagreement, so satisfying a different one does not compensate. Measured: "heavy
            # wool trousers" was answered with a TROPICAL wool trouser — tropical wool is the
            # lightweight one — because the row carried `wool` and `any` asked for nothing more.
            #
            # The case the old comment defends is unaffected: "black fitted tee" reduces to
            # `["black"]`, since `fitted` is a silhouette word that `constraint_modifiers` drops.
            # With one constraint `any` and `all` are the same test, which is why this went
            # unnoticed — the two only diverge once a phrase states two contradictable attributes.
            wide = _drop_unsuitable(await asyncio.to_thread(_query, None), gender)
            must = constraint_modifiers(modifiers)
            if must:
                wide = [r for r in wide if all(m in (r.get("title") or "").lower() for m in must)]
                if not wide:
                    _log(Outcome.INDEX_MISS, phrase, extra=" reason=no_constraint_match")
                    return None
            rows = wide
    except Exception as e:
        logger.warning("[REFCARD] lookup failed for %r (no card): %s", phrase, e)
        return None

    if not rows:
        _log(Outcome.INDEX_MISS, phrase)
        return None

    # A PICTURE HE HAS ALREADY SEEN IS NOT AN ILLUSTRATION, it is a repeat. Filtered before
    # `_best_row` rather than after, so the SECOND-best row for the same phrase is carded and
    # the garment keeps its picture — silencing the garment would punish the user for her
    # having recommended the same thing twice, which is often the correct advice.
    if seen_images:
        fresh = [r for r in rows if str(r.get("image_url") or "").strip() not in seen_images]
        if not fresh:
            _log(Outcome.REPEATED, phrase, extra=f" rows={len(rows)}")
            return None
        rows = fresh

    row = _best_row(rows, phrase, ctx, palette)
    if row is None:
        _log(Outcome.NO_IMAGE, phrase, extra=f" rows={len(rows)}")
        return None

    # THE LABEL IS HER PHRASE, NOT THE SKU TITLE. The title is where the brand lives —
    # "Stan Ray Painter Pant", "Rowing Blazers Gift Card" — so dropping the `brand` field while
    # keeping the title would have moved the brand name one line up rather than removed it.
    # Her phrase is also the only label that cannot contradict what she just said, which is the
    # whole job of a comprehension aid: the card now reads "Example: camp collar shirt" because
    # that is the thing she asked him to picture.
    card = {
        "item_name": phrase.strip(),
        "image_url": str(row.get("image_url") or "").strip(),
        # C3 — THE TITLE, CARRIED PRIVATELY SO THE A8 GATE CAN READ IT.
        #
        # `resolve_reference_cards` checks `category_matches(phrase, title)` and reads the title
        # off `card.get("title") or card.get("name")`. This dict had neither, so `title` was always
        # "", the `if title and ...` guard was always False, and A8 HAS NEVER EXECUTED ON A
        # REFERENCE CARD -- it runs only on the shop path, which does carry titles. A gate written
        # for two surfaces, live on one.
        #
        # Underscore-prefixed and stripped before the card leaves this module: the label stays her
        # phrase, for the reason the comment above gives. Restoring `title` as a public key would
        # put "Stan Ray Painter Pant" back on screen, which is the defect that comment prevented.
        "_title": str(row.get("title") or "").strip(),
    }
    if not card["item_name"] or not card["image_url"]:
        _log(Outcome.NO_IMAGE, phrase, extra=" reason=unrenderable")
        return None
    return card
