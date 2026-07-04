"""seg_class_to_role — map a segmentor's class to (category, layer_position, look_role).

Pure taxonomy reuse: `normalize_category_name` folds the segmentor's category (FASHN /
legacy SegFormer names) to the canonical singular vocab, then `derive_layer_position`
assigns the 8-slot layer. `look_role` is the V1 proxy for the deferred outfit-role column
(D1 keeps `layer_position`); returning the triple keeps the seam for looks-integration.
"""

from __future__ import annotations

from services.clothing_taxonomy import derive_layer_position, normalize_category_name


def seg_class_to_role(category: str, subcategory: str | None = None) -> tuple[str, str, str]:
    """Return (category, layer_position, look_role) for a segmented item.

    `category` is the segmentor's class (e.g. FASHN 'upper_clothes', 'top', 'shoes').
    It is normalized to the canonical vocab where possible; an unknown class is passed
    through unchanged and `derive_layer_position` falls back to its category default
    (ultimately 'base'). `look_role` == `layer_position` for V1 (outfit-role deferred, D1).
    """
    canonical = normalize_category_name(category, strict=False) or category
    layer_position = derive_layer_position(canonical, subcategory)
    look_role = layer_position  # V1 proxy; the outfit-role column is deferred to looks-integration
    return canonical, layer_position, look_role
