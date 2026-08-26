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
    # The two women's shelves, unmapped until board 118. An UNMAPPED need category stamps rather
    # than flags ("no basis to flag"), so until now a `dresses` need had no basis on which to
    # reject anything the retriever handed it — the guard was blind in the one direction it is
    # meant to see. Tight, per this module's calibration discipline: MEASURED over every
    # dress/skirt product title in the twelve women's reports on disk, all 8 resolve to exactly
    # `dress` or `skirt`, so a wider set would be loosening with no evidence asking for it.
    # `gown` is deliberately absent — canonical_garment cannot emit it (it is not a GARMENT_NOUN),
    # and a noun the resolver never produces is dead config that looks like coverage.
    "dresses": {"dress"},
    "skirts": {"skirt"},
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

# Silhouettes that must never be stamped as a need of the OTHER gender. The gender filter should
# already have removed them — this is the belt, and it stays because the gender filter's 2% drop
# rate under GID gating means it is doing almost nothing there and would not be missed if it broke.
#
# GENDER-SCOPED, NOT GENDER-BLIND (Marcus, board 116). One list applied to every need is what
# blocked the women's lane from Catalog entirely: `apply_guard(rows, 'dresses')` kept 1 of 11 real
# dress titles, and the one it kept was a men's shirt. Everything womenswear reached her through
# SerpAPI because SerpAPI is the one path the guard does not sit on.
#
# TWO TOKENS MOVED TO THE RESOLVED NOUN, and this is the half that fixes the MEN'S lane. The old
# list matched raw title text, and `dress` is overwhelmingly a MODIFIER in menswear — measured 59
# times against 8 head-noun uses across the 274 eval reports on disk. So the guard was silently
# dropping "Calvin Klein Classic Fit Dress Shirt", "Allen Edmonds Park Avenue Dress Shoe", "Leather
# Dress Belt", "Tissot Classic Dress Watch" and "Bonobos Dress Pant" — the most common formal
# menswear there is — in exactly the false-flag direction this module's docstring calls the
# dangerous one. `_resolve_category` reads all five head-final and correctly, so the check moves
# there. It could only move once `dress`/`skirt` existed in GARMENT_NOUNS (P2, 5ad811e2); before
# that a real dress resolved to nothing and a resolved-noun check would have lost men's protection
# altogether. That dependency is why P2 shipped first.
_WRONG_FOR_MEN_NOUNS: frozenset[str] = frozenset({"dress", "skirt"})

# The rest stay on the raw title because no menswear compound uses them as a modifier, and because
# `_resolve_category` cannot see them at all — none is a GARMENT_NOUN, so a resolved-noun check
# would silently stop enforcing every one of them.
#
# REMOVED FROM THE OLD LIST, per Marcus's unisex ruling: earring(s), necklace, legging(s). Corpus
# evidence for the ruling: "Todd Snyder Men's Miansai Cuban Chain Necklace" is a real product that
# reached a real feed and the old list dropped it from Catalog.
#
# TWO KNOWN FALSE POSITIVES, ACCEPTED WITH THIS COMMENT rather than hand-carved (board 117/118):
# `gown` matches "Men's Dressing Gown" and `bikini` matches "Speedo Bikini Brief". Both are real
# men's products; neither appears anywhere in the 274 reports, so the measured cost today is zero.
# Carving exceptions for unattested cases is how hand-written exception tables start.
# `heels` is plural-only ON PURPOSE — the singular would match "stacked leather heel" on a boot.
_WRONG_FOR_MEN = re.compile(
    r"\b(bra|bras|bralette|blouse|gown|bikini|lingerie|panty|panties|thong|bodysuit|camisole|heels)\b",
    re.I,
)

# THE ASYMMETRY IS REAL AND IS NOT AN OVERSIGHT (board 117, accepted at 118). Womenswear carries
# many silhouettes menswear lacks; the reverse is essentially underwear. Suits, ties, oxfords,
# blazers, chinos, boots are all worn by women, so none of them belongs here. A symmetric list
# invented to make the design look balanced would be a hand-authored exception table with no
# evidence behind it — the shape that produced four of this thread's bugs.
_WRONG_FOR_WOMEN = re.compile(r"\b(boxer|boxers|jockstrap)\b", re.I)


def _hard_wrong(title: str, resolved: str, gender: str) -> str:
    """Evidence string if `title` is a silhouette of the wrong gender for this need, else "".

    Unspecified gender ("") HARD-DROPS NOTHING. That is Marcus's ruling (board 116) and it is also
    the only safe reading: the two lists are disjoint, so their intersection — the other option he
    named — is empty anyway.
    """
    if gender == "men":
        if resolved in _WRONG_FOR_MEN_NOUNS:
            return f"womenswear silhouette: title resolves to {resolved!r}"
        if m := _WRONG_FOR_MEN.search(title):
            return f"womenswear silhouette {m.group(0)!r} in title"
    elif gender == "women":
        if m := _WRONG_FOR_WOMEN.search(title):
            return f"menswear silhouette {m.group(0)!r} in title"
    return ""


def classify(title: str, need_category: str | None, gender: str = "") -> tuple[str, str]:
    """(verdict, evidence) for one title against the need's category.

    `gender` is the RESOLVED per-query gender ("men" / "women" / "" for unspecified) — the same
    value `resolve_query_gender` hands the retriever and the Catalog client. Passed, never
    re-derived: a second derivation at this seam would be two readers for one question.
    """
    title = title or ""
    from services.shopify.normalize import _resolve_category

    # Resolved BEFORE the hard-wrong check, which is the ordering change this commit makes: the
    # men's half now judges the head noun rather than raw title text. `_resolve_category` is pure,
    # so hoisting it costs a call on the paths that used to short-circuit and changes no verdict
    # other than the ones it is meant to.
    resolved = _resolve_category(title, "") or ""
    if evidence := _hard_wrong(title, resolved, gender):
        return FLAG_HARD_WRONG, evidence
    # NOT A GARMENT AT ALL, which is a different fact from "will not resolve" and used to be
    # indistinguishable here. `_resolve_category` returns None for both, and the branch below
    # reads a None as "no garment noun, so the need's category stands" — right for Schott's
    # "370", wrong for a gift card, which then stamps into ANY need. See
    # `normalize.is_non_garment_title` for the measurement.
    from services.shopify.normalize import is_non_garment_title

    if is_non_garment_title(title):
        return FLAG_HARD_WRONG, "not a garment: title head noun is on the non-garment denylist"
    if not need_category:
        return STAMPED, "no need category to check against"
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


def apply_guard(
    rows: list[dict[str, Any]], need_category: str | None, gender: str = ""
) -> tuple[list[dict], list[dict]]:
    """(kept, flagged). Kept rows carry `guard_verdict`; flagged rows carry it plus evidence.

    Every flag is logged at DEBUG with the title and the resolved noun. A false flag is
    otherwise invisible in production — it looks identical to a brand having no stock — and
    false-flag is the direction that silently deletes good product.

    `gender` defaults to "" so every existing caller, test double and fixture is byte-identical;
    the retriever's two call sites already hold the resolved value and pass it explicitly.
    """
    import utils.config as cfg

    if not getattr(cfg, "EURA_CATALOG_GUARD_ENABLED", True):
        for row in rows:
            row["guard_verdict"] = STAMPED
        return list(rows), []

    kept: list[dict[str, Any]] = []
    flagged: list[dict[str, Any]] = []
    for row in rows:
        verdict, evidence = classify(row.get("title") or "", need_category, gender)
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
