"""Reading a shop correction: what the user is asserting, and what to reject.

THE DISTINCTION THIS MODULE EXISTS FOR (prod 2026-09-01). Two turns, eight seconds apart:

    USER: This isn't really streetwear anymore
    USER: I just want streetwear hoodies

Both were classified `suggest_improvements`, rerouted to `fashion_question` (`reason=no_frame`),
and answered with an essay about how the line between edgy and streetwear blurs — followed by a
re-pitch of the same $15 hoodie he had just turned down. He was not asking what streetwear is. He
was telling the retrieval it had missed.

The trap, and the reason this is its own module rather than a regex in the handler: in EVERY
observed correction shape — "that isn't X", "not really X", "I just want X", "only X", "more X" —
**X is the thing the user WANTS**. There is no rejected term anywhere in the utterance. The thing
to reject is an attribute of what came BACK (merino, travel, technical), which lives in
`last_shop_products`. An implementation that extracts X and feeds it to `mart_signals["away"]`
demotes exactly the brands he is asking for, via `engine._names_a_brand` — and it would read as
the aesthetic fix failing rather than as an inverted signal.

So: two shapes, two sources.

    reassert(X)  "that isn't streetwear" / "I just want streetwear"
                 toward: strengthen X
                 away:   derived from the RETURNED products' taste directions, minus X

    reject(X)    "nothing technical" / "I don't want merino"
                 toward: unchanged
                 away:   X

The same negation reading is what keeps `last_shop_aesthetic` honest: `detect_aesthetic` is a
plain alias regex, so it fires identically on "I want streetwear" and "I don't want streetwear".
A detect-and-replace rule would set the carried aesthetic from a rejection. `read_correction`
is the single place that difference is decided.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# NEGATION SCOPE
# ---------------------------------------------------------------------------
# Deliberately a SHORT window rather than sentence-wide. "I don't want technical stuff, just
# streetwear" carries both a negation and an assertion, and a sentence-wide scope would read the
# assertion as negated. The window is the few words immediately before the term.
_NEGATORS = (
    "isn't",
    "isnt",
    "is not",
    "aren't",
    "arent",
    "are not",
    "not",
    "no",
    "don't",
    "dont",
    "do not",
    "doesn't",
    "doesnt",
    "never",
    "nothing",
    "less",
    "away from",
    "sick of",
    "tired of",
    "hate",
    "dislike",
)
_NEGATION_WINDOW_WORDS = 4

# "that isn't X" / "this isn't really X" / "not X anymore" — the user is naming the target he
# believes the results MISSED. Structurally negated, semantically an assertion.
_MISS_RE = re.compile(
    r"\b(?:that|this|these|those|it|they|it's|its|thats|that's)\s+"
    r"(?:(?:is|are|was|were)\s*)?(?:n[o']?t|not)\b"
    r"|\bnot\s+(?:really\s+|quite\s+|very\s+|especially\s+)?\w+.{0,24}?\banymore\b"
    r"|\bthat'?s\s+not\b",
    re.IGNORECASE,
)

# "I just want X" / "only X" / "more X" / "strictly X" — a plain reassertion, no negation at all.
_ASSERT_RE = re.compile(
    r"\b(?:i\s+(?:just\s+|only\s+)?want|just\s+want|only\s+want|give\s+me\s+only"
    r"|only|strictly|purely|more)\b",
    re.IGNORECASE,
)

# "nothing technical" / "I don't want merino" / "no wool" — a genuine rejection, where the named
# term IS the thing to push away.
_REJECT_RE = re.compile(
    r"\b(?:nothing|none\s+of\s+the|no\s+more|i\s+(?:really\s+)?don'?t\s+want"
    r"|i\s+hate|i\s+dislike|stop\s+showing|get\s+rid\s+of|without\s+the)\b",
    re.IGNORECASE,
)


def _negated_at(text_low: str, term: str) -> bool:
    """Does a negator sit within a few words before `term` in `text_low`?"""
    idx = text_low.find(term.lower())
    if idx < 0:
        return False
    preceding = text_low[:idx].split()
    window = " ".join(preceding[-_NEGATION_WINDOW_WORDS:])
    return any(n in window for n in _NEGATORS)


def read_correction(utterance: str, term: str | None) -> str:
    """Classify a correction turn: ``"reassert"``, ``"reject"``, or ``""`` (not a correction).

    `term` is the aesthetic or attribute the utterance names, when one was detected — it is only
    consulted to place the negation window, never to decide the verdict on its own.

    ORDER MATTERS. `_REJECT_RE` is checked first because "I don't want technical" satisfies the
    negation test that `_MISS_RE` also keys on, and the two disagree about what to do with the
    named term. An explicit rejection frame is the stronger signal, so it wins.
    """
    if not utterance:
        return ""
    low = utterance.lower()

    if _REJECT_RE.search(low):
        return "reject"
    if _MISS_RE.search(low):
        # "that isn't streetwear" — structurally negated, but the named term is the TARGET.
        return "reassert"
    if _ASSERT_RE.search(low):
        # "I just want streetwear" — unless the term itself is negated ("I just want no wool"),
        # in which case the frame lies and the term is a rejection.
        if term and _negated_at(low, term):
            return "reject"
        return "reassert"
    return ""


def aesthetic_is_negated(utterance: str, aesthetic: str) -> bool:
    """Should `aesthetic`, detected in `utterance`, be REFUSED as the carried aesthetic?

    True when the mention is a rejection ("I don't want streetwear"). False for a reassertion,
    including the structurally-negated kind ("this isn't really streetwear") — that one names the
    aesthetic he wants and must KEEP the carried value, not clear it.

    This is the guard on `SessionState.last_shop_aesthetic`: without it, `detect_aesthetic`'s
    alias regex would happily set the carried aesthetic from the very utterance rejecting it.
    """
    if not utterance or not aesthetic:
        return False
    return read_correction(utterance, aesthetic) == "reject" and _negated_at(utterance.lower(), aesthetic)


def derive_away_terms(products: list[dict] | None, asserted: str | None) -> list[str]:
    """The taste directions to push AWAY, read off what came back — never off the utterance.

    On a `reassert`, the user has told us the RESULT SET was wrong without naming what was wrong
    with it. The evidence is in the products: their brands' taste directions are the lanes that
    actually got served. Everything the returned set carried, minus the lane he is asserting, is
    what he is pushing away.

    Returns [] when the products resolve to nothing (off-graph brands carry no taste direction),
    which is honest — an empty `away` does less than the copy promises, and the caller logs it
    rather than inventing a term.
    """
    if not products:
        return []
    keep = (asserted or "").strip().lower()
    seen: list[str] = []
    try:
        from services.mart.style_context import brand_taste_tags
    except Exception:
        # A correction must never die on an import. No tags means no `away`, which is the honest
        # answer rather than a guessed one.
        return []

    for p in products:
        brand = (p.get("brand") or "") if isinstance(p, dict) else ""
        if not brand:
            continue
        try:
            tags = brand_taste_tags(brand) or ()
        except Exception:
            # One unresolvable brand skips that brand, not the whole correction.
            continue
        for t in tags:
            t_low = str(t).strip().lower()
            if t_low and t_low != keep and t_low not in seen:
                seen.append(t_low)
    return seen


# ---------------------------------------------------------------------------
# THE BRAND GRAPH DOES NOT KNOW THE OPEN WEB
# ---------------------------------------------------------------------------
# `derive_away_terms` above reads taste directions off the brands that came back, which is the
# right signal and is empty in practice. Measured against the actual prod result set:
#
#     Unbound Merino     -> unknown to the graph
#     Duckworth          -> unknown
#     BYLT               -> unknown
#     Jordan Craig       -> unknown
#     Fashion Nova       -> unknown
#     Rockstar Original  -> unknown
#
# Every brand that shipped in the session this work came from. The graph carries ~156 curated
# houses; open-web retrieval returns whatever ranks, and the overlap is close to zero — which is
# also why `vouched=0` on every search in that log. So a brand-keyed rejection is dead code on
# exactly the path it was built for.
#
# The products do say something about themselves, though, in their titles: "Merino Compact Travel
# Hoodie", "Brushed Bamboo Hoodie", "Roamknit". Those words are precisely what made the results
# wrong for a streetwear ask. `recommend._matches_dislike` already does whole-token title matching
# (conservative — "tan" will not nuke "mountain"), and `dislikes` is already plumbed end to end,
# so the attribute half of a rejection travels down a pipe that exists and works.
#
# NARROW ON PURPOSE. A curated list of material/register words, not "every adjective in the title"
# — the failure mode of a general extractor here is dropping the user's own garment noun.
_LANE_ATTRIBUTES: frozenset[str] = frozenset(
    {
        # SPECIALITY fabrics — the ones that mark a garment as belonging to another lane.
        #
        # DELIBERATELY NOT "fleece", "polyester", "nylon" or "cotton". Those are what ordinary
        # hoodies are MADE OF: a brushed-fleece hoodie is the most streetwear thing on the shelf,
        # and rejecting the word would empty the very lane the user just asked for. The test is
        # not "is this a material" but "does naming it place the garment somewhere else".
        "merino",
        "bamboo",
        "cashmere",
        "gore-tex",
        "goretex",
        "polartec",
        "coolmax",
        # register words that place a garment in a lane
        "technical",
        "travel",
        "performance",
        "training",
        "hiking",
        "trekking",
        "tactical",
        "thermal",
        "base layer",
        "quarter zip",
        "golf",
        "corporate",
        "formal",
        "tailored",
        "business",
    }
)


def derive_away_attributes(products: list[dict] | None, asserted: str | None) -> list[str]:
    """Attribute words the returned titles carried, for the `dislikes` title filter.

    The companion to `derive_away_terms`: that one rejects LANES via the brand graph, this one
    rejects the concrete words that put these particular products in the wrong lane. Both are read
    off the results, never off the utterance — the same invariant, for the same reason.

    Skips anything inside the asserted aesthetic ("technical" would not be dropped on an ask for
    technical outerwear), so a correction can never filter out the thing being asked for.
    """
    if not products:
        return []
    keep = (asserted or "").strip().lower()
    found: list[str] = []
    for p in products:
        if not isinstance(p, dict):
            continue
        title = str(p.get("title") or "").lower()
        if not title:
            continue
        padded = " " + re.sub(r"[\s_/-]+", " ", title).strip() + " "
        for attr in _LANE_ATTRIBUTES:
            if attr in keep:
                continue
            if f" {attr} " in padded and attr not in found:
                found.append(attr)
    return found
