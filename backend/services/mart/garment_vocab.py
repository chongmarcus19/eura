"""Garment-noun + color vocabulary shared across the conversational shop pipeline.

Lives in the services layer so BOTH the controller-side query cleaner
(`controller/handlers/chat_handlers._clean_shop_query`) and the services-side dedup
(`services/mart/recommend._dedup`) can use it. The controller imports from services
(the allowed dependency direction — the handler already imports `recommend_products`
from here); services must never import the controller, which is why this does not
live next to the classifier regex it mirrors.

The noun list mirrors the classifier's shop-intent garment vocabulary
(`controller/intent_classifier.py` regex pattern 4). Matching is word-level on a
lowercased string with a crude trailing-`s` plural strip, so "boots" hits "boot".
"""

from __future__ import annotations

import re

# Singular base forms (plus the plural-only nouns jeans/chinos/trousers/shorts).
GARMENT_NOUNS: frozenset[str] = frozenset(
    {
        "jacket",
        "coat",
        "shirt",
        "tee",
        "t-shirt",
        "tshirt",
        "sweater",
        "sweatshirt",
        "hoodie",
        "crewneck",
        "knit",
        "jeans",
        "pant",
        "pants",
        "trousers",
        "chinos",
        "shorts",
        "boot",
        "shoe",
        "sneaker",
        "trainer",
        "loafer",
        "sandal",
        "belt",
        "watch",
        "bag",
        "scarf",
        "hat",
        "cap",
        "beanie",
        "blazer",
        "suit",
        "overshirt",
        "cardigan",
        "polo",
        "henley",
        "vest",
        "parka",
        "trench",
        "chelsea",
        "derby",
        "oxford",
    }
)

# Common apparel colors — used only to keep distinct colorways from collapsing in
# dedup. Not exhaustive; a miss just means two colorways might group (acceptable).
COLOR_WORDS: tuple[str, ...] = (
    "black",
    "white",
    "navy",
    "blue",
    "grey",
    "gray",
    "green",
    "olive",
    "brown",
    "tan",
    "beige",
    "cream",
    "khaki",
    "charcoal",
    "burgundy",
    "maroon",
    "red",
    "orange",
    "yellow",
    "pink",
    "purple",
    "rust",
    "camel",
    "stone",
    "sand",
    "ecru",
    "indigo",
)

_TOKEN_RE = re.compile(r"[a-z][a-z\-]*")


def _norm(tok: str) -> str:
    """Lowercase a token and strip a trailing plural 's' for noun matching."""
    return tok[:-1] if tok.endswith("s") and tok[:-1] in GARMENT_NOUNS else tok


def first_garment_noun(text: str) -> str:
    """First garment noun in `text` (singular base form), or '' if none."""
    if not text:
        return ""
    for tok in _TOKEN_RE.findall(text.lower()):
        if tok in GARMENT_NOUNS:
            return _norm(tok)
        base = tok[:-1] if tok.endswith("s") else tok
        if base in GARMENT_NOUNS:
            return base
    return ""


def has_garment_noun(text: str) -> bool:
    """True if `text` contains any garment noun."""
    return first_garment_noun(text) != ""


def detected_color(text: str) -> str:
    """First apparel color word in `text`, or '' if none."""
    if not text:
        return ""
    low = text.lower()
    for c in COLOR_WORDS:
        if re.search(rf"\b{c}\b", low):
            return c
    return ""
