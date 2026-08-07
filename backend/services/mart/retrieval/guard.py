"""Silhouette guard — the BACKSTOP behind the taxonomy filter.

DEMOTED, DELIBERATELY. Before the taxonomy filter existed this guard was load-bearing: it
dropped 27% of everything Catalog returned under GID gating, and a hand-calibrated compat map
carrying that much weight was the single largest risk in the build. `filters.categories` moved
the fix to the API, where Shopify's own product categorisation does the work. What remains for
the guard is what the taxonomy filter CANNOT cover:

  * a need category with no taxonomy mapping (dress_shoes, loafers — no Oxfords node exists)
  * a merchant who mis-categorised their own product
  * the hard-wrong class: womenswear silhouettes that must never be stamped as a men's need

CALIBRATION DISCIPLINE — the false-flag direction is the dangerous one.
A missed substitution shows a slightly-off product. A FALSE flag silently deletes a good one,
and nothing downstream can tell it apart from a brand having no stock. So the map stays tight
and every loosening carries its own test row.

The correction that proves the point: `knitwear` accepts `shirt`, because canonical_garment
reads "Men's Cotton Knit Polo Shirt" head-final as `shirt` — and that product IS knitwear.
That single omission produced 10 false flags in a 10-query sample.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

STAMPED = "stamped"
STAMPED_CONFIRMED = "stamped_confirmed"
FLAG_SILHOUETTE = "flag_silhouette"
FLAG_HARD_WRONG = "flag_hard_wrong"

# Need category -> canonical garment nouns that are genuinely the SAME ask.
#
# Each entry answers one question: "if canonical_garment resolves a title to THIS noun, is the
# product still what the need asked for?" Footwear is strict on purpose — a boat shoe returned
# for a chelsea boot query is the exact substitution being measured, so `shoe` is NOT accepted
# under `boots` even though it is the parent term.
_COMPATIBLE: dict[str, set[str]] = {
    # Knits: `shirt` is admitted because a knit polo's head noun IS "shirt". Omitting it cost
    # 10 false flags in a 10-query sample — the measured false-positive that calibrated this map.
    "knitwear": {"sweater", "knit", "cardigan", "turtleneck", "mockneck", "crewneck", "polo", "shirt"},
    "sweaters": {"sweater", "knit", "cardigan", "turtleneck", "mockneck", "crewneck"},
    "sweatshirts": {"sweatshirt", "hoodie", "crewneck", "knit", "sweater"},
    "hoodies": {"hoodie", "sweatshirt"},
    # Tops: tee and polo are shirt-family and routinely head-noun to `shirt`.
    "shirts": {"shirt", "overshirt", "polo", "henley", "tee"},
    "oxford_shirts": {"shirt", "overshirt", "polo", "henley"},
    "western_shirts": {"shirt", "overshirt"},
    "linen": {"shirt", "overshirt", "tee"},
    "tees": {"tee", "shirt", "tank"},
    "polos": {"polo", "shirt", "tee"},
    "basics": {"tee", "shirt", "polo", "knit", "sweater"},
    # Bottoms: the trouser family is mutually substitutable in head-noun terms; the QUERY
    # carries the fabric and cut, so the guard only has to keep tops and shoes out.
    "trousers": {"pant", "pants", "trousers", "chino", "chinos"},
    "chinos": {"chino", "chinos", "pant", "pants", "trousers"},
    "pants": {"pant", "pants", "trousers", "chino", "chinos", "jeans"},
    "cargo_pants": {"pant", "pants", "trousers"},
    "denim": {"jeans", "pant", "pants", "trousers"},
    "shorts": {"shorts"},
    # Outerwear is genuinely wide: a vest, a parka and an overshirt are all outerwear.
    "outerwear": {
        "jacket",
        "coat",
        "blazer",
        "parka",
        "trench",
        "bomber",
        "vest",
        "overshirt",
        "peacoat",
        "windbreaker",
        "puffer",
        "anorak",
        "raincoat",
        "gilet",
        "overcoat",
    },
    "jackets": {"jacket", "coat", "bomber", "windbreaker", "anorak", "overshirt"},
    "trucker_jackets": {"jacket"},
    "blazers": {"blazer", "jacket", "suit"},
    "suits": {"suit", "blazer", "trousers", "pant", "pants"},
    "tailoring": {"suit", "blazer", "jacket", "trousers"},
    # Footwear — strict. `shoe` is excluded under boots on purpose.
    "boots": {"boot", "chelsea"},
    "sneakers": {"sneaker", "shoe"},
    "dress_shoes": {"oxford", "derby", "loafer", "shoe"},
    "loafers": {"loafer", "shoe"},
    "sandals": {"sandal"},
    # `sunglasses` and `socks` are NOT listed: canonical_garment never emits either, so a
    # title can never resolve to them and listing them is dead config that looks like
    # coverage. Sock and eyewear titles resolve to nothing and therefore stamp, which is the
    # behaviour we want anyway. (test_every_compat_noun_exists_in_garment_vocab enforces this.)
    "accessories": {"belt", "bag", "hat", "cap", "scarf", "watch"},
    "belts": {"belt"},
    "hats": {"hat", "cap", "beanie"},
    "caps": {"cap", "hat"},
    "scarves": {"scarf"},
}

# Never stamped as a men's need regardless of what the title parser resolves. These are
# womenswear silhouettes and non-garments. The gender filter should already have removed them
# — this is the belt, and it stays because the gender filter's 2% drop rate under GID gating
# means it is doing almost nothing there and would not be missed if it broke.
_HARD_WRONG = re.compile(
    r"\b(dress|dresses|bra|bras|bralette|skirt|skirts|blouse|gown|earring|earrings|necklace|"
    r"bikini|lingerie|panty|panties|thong|bodysuit|legging|leggings|heels|camisole)\b",
    re.I,
)


def classify(title: str, need_category: str | None) -> tuple[str, str]:
    """(verdict, evidence) for one title against the need's category."""
    title = title or ""
    if _HARD_WRONG.search(title):
        return FLAG_HARD_WRONG, "womenswear silhouette or non-garment token in title"
    if not need_category:
        return STAMPED, "no need category to check against"

    from services.shopify.normalize import _resolve_category

    resolved = _resolve_category(title, "")
    if not resolved:
        # The 24% case: Schott's "370", 3sixteen's "RS-203x". No garment noun to disagree
        # with, so the need's category stands. This is the whole reason stamping exists.
        return STAMPED, "no garment noun in title; need category applied"

    compatible = _COMPATIBLE.get(need_category.strip().lower())
    if compatible is None:
        # An UNMAPPED need category has no basis on which to judge, so it must STAMP rather
        # than flag. Defaulting to an empty set here would flag every resolvable title for
        # any category the generator invents — silently deleting good product across a whole
        # need, in the one direction that is invisible in production.
        return STAMPED, f"need category {need_category!r} not in compat map; no basis to flag"
    if resolved in compatible:
        return STAMPED_CONFIRMED, f"title resolves to {resolved!r}, agrees with need"
    return FLAG_SILHOUETTE, f"title resolves to {resolved!r}, need was {need_category!r}"


def apply_guard(rows: list[dict[str, Any]], need_category: str | None) -> tuple[list[dict], list[dict]]:
    """(kept, flagged). Kept rows carry `guard_verdict`; flagged rows carry it plus evidence.

    Every flag is logged at DEBUG with the title and the resolved noun. A false flag is
    otherwise invisible in production — it looks identical to a brand having no stock — and
    false-flag is the direction that silently deletes good product.
    """
    import utils.config as cfg

    if not getattr(cfg, "EURA_CATALOG_GUARD_ENABLED", True):
        for row in rows:
            row["guard_verdict"] = STAMPED
        return list(rows), []

    kept: list[dict[str, Any]] = []
    flagged: list[dict[str, Any]] = []
    for row in rows:
        verdict, evidence = classify(row.get("title") or "", need_category)
        row["guard_verdict"] = verdict
        if verdict.startswith("stamped"):
            kept.append(row)
        else:
            row["guard_evidence"] = evidence
            flagged.append(row)
            logger.debug(
                "catalog_guard_drop need=%r title=%r verdict=%s evidence=%s",
                need_category,
                (row.get("title") or "")[:80],
                verdict,
                evidence,
            )
    return kept, flagged
