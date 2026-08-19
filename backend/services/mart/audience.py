"""ONE definition of the audience age gate, shared by the shop path and the mart feed.

R4 Pass A (Problem 8). The age hard-drop shipped in `recommend.py` as "Problem 8 R2, FIX 1" and
was reachable ONLY from the conversational shop path (`recommend_products`, called by
`controller/handlers/chat_handlers.shop_for_item` and `controller/mira_controller`). The MART FEED
runs through `harness/engine.py`, whose only audience removal is `_apply_gender_filter` — a
wrong-GENDER pattern with no age dimension at all. So a Timberland Pre-School Field Boot served
into an adult men's feed (CD board #31, Dev wk4) cleared every gate the feed has.

Two implementations, one path. This module is the promotion, following the precedent
`domains.LOW_CREDIBILITY_NAMES` already set ("the shared tier promoted from recommend.py so BOTH
the feed and the shop use ONE definition").

Kept dependency-free (stdlib only, no harness imports) so both `recommend.py` and
`harness/engine.py` can import it without a cycle — the same constraint `harness/identity.py`
documents for the identity normalizers.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# Whole-word age markers, matched only in their PLURAL/possessive kids-apparel forms. Two
# deliberate exclusions, carried over verbatim from the original `recommend._AGE_RE`:
#   - GENDER cross-terms (womens/ladies/mens) are absent — the engine's _apply_gender_filter
#     already drops wrong-gender items on the resolved query gender (word-bounded, floor-
#     backed) BEFORE products reach here, so duplicating them is dead work.
#   - The SINGULAR "boy"/"girl"/"kid" are absent on purpose: kids listings say "Boys"/"Girls"/
#     "Kids", while the singular is a false-positive trap — "Boy Smells", "Girlfriend
#     Collective", "kid leather". "baby" (baby blue) and "junior" (juniors = women's sizing)
#     are excluded for the same reason. boys/girls belong here because the engine's men's
#     gender pattern drops "girls" but never "boys".
#
# R4 Pass A (8b) adds the SIZE-BAND arm. The words above are how a listing describes its
# audience; the phrases below are how FOOTWEAR describes its size run, and none of them appeared
# in the original set. Measured against every product title in evals/ (722 distinct): the word arm
# matched 0, and the size-band arm matched the one leak the round opened on — "timberland
# pre-school field boot - black" (29 occurrences across the sim logs). The class actually in
# evidence is the class the original rule could not see.
#
# NO SIZE-CODE ARM. A fourth arm matching standalone uppercase TD / PS / GS was drafted, measured
# at zero collateral over the same 722 titles, and CUT: "PS Paul Smith" is Paul Smith's diffusion
# line, it word-bounds as standalone uppercase PS, and it is absent from the brand graph — so no
# graph-backed guard would rescue it either. The corpus simply contained no Paul Smith. Known cost
# of the cut, stated rather than discovered later: `Timberland TD 6" Premium Waterproof Boot` is
# NOT caught. Dropping a real adult label is the worse error.
# BABY IS CONDITIONAL, and the condition is what makes it safe to add. The word does two jobs in
# product titles: an infant sub-line ("Kith Baby Apollo Shirt", "Kith Baby Mercer 8 Pant") and an
# ADULT GARMENT STYLE ("Signature Logo Ribbed Baby Tee" — a fitted cropped tee, Sporty & Rich).
# Measured on the live index: 14 titles contain the word, 12 infant and 2 style. A bare `\bbaby\b`
# would drop the style ones, and dropping a real adult product is the worse error (the same
# reasoning that cut the size-code arm above).
#
# So the arm fires on `baby` EXCEPT when a garment noun follows it directly, which is exactly the
# shape of the style usage. Added because the reference-card path served a "Kith Baby Sunset Palm
# Graphic Tee" to an adult asking for streetwear, and this filter is the one that should have
# caught it — the shop path and the feed had the same hole.
AGE_RE = re.compile(
    r"\b(?:kids'?|children'?s?|toddlers?|infants?|youth|boys'?|girls'?"
    r"|newborns?|bab(?:y|ies)(?!\s+(?:tee|t-?shirt|top|doll))"
    r"|pre[-\s]?school|grade[-\s]?school|little kid|big kid)\b",
    re.I,
)


def is_age_class(title: Any) -> bool:
    """True if a product TITLE names a child/youth audience. Title-only by contract — see
    `drop_age_items` for why the source field is never consulted."""
    return bool(AGE_RE.search(str(title or "")))


def drop_age_items(products: list[Any], *, floor: int = 2, title_of: Any = None) -> list[Any]:
    """Drop kids/children's items by whole-word TITLE match. Keys off the title only (not the
    source) so a retailer named e.g. "Kids Foot Locker" doesn't nuke its adult listings.
    Never-empty guard: if the drop would leave fewer than `floor` products, keep the original
    set and log — a thin drop signals the match is noise, not a reason to starve narration.

    `title_of` extracts the title from one product; defaults to `.title` attribute access, which
    covers both `Product` dataclasses and the shop path's result objects.
    """
    get = title_of or (lambda p: getattr(p, "title", "") or "")
    keep = [p for p in products if not is_age_class(get(p))]
    if len(keep) == len(products):
        return products
    if len(keep) < floor:
        logger.info("[AUDIENCE] age-drop skipped (would leave %d < %d)", len(keep), floor)
        return products
    logger.info("[AUDIENCE] age-drop removed %d of %d", len(products) - len(keep), len(products))
    return keep
