"""Aesthetic → product-vocabulary translation for the conversational shop pipeline (board R4 P3).

Problem this solves: a user asks for a "gorpcore jacket" and the gpt-4o-mini item extraction
paraphrases it into workwear vocabulary ("rugged utility jacket"), which pulls the wrong shelf
(Filson/Carhartt) instead of technical outdoor performance wear (Arc'teryx/Salomon/Patagonia).
No stage between extraction and SerpAPI ever translates the aesthetic into product terms.

This module is the deterministic translator. `apply_aesthetic_vocab` is called in the shop handler
(controller/handlers/chat_handlers._handle_shop_for_item) AFTER the query is finalized and BEFORE
the search fires — the raw utterance is the only place the aesthetic word still survives (the
classifier has usually collapsed it out of the extracted `item`).

Lives in the services layer (mirrors garment_vocab.py): pure data + pure functions, NO controller
imports, so both the controller handler and the mart engine can use it. The `taste_tags` here are
the SINGLE SOURCE OF TRUTH for the aesthetic→brand-graph-tag mapping — services/mart/harness/
brand_gate.py imports them to steer brand selection, so the shelf (query terms) and the brands
(taste tags) never drift apart.

DIVISION OF LABOR (board R4 P3): this file's *mechanism* (detect + rewrite, single-term selection)
is the engineering deliverable. The *vocabulary content* below is starter seed — Marcus owns and
refines `product_terms` / `by_garment` wording without touching handler code. `taste_tags` values
MUST stay within the brand graph's controlled vocabulary (see TASTE_DIRECTIONS in
services/fashion/brand_graph_schema.py): casual-default, classic, minimalist, streetwear,
fashion-forward, workwear, prep, creative, outdoor, athletic.
"""

from __future__ import annotations

import re

from services.mart.garment_vocab import COLOR_MODIFIERS, first_garment_noun

# Schema per entry:
#   aliases       - surface forms to detect in the utterance (canonical key is implicitly included).
#   product_terms - ordered list; the query builder uses ONLY product_terms[0] as the general term.
#                   The rest are authoring alternates, NEVER concatenated into the query (stacking
#                   over-constrains SerpAPI and returns near-zero results — board review #2).
#   by_garment    - garment-noun (singular base, matching first_garment_noun) to a COMPLETE replacement
#                   phrase that already includes the garment ("technical shell jacket"). Preferred over
#                   the general term when the query's garment noun has an entry, so garment-specific
#                   vocab wins ("gorpcore sneakers" -> "trail running shoe", not "technical shell sneaker").
#   taste_tags    - brand-graph taste_direction tags (controlled vocab) for brand steering.
AESTHETIC_VOCAB: dict[str, dict] = {
    "gorpcore": {
        # Voice transcription commonly turns "gorpcore" into the phonetically plausible
        # "gorp corps". Keep these exact, observed forms narrowly scoped here rather than
        # applying a fuzzy replacement to every shopping query.
        "aliases": ("gorpcore", "gorp core", "gorp-core", "gorp corps", "gorp corpse"),
        "product_terms": ["technical shell", "gore-tex", "waterproof performance"],
        "by_garment": {
            "jacket": "technical shell jacket",
            "vest": "technical puffer vest",
            "sneaker": "trail running shoe",
            "shoe": "trail running shoe",
            "boot": "hiking boot",
            "pant": "technical hiking pant",
            "pants": "technical hiking pant",
        },
        "taste_tags": {"outdoor"},
    },
    "old money": {
        "aliases": ("old money", "old-money"),
        # Round 2 (L7): "heritage" is WORKWEAR vocabulary to retrieval. Prod 2026-09-10, "old money
        # tops" -> "heritage prep tailored top" -> flannels and western shirts, and she rejected
        # her own results. The general term leads with prep, and the common generic garments
        # ("top", "shirt", "pants") get the garments old money actually means.
        "product_terms": ["classic preppy", "ivy league classic"],
        "by_garment": {
            "polo": "pima cotton polo",
            "sweater": "cable knit sweater",
            "blazer": "navy hopsack blazer",
            "chinos": "pleated wool trousers",
            "top": "fine knit polo",
            "shirt": "oxford cloth button-down shirt",
            "pant": "pleated wool trousers",
            "trousers": "pleated wool trousers",
            "loafer": "suede penny loafer",
            "shoe": "suede penny loafer",
        },
        "taste_tags": {"prep", "classic"},
    },
    "quiet luxury": {
        "aliases": ("quiet luxury", "stealth wealth", "quiet-luxury"),
        "product_terms": ["minimalist premium", "unbranded luxury"],
        "by_garment": {
            "sweater": "fine gauge merino sweater",
            "coat": "unstructured cashmere overcoat",
            "trousers": "tailored wool trousers",
        },
        "taste_tags": {"minimalist", "classic"},
    },
    "dark academia": {
        "aliases": ("dark academia", "dark-academia"),
        "product_terms": ["tweed academic", "vintage scholarly"],
        "by_garment": {
            "blazer": "herringbone tweed blazer",
            "cardigan": "elbow patch cardigan",
            "coat": "wool topcoat",
        },
        "taste_tags": {"classic", "prep"},
    },
    "streetwear": {
        "aliases": ("streetwear", "street wear"),
        "product_terms": ["streetwear", "oversized street"],
        "by_garment": {
            "hoodie": "heavyweight boxy hoodie",
            "tee": "oversized graphic tee",
            "pant": "relaxed cargo pant",
        },
        "taste_tags": {"streetwear"},
    },
    "workwear": {
        "aliases": ("workwear", "heritage workwear", "americana"),
        "product_terms": ["heritage workwear", "rugged utility"],
        "by_garment": {
            "jacket": "waxed chore jacket",
            "overshirt": "heavyweight canvas overshirt",
            "pant": "duck canvas work pant",
        },
        "taste_tags": {"workwear"},
    },
    "minimalist": {
        "aliases": ("minimalist", "minimalism", "minimal"),
        "product_terms": ["minimalist clean", "unstructured minimal"],
        "by_garment": {
            "sweater": "clean crewneck knit",
            "trousers": "tapered minimalist trousers",
        },
        "taste_tags": {"minimalist"},
    },
}

# Longest aliases first so "old money" wins over any shorter substring, and multi-word forms match
# before single words. Built once at import.
_ALIAS_TO_KEY: list[tuple[re.Pattern[str], str]] = sorted(
    (
        (re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE), key)
        for key, entry in AESTHETIC_VOCAB.items()
        for alias in (entry.get("aliases") or (key,))
    ),
    key=lambda pair: -len(pair[0].pattern),
)


def detect_aesthetic(utterance: str) -> str:
    """Return the canonical aesthetic key named in `utterance` (e.g. "gorpcore"), or "" if none.
    Longest alias wins so "old money" is not shadowed by a shorter token."""
    if not utterance:
        return ""
    for pattern, key in _ALIAS_TO_KEY:
        if pattern.search(utterance):
            return key
    return ""


def apply_aesthetic_vocab(query: str, utterance: str) -> str:
    """Rewrite `query` into product vocabulary when `utterance` names an aesthetic, else return
    `query` unchanged (board R4 P3).

    SINGLE-TERM SELECTION (board review #2 — never stack the product_terms list):
      - if the query's garment noun has a `by_garment` entry, use that complete phrase;
      - else use `product_terms[0]` as the sole style term, joined to the query's garment noun;
      - if the entry is empty/misauthored or no garment noun is present, no-op (never blank the query).

    A user color the extraction kept ("navy gorpcore jacket") is preserved — the aesthetic swaps the
    STYLE, not the color. The user's garment always survives; the aesthetic only replaces the
    (often mis-paraphrased) descriptive terms.
    """
    aesthetic = detect_aesthetic(utterance)
    if not aesthetic:
        return query
    entry = AESTHETIC_VOCAB.get(aesthetic) or {}
    noun = first_garment_noun(query)
    by_garment = entry.get("by_garment") or {}

    if noun and noun in by_garment:
        rewritten = by_garment[noun]
    else:
        term = (entry.get("product_terms") or [""])[0]
        rewritten = f"{term} {noun}".strip() if noun else term

    if not rewritten:
        return query  # empty/misauthored entry — leave the original query intact

    # Preserve a user-stated color the aesthetic phrase doesn't already carry.
    low_rewritten = rewritten.lower()
    kept_colors = [w for w in query.split() if w.lower() in COLOR_MODIFIERS and w.lower() not in low_rewritten]
    return " ".join([*kept_colors, rewritten]) if kept_colors else rewritten


def strip_aesthetic(utterance: str, key: str) -> str:
    """Remove every surface form of aesthetic `key` from `utterance`.

    Exists because `detect_aesthetic` picks by LONGEST ALIAS, not by position: handed
    "workwear I don't want streetwear" it returns `streetwear`, because that alias is longer and
    is tested first. A caller that concatenates a carried aesthetic onto a raw utterance therefore
    cannot assume the carried one wins — and if the utterance is REJECTING an aesthetic, the
    rejected one is exactly what gets applied.

    So the caller strips the rejected word before handing the string over, rather than hoping the
    alias table's ordering happens to favour it. Nothing else about the utterance changes: a
    colour or garment stated in the same breath still survives to the query builder.
    """
    entry = AESTHETIC_VOCAB.get(key) or {}
    for alias in entry.get("aliases") or (key,):
        utterance = re.sub(rf"\b{re.escape(alias)}\b", " ", utterance, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", utterance).strip()
