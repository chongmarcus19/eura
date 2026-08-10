"""Shared color / tone vocabulary (extracted from looks_resolver, CD #233 item 2b).

The concrete-color FAMILY map (board #163) + the tone-family PHRASES (#173/#225) + the
`is_color_term` classifier that decides whether a free-text taste term is a COLOR/tone
signal — an axis ORTHOGONAL to the style lane (#173). Lifted out of `looks_resolver` into a
shared home now that there is a 2nd consumer (the Mart's color routing in `mart.py`) beyond
the look resolver, and before the #239 closet work adds a 3rd. No behavior change — the look
resolver and the Mart re-import these names from here.
"""

from __future__ import annotations

import re

# Wider color vocabulary for the POST-HOC match (board #163): a target color counts as
# present if ANY word in its family appears in the product's extensions/title. Lets a
# "brown" target match a "tan"/"rust"/"cognac" boot, a "cream" target match "ecru"/
# "oatmeal", etc. — the recall the strict single-token substring lacked. Targets not
# listed match only themselves. Extend from the grading loop.
COLOR_FAMILY: dict[str, list[str]] = {
    "brown": ["brown", "tan", "rust", "amber", "camel", "chocolate", "cognac", "walnut", "taupe", "mocha", "chestnut"],
    "cream": ["cream", "ecru", "ivory", "off-white", "off white", "oatmeal", "natural", "bone", "beige", "oat"],
    "tan": ["tan", "beige", "sand", "khaki", "camel", "stone", "taupe"],
    "beige": ["beige", "tan", "sand", "khaki", "stone", "oatmeal", "cream"],
    "grey": ["grey", "gray", "charcoal", "heather", "slate", "stone", "ash", "graphite"],
    "charcoal": ["charcoal", "grey", "gray", "graphite", "slate"],
    "navy": ["navy", "blue", "indigo", "midnight"],
    "blue": ["blue", "navy", "indigo", "denim"],
    "indigo": ["indigo", "blue", "denim", "navy"],
    "black": ["black", "onyx", "jet"],
    "white": ["white", "optic", "ivory"],
    "olive": ["olive", "green", "khaki", "fatigue", "sage", "army"],
    "green": ["green", "olive", "forest", "sage", "khaki"],
    "burgundy": ["burgundy", "maroon", "wine", "oxblood", "port"],
}


# Tone-family PHRASES the concrete-color COLOR_FAMILY doesn't carry. A color/tone signal is
# an ORTHOGONAL axis to a style lane (#173) — this small set complements COLOR_FAMILY, it is
# NOT a parallel color word-list (CD #225: reuse COLOR_FAMILY, don't duplicate it).
_TONE_FAMILIES: frozenset[str] = frozenset(
    {
        "earth tones",
        "earth tone",
        "earthy",
        "earthy tones",
        "jewel tones",
        "jewel tone",
        "pastels",
        "pastel",
        "neutrals",
        "neutral",
        "muted",
        "muted tones",
        "muted neutrals",
        "warm tones",
        "cool tones",
        "monochrome",
        "tonal",
    }
)
# All concrete color words, flattened from the #173 COLOR_FAMILY (keys + family members).
_COLOR_WORDS: frozenset[str] = frozenset({w for fam in COLOR_FAMILY.values() for w in fam} | set(COLOR_FAMILY))


def _names_a_garment(t: str) -> bool:
    """True when `t` names a garment, a material, or a graph category — i.e. it is a term ABOUT
    CLOTHES that may merely be wearing a color word, not a color signal.

    TWO VOCABULARIES, BOTH NEEDED, and the overlap is smaller than it looks. Measured over the
    R5 Pass B blast-radius set, `has_garment_noun` alone misses "cream knitwear" and "japanese
    raw denim" (neither `knitwear` nor `denim` is a head noun in GARMENT_NOUNS), while
    `canonical_category` alone misses "olive chore coat" and "camel overcoat" (neither `coat`
    nor `overcoat` is a graph category). The union covers all ten; either half alone leaves two
    of the ten still routed as color.

    Imported inside the function rather than at module scope. `color_vocab` is imported at
    module level by `looks_resolver` and the Mart, and it is the kind of small leaf module that
    should stay cheap to import; `garment_vocab` and `brand_graph_schema` are only needed on the
    branch where a color word was already found. Same treatment `_score_targets` and
    `resolve_brand` give their graph imports.
    """
    from services.fashion.brand_graph_schema import canonical_category
    from services.mart.garment_vocab import has_garment_noun

    if has_garment_noun(t):
        return True
    return any(canonical_category(tok) for tok in re.findall(r"[a-z]+", t))


def is_color_term(term: str) -> bool:
    """True when a free-text taste term is a COLOR / tone signal — an axis ORTHOGONAL to the
    style lane (#173), so the Mart routes it to the color channel (`color_palette`) instead of
    the style-preference bucket where it would dilute the lane. Reuses the #173 COLOR_FAMILY
    vocab for concrete colors ('navy', 'olive', 'camel'), plus the tone-family phrases above
    ('earth tones') that COLOR_FAMILY doesn't cover.

    R5 Pass B (P5-CODE, CD board id 3 §2). A COLOR WORD ANYWHERE USED TO BE ENOUGH, and that
    ANY-token rule silently ate the style lane. `denim` is a member of the `blue` and `indigo`
    families (it is a real color name), so "Japanese raw denim" tested True, `classify_directions`
    routed it to the color class, `color` is not in STYLE_CLASSES, and the term landed at
    `counted=False`. The user asked for a FABRIC, the system heard a COLOR, and the drop that
    followed replaced two selvedge jeans and an indigo chambray with a belt, a tee and a merino
    crew. Measured on the R4 validation arc (`evals/feed_report_run_r4val_probe1_rawdenim_*`,
    state line: `toward: Japanese raw denim → colour · 0 counted, NOT narrowed`).

    The blast radius was never really about denim: ANY multi-word term carrying a color token went
    the same way. Measured, 10 of 15 realistic toward terms — "navy blazers", "olive chore coat",
    "black leather boots", "cream knitwear", "camel overcoat", "white sneakers", "brown suede
    chelsea boots", "grey flannel trousers" — all left the style lane.

    So the test is now COLOR WORD PRESENT **AND** NOT A GARMENT TERM. Deliberately NOT solved by
    removing `denim` from the two color families (CD board id 3 §2b): that would fix the one
    observed term and leave the any-token mechanism intact for navy, olive, camel, cream and grey.
    The row is right; the matching was wrong.

    A BARE COLOR STILL ROUTES TO COLOR — navy, olive, camel, cream, charcoal, indigo, burgundy,
    pastels, earth tones, muted neutrals, "faded indigo", "off white", "deep burgundy", and the
    verbose look-palette phrases all still test True. The one bare term that changes channel is
    `denim` itself, because it names a fabric; a user who types "denim" means the cloth, not the
    shade (Marcus, CD board id 5 ruling A4).
    """
    t = (term or "").strip().lower()
    if not t:
        return False
    if t in _TONE_FAMILIES:
        return True
    if not any(tok in _COLOR_WORDS for tok in re.findall(r"[a-z]+", t)):
        return False
    return not _names_a_garment(t)
