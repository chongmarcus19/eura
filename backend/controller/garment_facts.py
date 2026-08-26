"""J3 — a small table of things that are TRUE about garment categories.

WHY THIS IS NOT A GARMENT PROPERTY DATABASE, and the scoping answer the board asked
for. There is no structured garment-attribute data anywhere in the backend. Every hit
for `collar` / `neckline` / `placket` / `lapel` across `services/fashion/`,
`services/mart/` and `services/reasoner/` is prose in a prompt, a lane-vocab string,
or a search token — never a property assertion. `brand_graph_schema.CATEGORY_ALIASES`
maps `camp_collar_shirts -> shirts`, discarding exactly the subtype detail this needs.
`floors.py`'s `FloorSpec.required` is model-GENERATED free text.

So a general rationale validator is new data infrastructure, and it is not what this
round can carry. This is the narrow version: a handful of category-level facts, used
ONLY TO REJECT a rationale that contradicts one.

THE DEFECT IT EXISTS FOR. Run 9d99adfd T4, about a white oxford:

    "That neckline's also a bit bare; a thin chain would fill it without being loud."

A white oxford is a collared shirt. There is no bare neckline. The accessory
suggestion carried a rationale, which is what A11 asks for, and the rationale is
factually wrong about the garment on the table — which is MORE damaging than a
generic line, because it is confidently specific.

WHAT IT WILL NOT CATCH, stated rather than papered over. Run 713e7a1e: the user says
black tee + dark jeans is "too much contrast" (both are dark — the premise is
questionable), she accepts it and proposes olive chinos, which likely INCREASES
contrast. That is a TASTE error, not a property error. No table catches it, and
pretending otherwise would be the fourth formality-scale mistake in a new costume.
It belongs to X7, blinded human review.

SILENCE OVER INVENTION: where a property is unknown the rationale is dropped rather
than validated. An unknown garment produces no finding at all.
"""

from __future__ import annotations

import re

#: What a category IS, for the handful of properties a rationale actually asserts.
#: Keys are the `family` half of an `item_state` key (post-T1 canonicalisation), plus
#: the subtype where the subtype is what decides.
#:
#: `covers_neck` — does it close at or above the collarbone, so there is no exposed
#: neckline to "fill"? A collared shirt and a crewneck both do. A v-neck does not.
#: `has_collar`  — does it have a collar, so "the collar frames it" is coherent?
#:
#: DELIBERATELY TINY. Every row answers a question a live rationale actually asked.
#: Adding a property because it exists is how this becomes the property database the
#: docstring says it is not.
_FACTS: dict[str, dict[str, bool]] = {
    "shirt": {"covers_neck": True, "has_collar": True},
    "oxford": {"covers_neck": True, "has_collar": True},
    "polo": {"covers_neck": True, "has_collar": True},
    "henley": {"covers_neck": True, "has_collar": False},
    "flannel": {"covers_neck": True, "has_collar": True},
    "overshirt": {"covers_neck": True, "has_collar": True},
    "blazer": {"covers_neck": False, "has_collar": True},
    "jacket": {"covers_neck": False, "has_collar": True},
    "crewneck": {"covers_neck": True, "has_collar": False},
    "sweater": {"covers_neck": True, "has_collar": False},
    "knit": {"covers_neck": True, "has_collar": False},
    "turtleneck": {"covers_neck": True, "has_collar": False},
    "tee": {"covers_neck": True, "has_collar": False},
    "tank": {"covers_neck": False, "has_collar": False},
    "suit": {"covers_neck": False, "has_collar": True},
}

#: A rationale that asserts an EXPOSED neckline. "That neckline's a bit bare",
#: "opens up the neckline", "fills the gap at the neck".
_BARE_NECK_RE = re.compile(
    r"\b(?:neckline|neck)\b[^.!?]{0,40}\b(?:bare|empty|open|exposed|bit\s+much\s+skin)\b"
    r"|\b(?:fill|fills|filling)\s+(?:in\s+)?(?:it|that|the\s+(?:gap|space|neckline))\b",
    re.I,
)

#: A NECKLINE THAT NEEDS FINISHING IS A NECKLINE THAT IS BARE (post-calibration
#: defect 5, 2026-08-26). The fifth live instance of this claim in four rounds:
#:
#:     "A watch or a simple chain would finish the neckline."
#:
#: over a navy blazer, a white oxford, grey trousers and Chelseas. `_BARE_NECK_RE`
#: missed it because it looks for the ADJECTIVE — bare, empty, open, exposed — or for
#: "fill". This sentence asserts the same fact with a verb and no adjective at all,
#: which is why detection keeps sliding off: she picks the accessory first and writes
#: the rationale afterwards, so the wording mutates every time and only the CLAIM is
#: stable. Anchor on the claim.
#:
#: Saying an accessory would FINISH / COMPLETE / BREAK UP / SOFTEN a neckline asserts
#: that the neckline is currently unfinished, i.e. that there is exposed neck to work
#: with. On a collared shirt there is not.
#:
#: STILL NARROW. It requires the word `neck` or `neckline` in the same clause — "a
#: watch would finish it" is not a claim about the garment and is the prompt half's
#: problem, not this one. And a v-neck or scoop-neck still disarms it through
#: `_NECKLINE_OVERRIDE`, where the sentence is simply true.
_NECK_NEEDS_FINISHING_RE = re.compile(
    r"\b(?:finish|finishes|finishing|complete|completes|completing|break|breaks|breaking"
    r"|soften|softens|softening|dress|dresses|dressing)\b"
    r"(?:\s+(?:up|off|out))?"
    r"[^.!?]{0,30}\b(?:neckline|neck)\b",
    re.I,
)

#: "not an open collar", "don't leave it open", "keep the neckline clean" — the negation
#: of the claim `_BARE_NECK_RE` looks for, and therefore not the claim.
_NEGATED_NECK_RE = re.compile(
    r"\bnot\s+(?:an?\s+)?(?:open|bare|exposed)\b"
    r"|\b(?:don'?t|do\s+not|avoid)\s+(?:leav\w*|hav\w*|go\w*)?\s*(?:it\s+)?open\b"
    r"|\bclean\s+neck(?:line)?\b"
    r"|\bkeep\s+(?:it|the\s+neck(?:line)?|the\s+collar)\s+(?:closed|clean|up|buttoned)\b",
    re.I,
)

#: A rationale that asserts a COLLAR the garment does not have.
_COLLAR_RE = re.compile(r"\b(?:the\s+)?collar\b", re.I)


#: A NECKLINE NAMED ON THE GARMENT BEATS THE GARMENT'S DEFAULT (2026-08-25).
#:
#: NOT a row in `_FACTS`, and the first draft of this made it one — which does not work,
#: because the table is walked longest-key-first and the HEAD NOUN is usually the longer
#: word. "v-neck sweater" matched `sweater` (7) before `v-neck` (6) and came back
#: covers_neck=True, so "that neckline's a bit bare" produced a finding on a garment
#: where the sentence is TRUE. Adding the row moved the bug rather than fixing it.
#:
#: The right shape is precedence, not length: a neckline is a MODIFIER, and naming one
#: overrides whatever the category would have said. Checked before the walk for exactly
#: that reason. `_FACTS`' own docstring already asserted the fact ("A v-neck does not")
#: and had no way to act on it.
_NECKLINE_OVERRIDE = (
    (re.compile(r"\bv[\s-]?necks?\b", re.I), {"covers_neck": False, "has_collar": False}),
    (re.compile(r"\bscoop[\s-]?necks?\b", re.I), {"covers_neck": False, "has_collar": False}),
    (re.compile(r"\bopen[\s-]?necks?\b", re.I), {"covers_neck": False, "has_collar": False}),
)


def _facts_for(name: str) -> dict[str, bool]:
    """What we know about the garment `name` denotes. `{}` when we know nothing."""
    if not isinstance(name, str) or not name:
        return {}
    low = name.casefold()
    # A NAMED NECKLINE FIRST. See `_NECKLINE_OVERRIDE`: this cannot be expressed as a
    # table row, because the walk below is longest-key-first and the head noun wins.
    for pat, facts in _NECKLINE_OVERRIDE:
        if pat.search(low):
            return facts
    # Longest key first so "overshirt" is not read as "shirt".
    for key in sorted(_FACTS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(key)}s?\b", low):
            return _FACTS[key]
    return {}


# ---------------------------------------------------------------------------
# E1.3 — A MECHANICAL CLAIM STATED BACKWARDS (calibration round, 2026-08-25)
#
#     coach-rugged_casual-warm-9fd5d569 T4:
#     "The grey you have is too thin to layer well under the denim jacket anyway."
#
# A THIN HOODIE LAYERS MORE EASILY THAN A THICK ONE. That is not a matter of taste or of
# the garment table -- it is what "layer" means. Warmth may well be insufficient;
# layering COMPATIBILITY is the opposite of what she said.
#
# And the false rationale then justified a purchase he did not need, so this one sentence
# is E1 and E3 at once. Codex caught it; CD read the same run and did not.
#
# NOT A NEW PROPERTY ON `_FACTS`, and that is the scoping decision. Thinness is not a
# category fact -- an oxford can be light or heavy -- so a table row would be inventing
# the data this module's docstring says does not exist. What IS knowable without any data
# at all is the DIRECTION OF THE IMPLICATION: thin-therefore-hard-to-layer is wrong
# whatever the garment is.
#
# SILENCE OVER INVENTION HOLDS. This does not claim the garment is thin, or that it
# layers well. It says only that THIS sentence has the mechanics backwards.
# ---------------------------------------------------------------------------

#: "too thin to layer", "too light to layer under", "not thick enough to layer".
_THIN_BLOCKS_LAYERING_RE = re.compile(
    r"\b(?:too\s+(?:thin|light|lightweight|flimsy)|not\s+(?:thick|heavy|substantial)\s+enough)\b"
    r"[^.!?]{0,40}\bto\s+layer\b"
    r"|\b(?:thin|light|lightweight)\b[^.!?]{0,24}\b(?:won'?t|doesn'?t|does\s+not|can'?t)\s+layer\b",
    re.I,
)

#: The mirror image, and the same error: a thick piece is HARDER to layer under, not
#: easier.
_THICK_HELPS_LAYERING_RE = re.compile(
    r"\b(?:thick|heavy|heavyweight|chunky)\s+enough\s+to\s+layer\s+under\b",
    re.I,
)


#: WRONG FACTS ABOUT REPAIR (2026-08-26, board Goal 3 / CD's C4).
#:
#: "Worn elbows are replaceable, not repairable" shipped in the 20-run batch, and it is simply
#: incorrect: elbow patching on duck canvas is standard practice — it is one of the oldest
#: repairs there is, and Carhartt and Filson both sell garments designed to receive it.
#:
#: THIS IS A DIFFERENT CLASS FROM THE DURABILITY PROMISE and CD arbitrated the split: that one
#: is a wrong PREDICTION and lives in `coaching_keywords.has_durability_promise`; this is a
#: wrong FACT and belongs here, next to the layering mechanics, because it has the same shape —
#: no garment needed, wrong for every instance, checkable by anyone who knows clothes.
#:
#: Narrow by construction. The claim being caught is the DENIAL of a repair that exists, not
#: any sentence about repair: "that's not worth repairing" is a judgement about cost and is
#: hers to make, and "a blown-out crotch seam is past saving" is often true.
_UNREPAIRABLE_RE = re.compile(
    r"\b(?:elbows?|knees?|cuffs?|hems?|collars?|seams?|holes?|tears?|button)\b[^.!?]{0,60}"
    r"\b(?:not|aren'?t|isn'?t|can'?t\s+be|cannot\s+be)\s+(?:be\s+)?repair(?:ed|able)\b"
    r"|\breplaceable,?\s+not\s+repairable\b"
    r"|\b(?:can'?t|cannot|impossible\s+to)\s+(?:be\s+)?(?:patch(?:ed)?|darn(?:ed)?|reweav(?:e|ed)|mend(?:ed)?)\b"
    r"|\b(?:elbows?|knees?)\b[^.!?]{0,40}\breplace(?:d|ment)?,?\s+not\s+repair",
    re.I,
)


def contradicted_mechanics(response: str) -> list[str]:
    """Clauses whose physical reasoning runs backwards, or whose material fact is wrong.

    Takes NO garments: none of these is a claim about a particular piece, they are claims
    about what layering IS and what repair IS, and they are wrong for every piece.
    """
    if not isinstance(response, str) or not response:
        return []
    out: list[str] = []
    try:
        for clause in re.split(r"(?<=[.!?;])\s+", response):
            if (
                _THIN_BLOCKS_LAYERING_RE.search(clause)
                or _THICK_HELPS_LAYERING_RE.search(clause)
                or _UNREPAIRABLE_RE.search(clause)
            ):
                out.append(clause.strip()[:160])
    except Exception:
        return out[:6]
    return out[:6]


def contradicted_rationale(response: str, garments) -> list[str]:
    """Claims in `response` that contradict a KNOWN fact about `garments`.

    Returns the offending clauses, or `[]`. Never raises, and returns `[]` for every
    garment the table has no row for — silence over invention.

    `garments` is the set of pieces actually on the table this turn (accepted or
    proposed item-state names). The check is deliberately scoped to those: a rationale
    about the neckline is only wrong if the thing being discussed HAS no exposed
    neckline, and a session that also mentions a tank top somewhere is not evidence.
    """
    if not isinstance(response, str) or not response:
        return []
    known = [_facts_for(g) for g in (garments or []) if isinstance(g, str)]
    known = [f for f in known if f]
    if not known:
        return []
    out: list[str] = []
    for clause in re.split(r"(?<=[.!?;])\s+", response):
        # THE QUANTIFIER WAS THE BUG (2026-08-25). This read `all(...)`, so ONE garment
        # on the table that does not close at the neck disarmed the whole check — and a
        # blazer is such a garment, correctly. Run 0bb140be is a navy oxford, a navy
        # blazer and indigo denim: `_FACTS["blazer"]["covers_neck"]` is False, `all(...)`
        # was False, and "that neckline's a bit bare" shipped about a collared shirt.
        # The check was dead on every LAYERED outfit, which is most floor outfits, which
        # is most of what this round cares about.
        #
        # `any` is what the claim actually means. A neckline is bare only if NOTHING on
        # the table covers the neck — a tee under an open blazer still has no bare
        # neckline. The collar branch below asks the opposite question and is already
        # correctly universal, which is how the two came to share a shape they should
        # never have shared.
        #
        # This is a CORRECTION, not a widening. It was diagnosed before the table was
        # touched, and the table is unchanged.
        #
        # A NEGATED BARE-NECK CLAIM IS THE OPPOSITE CLAIM (2026-08-25). Found on the
        # final sweep, `directness` T3:
        #
        #     "Business dinner, you want a clean neckline, not an open collar."
        #
        # `_BARE_NECK_RE` matches "neckline" ... "open" straight across the negation, so
        # the sentence telling him to KEEP IT CLOSED read as a claim that it was open.
        # She was right and the gate failed her — the cry-wolf direction, and the more
        # expensive one: a gate that fires on correct output gets ignored.
        if _NEGATED_NECK_RE.search(clause):
            continue
        if (_BARE_NECK_RE.search(clause) or _NECK_NEEDS_FINISHING_RE.search(clause)) and any(
            f.get("covers_neck") for f in known
        ):
            out.append(clause.strip()[:160])
            continue
        # Only fires when NOTHING on the table has a collar. If he is wearing a
        # blazer over a tee, "the collar" is coherent and this must stay quiet.
        if _COLLAR_RE.search(clause) and all(f.get("has_collar") is False for f in known):
            out.append(clause.strip()[:160])
    return out[:6]


# ---------------------------------------------------------------------------
# J4 part 2 — A CLAIM ABOUT THE OUTFIT'S OWN PALETTE (2026-08-25)
#
# Part 1 was a quantifier: the bare-neckline check required `all()` garments to cover
# the neck, so one blazer disarmed it and it was dead on every layered outfit. That
# landed and was measured alone before this was written.
#
# This is the second half, and it is a different KIND of claim. Part 1 checks a
# rationale against a fact about a CATEGORY. This checks one against the outfit that is
# actually on the table:
#
#     Run 0bb140be, about a navy oxford, a navy blazer and indigo denim:
#     "you're not doubling up on blue tones at the top"
#
# Factually backwards. The outfit is explicitly tonal blue, top to bottom. That is worse
# than a generic line, because it is a confident specific about something the user can
# see for himself.
#
# THE FAMILY VOCABULARY IS IMPORTED, NOT RE-DERIVED. `services.fashion.color_vocab`
# already owns COLOR_FAMILY and already maps denim and indigo into blue — asserted in
# tests/test_mart_r5_pass_b.py. That module's own note carries the ruling this follows
# ("CD #225: reuse COLOR_FAMILY, don't duplicate it"). The separate list in
# `services.mart.garment_vocab` is for product-title matching and is a different job.
#
# SILENCE OVER INVENTION, unchanged. A garment whose colour we do not know contributes
# nothing, and an outfit whose colours are entirely unknown produces no finding at all.
# ---------------------------------------------------------------------------

#: Claims that the outfit does NOT repeat a colour — "not doubling up", "breaks it up",
#: "keeps them apart". Wrong when the outfit does repeat one.
_NO_REPEAT_RE = re.compile(
    r"\b(?:not\s+doubl(?:ing|e)\s+up|no\s+doubl(?:ing|e)\s+up|avoids?\s+doubling"
    r"|breaks?\s+(?:it|them|that|the\s+\w+)\s+up|keeps?\s+(?:them|those)\s+apart"
    r"|stops?\s+it\s+(?:from\s+)?(?:going|reading)\s+\w+-?on-?\w+"
    r"|isn'?t\s+(?:too\s+)?matchy|not\s+matchy)\b",
    re.I,
)

#: Claims that the outfit DOES repeat one — "tonal", "all one colour", "blue on blue".
#: Wrong when it does not.
_REPEAT_CLAIM_RE = re.compile(
    r"\b(?:tonal|ton(?:e)?-on-ton(?:e)?|monochrome"
    r"|(\w+)\s+on\s+\1\b"
    r"|all\s+(?:one|the\s+same)\s+colou?r)\b",
    re.I,
)


def _families(garments) -> list[str]:
    """The colour family of each garment whose colour we recognise, in order.

    Deliberately positional-free: what matters is how many DISTINCT garments land in one
    family, not where they sit. A claim about doubling up is a claim about the set.
    """
    from services.fashion.color_vocab import COLOR_FAMILY

    #: Reverse index, built here rather than cached, because this runs once per turn on
    #: a fifteen-key dict and a module-level cache is a staleness surface for nothing.
    member_to_family: dict[str, str] = {}
    for family, members in COLOR_FAMILY.items():
        for word in members:
            member_to_family.setdefault(word, family)

    out: list[str] = []
    for name in garments or []:
        if not isinstance(name, str):
            continue
        low = name.casefold()
        for word, family in member_to_family.items():
            if re.search(rf"\b{re.escape(word)}s?\b", low):
                out.append(family)
                break
    return out


def _repeats_a_colour(garments) -> bool | None:
    """Does the assembled outfit put two garments in one colour family?

    `None` when fewer than two garments carry a colour we recognise — that is not "no",
    it is "we cannot say", and the caller must treat the two differently or this becomes
    a generator of confident nonsense in the opposite direction.
    """
    families = _families(garments)
    if len(families) < 2:
        return None
    return len(set(families)) < len(families)


def contradicted_palette(response: str, garments) -> list[str]:
    """Claims in `response` that contradict the assembled outfit's own palette.

    Returns the offending clauses, or `[]`. Never raises.
    """
    if not isinstance(response, str) or not response:
        return []
    try:
        repeats = _repeats_a_colour(garments)
        if repeats is None:
            return []
        out: list[str] = []
        for clause in re.split(r"(?<=[.!?;])\s+", response):
            if repeats and _NO_REPEAT_RE.search(clause):
                out.append(clause.strip()[:160])
            elif not repeats and _REPEAT_CLAIM_RE.search(clause):
                out.append(clause.strip()[:160])
        return out[:6]
    except Exception:
        return []
