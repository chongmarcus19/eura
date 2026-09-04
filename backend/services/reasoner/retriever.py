"""Closet retriever v1 — HEARD items (§10, kickoff task 8).

Wires the closet seam so a matched item's CONFIDENCE flows THROUGH to C's phrasing_tier — this
is phrasing discipline moving out of the coaching prompt into structured data, which is the
point of the whole thread. v1 retrieves HEARD items only.

FROZEN-SPEC CORRECTION (flagged to the board): the spec points this retriever at
`conversational_entries` (D2 role routing). That table was DROPPED in migration 049; heard items
now live in `closet_items` with `source='heard'` (PR #308), carrying the real `confidence` column
the schema wants and read-time decay. Same intent, current location. We read via the PUBLIC
`ClosetDatabase.get_connection()` context manager and our own scoped SELECT — closet_db.py is a
CRITICAL file and is NOT modified.

Matching is deliberately simple in v1 (keyword + color overlap on the stored text): the labeled
QA set is heard-item-thin, and the deliverable is the confidence wire, not match quality. On no
user / no items / any error, every garment resolves to closet_match=null and C uses "suggest".
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from services.closet.confidence import decay
from services.storage.closet_db import ClosetDatabase

from .config import OFFLINE_DISABLE_DECAY
from .schema import ClosetMatch, GarmentRef

logger = logging.getLogger(__name__)

_WORD = re.compile(r"[a-z0-9]+")
# Below this overlap we do not claim a match — a spurious low-signal hit is worse than "suggest".
_MIN_MATCH_SIGNAL = 2

#: The 8 layer slots `clothing_taxonomy.derive_layer_position` returns, mapped onto the `Role`
#: vocabulary this package speaks (schema.Role). `under`/`base`/`mid` all collapse to `top`,
#: which is lossy and correct: Role has no layering axis.
#:
#: `headwear` IS NOT REACHABLE FROM HERE and that is a property of the taxonomy, not an omission.
#: `("accessories", "head")` maps to `accent` alongside belts, so a beanie and a belt are the same
#: slot — `services/mart/reference_card.py:139-147` documents the same gap and works around it
#: with a `head` slot of its own. `_closet_role` reads the subcategory directly for that case.
_LAYER_TO_ROLE: dict[str, str] = {
    "outer": "outerwear",
    "under": "top",
    "base": "top",
    "mid": "top",
    "bottom": "bottom",
    "full": "full_body",
    "feet": "footwear",
    "accent": "accessory",
}

#: Garment words that name the SAME KIND OF THING, folded before scoring.
#:
#: WITHOUT THIS, TIGHTENING THE MATCH BREAKS THE CASE IT EXISTS TO SERVE. `canonical_garment`
#: keeps `knit`, `sweater` and `jumper` as three separate categories (verified), so once the role
#: word stops counting and a non-colour token is required, "burgundy knit" scored against an owned
#: BURGUNDY SWEATER shares only the colour — and gets rejected. That is the exact recall a stylist
#: needs most, thrown away by a fix aimed at precision. One equivalence set buys it back.
_SYNONYMS: tuple[frozenset[str], ...] = (
    # NOTE `knitwear` is deliberately absent. It is a TAXONOMY BUCKET, not a garment word --
    # `clothing_taxonomy` files hoodies under it -- so including it made "wool jumper" match a
    # grey marl HOODIE on the family key alone. Only words a person would actually say.
    frozenset({"knit", "sweater", "jumper", "pullover"}),
    frozenset({"chino", "chinos", "trouser", "trousers", "pant", "pants", "slacks"}),
    frozenset({"sneaker", "sneakers", "trainer", "trainers"}),
    frozenset({"coat", "overcoat", "topcoat"}),
    frozenset({"tee", "t-shirt", "tshirt"}),
    # NO {jacket, blazer}. It was here and it re-opened the defect this whole change exists to
    # close: a bare "blazer" matched an OLIVE UTILITY JACKET on the family key alone, because a
    # garment with no stated colour cannot trip the colour veto. A blazer and a field jacket are
    # the same body region and different rooms, which is exactly the confusion that sends someone
    # to a black-tie wedding in outerwear. Families here must mean "another word for the SAME
    # garment", not "adjacent garment".
)


def _synonym_keys(tokens: set[str]) -> set[str]:
    """`tokens` plus a stable key for every synonym family any of them belongs to."""
    out = set(tokens)
    for fam in _SYNONYMS:
        if tokens & fam:
            out.add("~" + min(fam))
    return out


def _closet_role(item: dict[str, Any]) -> str | None:
    """The `Role` this closet row occupies, or None when it cannot be derived confidently.

    NONE IS NOT "REJECT" — see `_best_match`. Heard items are text-only records with no segmentor
    class, and they are precisely the ones a stylist should be surfacing ("I have a camel
    overcoat"). A strict gate with no explicit unknown path would quietly turn the closet into a
    seen-items-only structure, which is a product decision nobody made.
    """
    cat = str(item.get("category") or "").strip()
    sub = str(item.get("subcategory") or "").strip() or None
    if not cat and not sub and not item.get("item_type"):
        return None
    try:
        from services.closet.mapping import seg_class_to_role

        canonical, layer, _ = seg_class_to_role(cat or str(item.get("item_type") or ""), sub)
    except Exception:  # an underivable role must cost the gate, never the turn
        return None
    # The taxonomy files headwear under `accent`; recover it from the subcategory it kept.
    if canonical == "accessories" and (sub or "").lower() == "head":
        return "headwear"
    return _LAYER_TO_ROLE.get(layer)


def _tokens(*parts: Any) -> set[str]:
    blob = " ".join(str(p) for p in parts if p).lower()
    return set(_WORD.findall(blob))


def _fetch_heard_items(db: ClosetDatabase, user_id: str) -> list[dict[str, Any]]:
    with db.get_connection() as conn:
        cursor = conn.cursor()  # RealDictCursor
        cursor.execute(
            """
            SELECT item_id, name, category, subcategory, item_type, color, style,
                   semantic_data, confidence, last_referenced_at
            FROM closet_items
            WHERE user_id = %s
              AND source = 'heard'
              AND confidence IS NOT NULL
            """,
            (user_id,),
        )
        return list(cursor.fetchall())


def _item_text(item: dict[str, Any]) -> set[str]:
    sem = item.get("semantic_data") or {}
    sem_text = " ".join(str(v) for v in sem.values()) if isinstance(sem, dict) else str(sem)
    return _tokens(
        item.get("name"),
        item.get("category"),
        item.get("subcategory"),
        item.get("item_type"),
        item.get("style"),
        sem_text,
    )


def _best_match(garment: GarmentRef, items: list[dict[str, Any]], now: datetime) -> ClosetMatch | None:
    """The closet row this garment refers to, or None.

    THE OLD VERSION MATCHED A SHIRT TO A PAIR OF SNEAKERS. Bare token overlap over
    `role + description + colors` against `name + category + subcategory + item_type + style +
    semantic_data`, accepted at 2. Measured:

        want  GarmentRef(role="top", description="white linen camp collar shirt", colors=["white"])
        item  "white canvas high top sneakers"  (category=footwear)
        overlap {'top', 'white'} -> 2, plus the colour bonus -> ACCEPTED

    Both shared tokens are artefacts. `top` is the ROLE WORD, which the caller put in the garment's
    own token set and which happens to appear in "high top"; `white` is a colour, and two things
    being white says nothing about whether one is the other. The fit stage then received
    `matches_garment=top` for a pair of shoes, under an instruction to prefer substituting from the
    closet -- and styled them as a shirt he owns. That is the "she forces my items" defect.

    Three changes, and the third is what keeps the other two honest:
      1. ROLE MUST AGREE where it can be derived. A confidently-derived DIFFERENT role rejects;
         an underivable one passes at reduced confidence (`_closet_role` explains why).
      2. THE ROLE WORD DOES NOT SCORE. It is metadata the caller supplied, not something the user
         said, and it collides with real product words.
      3. COLOUR ALONE CANNOT CLEAR THE BAR. At least one non-colour, non-role token must agree --
         with synonyms folded first, or "burgundy knit" would stop matching a burgundy SWEATER.
    """
    from services.mart.garment_vocab import COLOR_WORDS

    _colors = frozenset(COLOR_WORDS)  # COLOR_WORDS is an ordered tuple; set algebra below needs a set
    g_colors = {c.lower() for c in (garment.colors or [])}
    # The role word is EXCLUDED from the garment's tokens. It is not something the user said.
    g_tokens = _tokens(garment.description, *(garment.colors or []))
    g_substantive = _synonym_keys(g_tokens - g_colors - _colors - {str(garment.role or "").lower()})

    best: tuple[int, dict[str, Any], str | None] | None = None
    for item in items:
        role = _closet_role(item)
        if role is not None and garment.role and role != garment.role:
            # A confidently-derived different body region. Not this garment, whatever the words say.
            continue
        i_tokens = _item_text(item)
        i_substantive = _synonym_keys(i_tokens - _colors)
        # SUBSTANTIVE AGREEMENT IS THE GATE, not the score. Colour still contributes below, but it
        # can no longer be the whole reason two things matched.
        agreed = g_substantive & i_substantive
        if not agreed:
            continue
        item_color = (item.get("color") or "").lower()
        color_agrees = bool(item_color) and any(item_color in c or c in item_color for c in g_colors)
        # A STATED COLOUR THAT DISAGREES IS A VETO, not a missing point. This is the card path's
        # rule (`garment_vocab.constraint_modifiers`) applied here: lacking an attribute is
        # under-specification, but CONTRADICTING one is disagreement, and no amount of agreement
        # elsewhere compensates. It is also what makes the family weight below safe -- without it,
        # "navy tailored blazer" would match an OLIVE utility jacket on the jacket family alone.
        if g_colors and item_color and not color_agrees:
            continue
        overlap = len(g_tokens & i_tokens)
        if color_agrees:
            overlap += 1
        # SAME GARMENT FAMILY IS THE STRONGEST SIGNAL AVAILABLE, so it carries the floor on its
        # own. A family key agreeing means the two words name the same KIND of thing -- "jumper"
        # and "sweater", "trousers" and "chinos" -- which is a better reason to believe they are
        # the same garment than any two incidental words in a description. Without this weight the
        # bare ask ("do you have a jumper?") scored 1 against his burgundy sweater and was
        # rejected, which is the recall the synonym fold exists to protect.
        if any(k.startswith("~") for k in agreed):
            overlap += _MIN_MATCH_SIGNAL
        if best is None or overlap > best[0]:
            best = (overlap, item, role)
    if best is None or best[0] < _MIN_MATCH_SIGNAL:
        return None
    _, item, role = best
    stored = float(item.get("confidence") or 0.0)
    # #350 item 3: decay is pinned OFF for offline runs so phrasing_tier can't flip on the clock
    # between two Step-5 comparison runs. When on, it's read-time recency decay.
    eff = stored if OFFLINE_DISABLE_DECAY else decay(stored, item.get("last_referenced_at"), now)
    if role is None:
        # COUNTED, NOT DISCOUNTED. A first cut multiplied `confidence` by 0.8 here on the reasoning
        # that an unverified match should hedge -- and measured, that is not what it does. C's
        # phrasing tiers are THRESHOLDS (`config.phrasing_tier_for`), so a heard item at 0.60 came
        # out at 0.48 and crossed from `hedge` to `suggest`: she stops treating it as something he
        # owns at all. Every heard item has no taxonomy and so takes this branch, which would have
        # sent the whole heard population dark -- the exact failure this counter exists to detect,
        # caused by the line next to it.
        #
        # `confidence` answers HOW WELL WE KNOW HE OWNS IT. That is provenance, and it is already
        # correct on the row; match quality is a different question and does not belong in it. The
        # role gate above is where match quality is enforced.
        logger.info("[CLOSET_MATCH] underivable_role item=%s garment_role=%s", item.get("item_id"), garment.role)
    return ClosetMatch(
        item_id=str(item["item_id"]),
        confidence=eff,
        match_basis="heard",
        name=str(item.get("name") or "").strip() or None,
    )


def retrieve_closet_matches(
    user_id: str | None,
    garments: list[GarmentRef],
    db: ClosetDatabase | None = None,
) -> list[ClosetMatch | None]:
    """Return a closet_match (or None) aligned 1:1 with `garments`. Never raises."""
    if not user_id or not garments:
        return [None] * len(garments)
    try:
        db = db or ClosetDatabase()
        items = _fetch_heard_items(db, user_id)
        if not items:
            return [None] * len(garments)
        now = datetime.now(timezone.utc)
        return [_best_match(g, items, now) for g in garments]
    except Exception:
        logger.exception("reasoner.retriever failed for user_id=%s", user_id)
        return [None] * len(garments)
