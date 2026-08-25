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

#: A rationale that asserts a COLLAR the garment does not have.
_COLLAR_RE = re.compile(r"\b(?:the\s+)?collar\b", re.I)


def _facts_for(name: str) -> dict[str, bool]:
    """What we know about the garment `name` denotes. `{}` when we know nothing."""
    if not isinstance(name, str) or not name:
        return {}
    low = name.casefold()
    # Longest key first so "overshirt" is not read as "shirt".
    for key in sorted(_FACTS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(key)}s?\b", low):
            return _FACTS[key]
    return {}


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
        if _BARE_NECK_RE.search(clause) and any(f.get("covers_neck") for f in known):
            out.append(clause.strip()[:160])
            continue
        # Only fires when NOTHING on the table has a collar. If he is wearing a
        # blazer over a tee, "the collar" is coherent and this must stay quiet.
        if _COLLAR_RE.search(clause) and all(f.get("has_collar") is False for f in known):
            out.append(clause.strip()[:160])
    return out[:6]
