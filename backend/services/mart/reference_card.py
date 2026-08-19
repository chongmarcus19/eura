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

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# Exactly the fields a reference card renders. Frontend mirror: `ReferenceCard` in
# frontend/src/services/api/types.ts — keep the two in step.
#
# NO price, NO source, NO source_type. See the module docstring: the omission is the contract.
REFERENCE_CARD_FIELDS: tuple[str, ...] = (
    "item_name",
    "image_url",
    "product_url",
    "brand",
)

# How many of the user's own recent turns count as "just said" for the novelty test. Five is
# what SessionState.add_to_history keeps, so 3 is a real window rather than the whole session:
# a garment the user named six turns ago is fair to re-introduce as a recommendation.
NOVELTY_WINDOW_TURNS = 3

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
    r"|that'?s the (?:base|combo|move))\b",
    re.IGNORECASE,
)

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z\-']*")

# Sentence split that KEEPS the terminator, so the interrogative test can read it. Em-dash is
# deliberately not a boundary — "One thing to finish it — you wearing a watch tonight?" is one
# question, and splitting on the dash would hand the test a terminator-less first half.
_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]?")


class Outcome:
    """Why this call did or did not produce a card. The values are log tokens — grep-stable,
    so the hit rate can be read off Railway without a parser."""

    FLAG_OFF = "flag_off"
    NO_GARMENT = "no_garment"
    INTERROGATIVE = "interrogative"
    RECAP = "recap"
    NOT_NOVEL = "not_novel"
    INDEX_MISS = "index_miss"
    NO_IMAGE = "no_image"
    CARDED = "carded"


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


# Words that end a modifier run to the left of the head noun. Articles, prepositions,
# possessives and the verbs she recommends with — everything that is not part of the garment's
# name. Kept small on purpose: anything not here is treated as a modifier, which is the right
# default ("camp", "collar", "heavyweight", "cropped" will never all be enumerable).
_MODIFIER_STOP = frozenset(
    {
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
    }
)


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
    while idx + 1 < len(toks) and _is_garment(toks[idx + 1]):
        idx += 1

    # Modifiers: up to two adjacent words to the left that are not sentence furniture.
    #
    # THE WALK STOPS AT A SENTENCE BOUNDARY. `toks` is flat across the whole reply, so without
    # this the left-walk reads back through a full stop and builds a garment she never named:
    # "Try a heavyweight knit. Chinos work too." came out as "heavyweight knit chinos". Same
    # class of error as the preposition case below — adjacency in a token list is not adjacency
    # in a sentence.
    mods: list[str] = []
    j = idx - 1
    while j >= 0 and len(mods) < 2 and toks[j].lower() not in _MODIFIER_STOP:
        if any(ch in ".!?" for ch in text[spans[j].end() : spans[j + 1].start()]):
            break
        mods.insert(0, toks[j].lower())
        j -= 1

    return " ".join([*mods, toks[idx].lower()])


def _best_row(rows: list[dict], phrase: str) -> dict | None:
    """The row that best MATCHES what she named, preferring one whose title carries her modifiers.

    `query_local_products` filters on `canonical_category` — the coarse family — so "camp collar
    shirt" and "shirt" select the same pool, and taking rows[0] cards whichever shirt sorts first.
    For a comprehension aid that is the whole ballgame: a user asking what a camp collar shirt
    looks like, shown a work shirt, has been actively misinformed, which is worse than being shown
    nothing. So score on title overlap with the phrase's DISTINGUISHING tokens (everything except
    the head noun) and prefer the best; ties and total misses fall back to the first usable row,
    which is still the right family.
    """
    usable = [r for r in rows if isinstance(r, dict) and (r.get("image_url") or "").strip()]
    if not usable:
        return None
    tokens = [t.lower() for t in _WORD_RE.findall(phrase)][:-1]  # drop the head noun
    if not tokens:
        return usable[0]
    return max(
        usable,
        key=lambda r: sum(1 for t in tokens if t in (r.get("title") or "").lower()),
    )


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


def _log(outcome: str, phrase: str, extra: str = "") -> None:
    logger.info("[REFCARD] outcome=%s phrase=%r%s", outcome, (phrase or "")[:60], extra)


async def resolve_reference_card(
    phrase: str,
    response_text: str,
    user_text: str,
    *,
    gender: str = "men",
) -> dict | None:
    """A reference card for `phrase`, or None. Never raises.

    `phrase` comes from `_extract_offered_garment` (which already guarantees a GARMENT_NOUNS
    hit and already skips ownership-cued nouns like "your navy knit"); `user_text` is
    `recent_user_text(...)`; `gender` is the account lane.

    Every return path logs its outcome — see the module docstring. The caller treats a None as
    "no card" and nothing else: a card must never cost the answer.
    """
    import utils.config as cfg

    if not getattr(cfg, "EURA_VISUAL_CARDS_ENABLED", False):
        _log(Outcome.FLAG_OFF, phrase)
        return None
    if not phrase:
        _log(Outcome.NO_GARMENT, phrase)
        return None
    # REFINE FIRST, then gate. The gate must judge the garment we are actually going to show,
    # and refinement CAN change which noun that is — `_SWAP_RE` is the whole point of it.
    # Gating on the pre-refinement noun let "Swap the sneakers for a loafer" pass novelty on
    # "sneakers" and then card a loafer the user had just said he owns, and symmetrically it
    # rejected legitimate cards when the replaced piece was the one he had named.
    phrase = refine_phrase(phrase, response_text)
    # Order matters only for the telemetry, not the result: interrogative before recap before
    # novelty, cheapest and most specific first, so the counter names the REAL reason rather
    # than whichever gate happened to run first.
    if _is_interrogative(response_text, phrase):
        _log(Outcome.INTERROGATIVE, phrase)
        return None
    if _is_recap(response_text, phrase):
        _log(Outcome.RECAP, phrase)
        return None
    if not _is_novel(phrase, user_text):
        _log(Outcome.NOT_NOVEL, phrase)
        return None

    try:
        import asyncio

        from services.shopify.query import query_local_products

        # query_local_products is a blocking pooled-connection read. Off the event loop, so a
        # slow pool checkout on the coaching path can never stall the turn it decorates.
        def _query(tokens: list[str] | None) -> list[dict]:
            return query_local_products(
                _spec_for(phrase),
                gender=gender,
                max_price=None,  # no price is shown, so nothing to keep honest against a budget
                # Wider than the one row we show: `_best_row` picks on title match rather than on
                # order, so a bigger pool is what gives it something to choose between.
                limit=40,
                title_tokens=tokens,
            )

        # TWO PASSES, narrow then wide. The first asks for the SUBTYPE she named ("camp collar"),
        # which the category predicate alone cannot express; the second drops it. An over-specific
        # subtype must degrade to the right family rather than to silence — she said "camp collar
        # shirt" and a plain shirt still illustrates most of what she meant, where no card at all
        # illustrates none of it. The second query only runs when the first finds nothing.
        modifiers = [t for t in _WORD_RE.findall(phrase)][:-1]
        rows = await asyncio.to_thread(_query, modifiers or None)
        if not rows and modifiers:
            rows = await asyncio.to_thread(_query, None)
    except Exception as e:
        # The query is already fail-safe ([] on any error); this is the belt for its braces,
        # covering the import and the spec build too.
        logger.warning("[REFCARD] lookup failed (no card): %s", e)
        return None

    if not rows:
        _log(Outcome.INDEX_MISS, phrase)
        return None

    row = _best_row(rows, phrase)
    if row is None:
        # Rows existed but none had an image. A card with no picture is worse than no card —
        # the picture IS the card. Counted separately from index_miss because the fix is
        # different (a sync/normalization gap, not a supply gap).
        _log(Outcome.NO_IMAGE, phrase, extra=f" rows={len(rows)}")
        return None

    card = {
        # The merchant title, not the extracted phrase: "Camp Collar Shirt in Sea Salt" tells
        # the user what he is looking at. `row_to_feed_dict` has already run `display_title`'s
        # sibling cleanup at normalization time.
        "item_name": str(row.get("title") or "").strip(),
        "image_url": str(row.get("image_url") or "").strip(),
        "product_url": str(row.get("product_url") or "").strip(),
        "brand": str(row.get("brand") or "").strip(),
    }
    if not card["item_name"]:
        _log(Outcome.NO_IMAGE, phrase, extra=" reason=titleless")
        return None
    _log(Outcome.CARDED, phrase, extra=f" brand={card['brand']!r}")
    return card
