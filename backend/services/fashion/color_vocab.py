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


def is_color_term(term: str) -> bool:
    """True when a free-text taste term is a COLOR / tone signal — an axis ORTHOGONAL to the
    style lane (#173), so the Mart routes it to the color channel (`color_palette`) instead of
    the style-preference bucket where it would dilute the lane. Reuses the #173 COLOR_FAMILY
    vocab for concrete colors ('navy', 'olive', 'camel'), plus the tone-family phrases above
    ('earth tones') that COLOR_FAMILY doesn't cover."""
    t = (term or "").strip().lower()
    if not t:
        return False
    if t in _TONE_FAMILIES:
        return True
    return any(tok in _COLOR_WORDS for tok in re.findall(r"[a-z]+", t))
