"""seg_class_to_role — map a segmentor's class to (category, layer_position, look_role).

Two label kinds flow in here and they must not be confused:
  - a CATEGORY (the coarse canonical bucket: 'top'/'pants'/'shoes'/'accessories'), or
  - a BASE TYPE (the specific garment word GPT-4V returns: 'sneakers'/'watch'/'chain').

`normalize_category_name` only *spell-normalizes* category words (folds 'tops'/'upper_clothes'
→ canonical); it does NOT know base types. So when the incoming value is a base type (common
for the rembg/CLIPSeg routes, whose category comes straight from GPT-4V), normalize returns
None and we fall through to `classify_clothing_item`, which walks the taxonomy from a base
type up to its category. `derive_layer_position` then recovers the 8-slot layer (once the
category is canonical, 'shoes'→feet / 'accessories'→accent fall out automatically). The result
is ALWAYS a non-null canonical category — the closet_items.category column is NOT NULL.
"""

from __future__ import annotations

from services.clothing_taxonomy import (
    classify_clothing_item,
    derive_layer_position,
    normalize_category_name,
)


def seg_class_to_role(category: str, subcategory: str | None = None) -> tuple[str, str, str]:
    """Return (category, layer_position, look_role) for a segmented item.

    `category` may be a canonical category OR a base type (see module docstring). It is
    spell-normalized where it already is a category; otherwise it is classified up from a base
    type via the taxonomy. The returned category is never None (the DB column is NOT NULL) and
    `look_role` == `layer_position` for V1 (outfit-role deferred, D1).
    """
    canonical = normalize_category_name(category, strict=False) if category else None
    if canonical is None:
        # Not a recognized category → treat the value as a base type ('sneakers'/'watch') and
        # classify it up to its canonical category. classify_clothing_item never returns None
        # (unknown input falls back to ('top', 'tees')), so `canonical` is always non-null.
        classified_cat, taxo_sub = classify_clothing_item(category or subcategory or "")
        canonical = classified_cat
        subcategory = subcategory or taxo_sub
    layer_position = derive_layer_position(canonical, subcategory)
    look_role = layer_position  # V1 proxy; the outfit-role column is deferred to looks-integration
    return canonical, layer_position, look_role
