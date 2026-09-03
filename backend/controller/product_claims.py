"""J6b — a construction or silhouette claim about a product she has only a TITLE and a PRICE for.

THE DEFECT, VERBATIM FROM THE ARCHIVE. `_narrate_shop_products` builds the model's entire
evidence about a product as

    f"- {brand}: {title[:60]}" + f" ({price})"

-- a 60-character truncated title and a price string, no material, no construction, no
measurements, no image -- and then asks for a rationale anyway. What comes back is

    "Thursday's Diplomat in Arizona Adobe. Slim profile, no lug, $199."

against a product whose title is "Diplomat | Arizona Adobe". Nothing in the retrieved row says
slim, and nothing says whether it has a lug sole. The Diplomat is a moc-toe wedge.

WHY C3 DOES NOT COVER IT. `contradicts_silhouette` is a RETRIEVAL filter: it drops a product
whose TITLE contradicts an exclusion he stated, and it works -- "Diplomat Wedge Boot" and "Major
Lug Sole Boot" are both caught. It cannot touch this, because the title that reached the narrator
says neither. C3 removes the wedge from the result set; this stops her asserting the absence of
one. The two halves were always separate and `test_c3_silhouette.py` says so.

THE ASYMMETRY THAT MATTERS, AND IT IS WHY THIS IS NOT A BAN. G3's good case must survive: a
grounded mechanism is the product and an invented one is the defect. So the test is not "did she
use a construction word" -- it is "did she use one about a SPECIFIC RETRIEVED PRODUCT whose own
text does not carry it". Talking about what a chore coat is like in general is knowledge; telling
him THIS one has a leather sole when the row says "Diplomat | Arizona Adobe" is invention.

NEGATIVE CLAIMS COUNT THE SAME. "no lug", "nothing chunky about it" is not a hedge -- it is a
positive assertion about the construction of a specific boot, made from a title that cannot
support it, and it is the exact sentence the wave reported three times.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["CONSTRUCTION_TERMS", "product_text", "unsupported_claims"]

#: Construction and silhouette vocabulary. CLOSED, and the list widens from evidence rather than
#: from anticipation -- the same discipline the verdict prompt's `broken` rung records, and for
#: the same reason: an open list is a concept wearing a list's clothing.
CONSTRUCTION_TERMS: tuple[str, ...] = (
    "slim",
    "sleek",
    "streamlined",
    "trim",
    "narrow",
    "tapered",
    "slouchy",
    "chunky",
    "bulky",
    "boxy",
    "oversized",
    "roomy",
    "relaxed",
    "structured",
    "unstructured",
    "stiff",
    "soft",
    "lug",
    "wedge",
    "welt",
    "goodyear",
    "blake",
    "moc toe",
    "moc-toe",
    "cap toe",
    "cap-toe",
    "leather sole",
    "rubber sole",
    "crepe sole",
    "commando",
    "lined",
    "unlined",
    "blanket lined",
    "quilted",
    "padded",
    "selvedge",
    "raw denim",
    "waxed",
    "sanforized",
)

_TERM_RE = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in CONSTRUCTION_TERMS) + r")\b", re.I)

#: Clause splitter. CLAUSE SCOPE, NOT SENTENCE SCOPE -- Phase I found the same class of bug twice
#: by applying a clause-level judgement at sentence scope, and the close-out names it as one of
#: the four things the round should be remembered for.
_CLAUSE_RE = re.compile(r"[.!?;]|\s+(?:but|and|though|while)\s+|,\s+")

#: THE CLAIM IS ABOUT HIM, NOT THE PRODUCT. Found by hand-checking the archive rather than
#: anticipated: "the MOTIF PRINT HOODIE ... it fits the RELAXED direction you're going" carries a
#: construction word and a product name in the same clause, and the word describes HIS LANE. Four
#: archived instances, all the same shape. A claim bound to his taste, his wardrobe or his
#: direction is not an assertion about the row that came back from retrieval.
#: A BARE POSSESSIVE IS NOT AN EXEMPTION, AND THE LIVE CANARY IS WHY. The first cut matched a
#: bare `your`, which exempted "That's YOUR SLIM work boot without the platform" -- a construction
#: claim with a possessive in front of it, not a claim about his lane. The guard exists for "it
#: fits the RELAXED DIRECTION you're going" (four archived instances) and every one of those
#: carries a lane word or a second-person verb. Requiring one keeps the guard and closes the hole.
_ABOUT_HIM_RE = re.compile(
    r"\b(?:direction|lane|palette|rotation|aesthetic|taste|wardrobe|closet|vibe|style)\b"
    r"|\b(?:you'?re|you)\s+(?:going|wear|wearing|like|reach|own|have|do)\b",
    re.I,
)

_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "men",
        "mens",
        "women",
        "womens",
        "size",
        "black",
        "white",
        "brown",
        "navy",
        "grey",
        "gray",
        "blue",
        "green",
        "tan",
        "in",
        "co",
        "inc",
    }
)


def product_text(product: Any) -> str:
    """Everything the RETRIEVAL actually returned about this product.

    Deliberately generous about which keys count -- a claim supported by any field the row
    carried is grounded, and the failure direction to avoid is flagging a true statement.
    """
    if not isinstance(product, dict):
        return ""
    parts = [
        product.get(k) or "" for k in ("brand", "title", "description", "product_type", "tags", "material", "details")
    ]
    flat: list[str] = []
    for p in parts:
        if isinstance(p, (list, tuple)):
            flat.extend(str(x) for x in p)
        else:
            flat.append(str(p))
    return " ".join(flat).lower()


def _names(product: Any) -> set[str]:
    """Tokens that identify this product in her sentence -- brand, and the distinctive words of
    the title. Colours and sizes are excluded: "black" identifies nothing."""
    if not isinstance(product, dict):
        return set()
    out: set[str] = set()
    for key in ("brand", "title"):
        for w in re.findall(r"[a-z][a-z'-]{2,}", str(product.get(key) or "").lower()):
            if w not in _STOP:
                out.add(w)
    return out


def unsupported_claims(spoken: str, products: Any) -> list[dict[str, Any]]:
    """Construction claims she made about a named product that its own row does not support.

    Returns one row per (product, term). Empty when there is nothing to judge -- no products, no
    construction vocabulary, or no clause that names a product.

    INERT WITHOUT A NAMED PRODUCT, and that is the load-bearing guard. A clause that carries a
    construction word but names nothing retrieved is general fashion knowledge, which is G3's good
    case and the thing the product IS. Only a claim pinned to a specific row can be checked
    against that row.
    """
    rows: list[dict[str, Any]] = []
    if not spoken or not isinstance(spoken, str):
        return rows
    catalogue = [p for p in (products or []) if isinstance(p, dict)]
    if not catalogue:
        return rows

    # THE REFERENT CARRIES ACROSS CLAUSES, and the first draft failed the motivating case for
    # exactly this. "Thursday's Diplomat in Arizona Adobe. Slim profile, no lug, $199." names the
    # product in clause 1 and makes both claims in clauses 2 and 3, so a rule that required the
    # name and the claim in the SAME clause found nothing on the sentence it was written for.
    #
    # This is not the clause-scope lesson in reverse. That one is about MOOD -- a negation or a
    # conditional governs its own clause and not the sentence. A REFERENT is the opposite kind of
    # thing: it persists until something else is named, which is what makes the second sentence
    # readable at all.
    current: dict[str, Any] | None = None
    for clause in _CLAUSE_RE.split(spoken):
        words = set(re.findall(r"[a-z][a-z'-]{2,}", clause.lower()))
        for product in catalogue:
            if _names(product) & words:
                current = product
                break
        if current is None:
            continue
        terms = {m.group(0).lower() for m in _TERM_RE.finditer(clause)}
        if not terms:
            continue
        if _ABOUT_HIM_RE.search(clause):
            continue  # the word describes his lane, not the row -- see _ABOUT_HIM_RE
        supported = product_text(current)
        for term in sorted(terms):
            if term in supported:
                continue
            rows.append(
                {
                    "term": term,
                    "product": str(current.get("title") or current.get("brand") or "?"),
                    "clause": clause.strip()[:160],
                }
            )
    return rows
