"""What KIND of thing this turn is asking for — the aesthetic and the formality.

The reference-card lookup could match a garment family and a colour and nothing else, so it
answered "make me a streetwear outfit" with a Belstaff moto tee. Belstaff is `outdoor/classic/
heritage` in the brand graph; Stüssy and Kith are `streetwear`. Nothing carried the word
"streetwear" from the user's message to the shelf, so the pick was decided by a keyword collision
in a product title.

ONE STEERING VOCABULARY, TWO SOURCES. Everything here reduces to the brand graph's
`taste_directions` — the controlled vocabulary the graph, `aesthetic_vocab` and `brand_gate`
already share. The two things a turn can tell us both map onto it:

    STATED AESTHETIC   "make me a streetwear outfit"  -> {streetwear}
    IMPLIED FORMALITY  "what do I wear to a wedding"  -> {tailored, business-casual, classic, prep}

Keeping them in one vocabulary is the whole point of the module. A second scheme for occasions —
a `formality` column, a numeric dressiness score — would need its own data on every brand and
every product, and `local_products` has neither. Expressing occasion as taste tags means the
steering that already exists starts working for occasions too, with no new data.

WHY DETECTION IS NOT REIMPLEMENTED HERE. `aesthetic_vocab.detect_aesthetic` is the single source
of truth for aesthetic->tag mapping (its docstring says so, and `harness/brand_gate` imports the
same table). This module reads it. The only thing genuinely new is the occasion half.

SOFT, NEVER A FILTER. `StyleContext` is used to RANK candidate rows, not to exclude them. The
index is 21 brands; a hard filter on "streetwear" empties most categories, and no card at all is
a worse answer than an on-family off-lane one. See `reference_card._best_row`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Occasion -> taste_directions, in the brand graph's controlled vocabulary. Deliberately small and
# explicit: this is authored judgement about dress codes, not a model, and it should be readable
# and editable by whoever owns the fashion layer rather than buried in a scorer.
#
# The tags are what a brand LEANS toward, not a promise about any single product — a tailored
# brand still sells a tee. That is why this ranks rather than filters.
_FORMAL_TAGS = frozenset({"tailored", "business-casual", "classic", "prep", "minimalist"})

OCCASION_TAGS: dict[str, frozenset[str]] = {
    "formal": _FORMAL_TAGS,
    # CASUAL STEERS NOTHING, ON PURPOSE. The first cut mapped it to
    # {casual-default, streetwear, workwear, athletic, outdoor} and that made things WORSE: "dive
    # bar tonight" then matched Belstaff on `outdoor` and carded a moto tee — the exact miss this
    # module was built to fix, reintroduced from the other side.
    #
    # The reason is that casual is not a lane. Formal is a real constraint (a dress code rules
    # things out), but "dive bar" tells you nothing about streetwear vs workwear vs prep-casual —
    # it only tells you the formal constraint is absent. Asserting five tags for it invents a
    # taste the user never stated, which is the failure mode the whole module exists to avoid.
    #
    # The occasion is still RESOLVED and still on the context, because it is worth logging and a
    # later stage may have real use for it. It just contributes no tags.
    "casual": frozenset(),
}

# Surface forms that imply a dress code. Matched against the USER's words, which is where the
# occasion is actually stated — she paraphrases it, they name it.
_OCCASION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "formal",
        re.compile(
            r"\b(wedding|black[- ]tie|funeral|interview|gala|graduation|court|"
            r"board meeting|presentation|formal|ceremony|christening)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "casual",
        re.compile(
            r"\b(gym|workout|training|hik\w+|camping|beach|pool|dive bar|"
            r"errands|lounging|weekend|festival|skate|park)\b",
            re.IGNORECASE,
        ),
    ),
)


@dataclass(frozen=True)
class StyleContext:
    """The lane this turn is asking for. Empty when the turn says nothing about either."""

    aesthetic: str = ""
    """Canonical `aesthetic_vocab` key ("streetwear", "gorpcore", ...), or ""."""

    occasion: str = ""
    """"formal" | "casual" | "" — the dress code the user named, not one we inferred from taste."""

    taste_tags: frozenset[str] = field(default_factory=frozenset)
    """Brand-graph `taste_directions` to prefer. The union of both sources above."""

    @property
    def is_empty(self) -> bool:
        return not self.taste_tags


def resolve_style_context(user_text: str, response_text: str = "") -> StyleContext:
    """The aesthetic and dress code this turn is asking for.

    `user_text` is read FIRST and matters most: what the user asked for outranks a stored taste
    profile, which is the correction that prompted this module ("she should still return a
    streetwear outfit regardless" of whose account it is). `response_text` is a fallback for the
    aesthetic only — she often names the lane back ("that's a workwear silhouette") on a turn
    where the user only described an occasion.

    An aesthetic and an occasion can both be present ("streetwear for a wedding"); the tags union,
    and the ranker prefers a row matching either. Nothing here excludes anything.
    """
    from services.mart.aesthetic_vocab import AESTHETIC_VOCAB, detect_aesthetic

    aesthetic = detect_aesthetic(user_text or "") or detect_aesthetic(response_text or "")
    tags: set[str] = set()
    if aesthetic:
        tags |= set(AESTHETIC_VOCAB.get(aesthetic, {}).get("taste_tags") or ())

    occasion = ""
    for name, pattern in _OCCASION_PATTERNS:
        if pattern.search(user_text or ""):
            occasion = name
            tags |= OCCASION_TAGS[name]
            break

    return StyleContext(aesthetic=aesthetic, occasion=occasion, taste_tags=frozenset(tags))


def brand_taste_tags(brand: str) -> frozenset[str]:
    """A brand's `taste_directions`, or empty when the graph does not know it.

    Resolution goes through `BrandGraph.get_brand` — the resolver the rest of the system shares
    (slug, full name, authored aliases) — so this works whether the caller holds "Stüssy" or
    "stussy". Never raises: an unknown brand simply scores neutral.
    """
    try:
        from services.fashion.brand_graph import get_brand_graph

        record = get_brand_graph().get_brand(brand or "")
    except Exception:
        return frozenset()
    if not record:
        return frozenset()
    return frozenset(str(t).strip().lower() for t in (record.get("taste_directions") or []) if t)
