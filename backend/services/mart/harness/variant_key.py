"""The VARIANT key — a second, additive identity that sees through a colourway change.

R6 C2. OBSERVED: Richard rejected `Premier Low Top | Tobacco` at wk3, was served
`Premier Low Top | Hickory` at wk4 and rejected it, and was served `Premier Low Top | Camel`
at wk5. Three colourways of one shoe across three drops after two explicit rejections.

WHY THE EXISTING KEY CANNOT DO THIS. `identity.product_identity` is `(title, source)` on the FULL
display title, so a single colourway token defeats the exclusion completely. That is not a bug in
that function — an identity that ignored colourway would be wrong for the no-repeat window, which
SHOULD treat a different colourway as a different card.

WHY THIS IS A SECOND KEY AND NOT A REPLACEMENT — the constraint that shaped the whole commit.
`identity.IDENTITY_SITES` lists six functions that must agree, and one of them is `mart._entry_key`,
from which `change_rate` (locked default 1.75) is computed. `identity.py` states plainly that
re-keying it moves that number for reasons unrelated to behaviour and silently breaks comparability
with every measurement taken before the change. So `normalize_key`, `product_identity` and all six
sites are BYTE-UNCHANGED, and this key is consulted ALONGSIDE them. change_rate cannot move.

WHERE IT APPLIES, AND WHERE IT DELIBERATELY DOES NOT:

    TERMINAL excludes (liked -> shelf, disliked gesture)   YES — a "no" covers the colourway
    SAME-DROP dedup                                        YES — the Patagonia Long/Short inseam
                                                                 pair is this defect inside one feed
    the NEUTRAL no-repeat window                           NO

The window is the interesting exclusion. A colourway resurfacing after N weeks is CHURN WORKING AS
DESIGNED — the user did not reject it, it simply had its turn — and variant-keying the window would
change churn behaviour for a reason nobody asked for, on the same numbers C2 is forbidden to move.
Terminal means terminal; neutral means neutral. Keeping that line is what makes this commit small.

WHAT IT MUST NOT DO. `The Unbranded Brand` sells UB301 (14.5oz), UB321 (21oz), UB322 (11oz stretch)
and UB801 (relaxed) — four fits and weights, four DIFFERENT products, all from one merchant. Under
CD's acceptance criterion a genuinely different product must NOT be blocked, so the stem rule keeps
model numbers and the negative test on that pair is this commit's real gate. Blocking them is W13
(brand-level demotion) and W13 is deferred.

Measured before shipping: across the 520 distinct (title, source) cards in `evals/`, this key
collapses six groups, and all six are genuine colourway variants of one product (Thursday's three
Premier Low Tops, two Kith crewnecks, two Everlane tees, two Everlane scarves, two Sunspel oxfords,
two Uniqlo belts). Zero false merges.
"""

from __future__ import annotations

from typing import Any

from services.mart.harness.identity import normalize_key
from services.mart.product_tokens import strip_variant_tail


def variant_key(item: dict[str, Any] | None) -> tuple[str, str]:
    """The `(stem, merchant)` variant identity of one product/feed entry.

    Same shape as `identity.product_identity` — a 2-tuple of normalized strings — so the two sets
    are interchangeable at every admit site and a caller can hold both without special-casing.
    """
    item = item or {}
    return (normalize_key(strip_variant_tail(item.get("title"))), normalize_key(item.get("source")))


def variant_keys(items: Any) -> set[tuple[str, str]]:
    """Variant keys for a collection, skipping entries that cannot be keyed reliably.

    An entry missing a title or a source is SKIPPED rather than keyed to `("", "")` — a shared empty
    key would match every other unkeyable entry and silently exclude them all, which is exactly the
    over-block the negative test exists to prevent. `_std_shown_ids` takes the same precaution.
    """
    out: set[tuple[str, str]] = set()
    for it in items or []:
        k = variant_key(it if isinstance(it, dict) else {})
        if k[0] and k[1]:
            out.add(k)
    return out
