"""
Hierarchical clothing classification system.

Structure:
CATEGORY (top-level) → SUBCATEGORY (grouping) → TYPE (specific item)

This taxonomy is used for:
- AI classification of uploaded items
- Gap analysis benchmarks
- Closet organization and filtering
"""


# =============================================================================
# CLOTHING HIERARCHY
# =============================================================================

CLOTHING_TAXONOMY = {
    "top": {
        "outerwear": [
            "blazer",
            "sport_coat",
            "suit_jacket",
            "jacket",
            "denim_jacket",
            "leather_jacket",
            "bomber_jacket",
            "field_jacket",
            "coat",
            "trench_coat",
            "pea_coat",
            "overcoat",
            "puffer_jacket",
            "parka",
            "cardigan",
            "vest",
            "waistcoat",
        ],
        "shirts": [
            "dress_shirt",
            "button_down",
            "oxford_shirt",
            "chambray_shirt",
            "casual_shirt",
            "flannel_shirt",
            "linen_shirt",
            "blouse",
            "tunic",
        ],
        "tees": ["t_shirt", "tee", "graphic_tee", "v_neck", "crew_neck", "polo_shirt", "henley", "long_sleeve_tee"],
        "tanks": [
            "tank_top",
            "sleeveless_top",
            "athletic_tank",
            "camisole",
            "halter_top",
            "jersey",  # Generic fallback for jerseys (basketball, football, sports)
            "bodysuit",  # Base layer for women
        ],
        "underlayers": [
            # Hidden base layers worn underneath other tops
            "undershirt",
            "thermal_top",
            "base_layer_top",
            "compression_shirt",
            "long_sleeve_undershirt",
        ],
        "knitwear": [
            "sweater",
            "pullover",
            "knit_sweater",
            "cashmere_sweater",
            "hoodie",
            "sweatshirt",
            "zip_hoodie",
            "turtleneck",
            "crewneck",
        ],
    },
    "pants": {
        "formal": ["dress_pants", "slacks", "trousers", "suit_pants", "pleated_pants", "flat_front_pants"],
        "casual": [
            "jeans",
            "denim",
            "skinny_jeans",
            "straight_jeans",
            "bootcut_jeans",
            "chinos",
            "khakis",
            "corduroys",
            "cargo_pants",
        ],
        "athletic": [
            "joggers",
            "sweatpants",
            "track_pants",
            "athletic_pants",
            "leggings",
            "yoga_pants",
            "running_tights",
            "tights",
            "stockings",  # Bottom underlayers (worn under skirts/dresses)
        ],
        "shorts": [
            "shorts",
            "denim_shorts",
            "chino_shorts",
            "cargo_shorts",
            "athletic_shorts",
            "running_shorts",
            "board_shorts",
            "bermuda_shorts",
            "jorts",
        ],
    },
    "dress": {
        "casual": ["sundress", "maxi_dress", "t_shirt_dress", "shirt_dress", "wrap_dress", "slip_dress"],
        "formal": ["cocktail_dress", "evening_gown", "ball_gown", "little_black_dress", "formal_dress"],
        "work": ["shift_dress", "sheath_dress", "a-line_dress", "midi_dress", "pencil_dress"],
        "full": [
            # Full-body garments that replace base + bottom
            "jumpsuit",
            "romper",
            "overalls",
            "catsuit",
        ],
    },
    "skirt": {
        "casual": ["denim_skirt", "mini_skirt", "midi_skirt", "maxi_skirt", "skater_skirt", "wrap_skirt"],
        "formal": ["pencil_skirt", "a-line_skirt", "pleated_skirt"],
    },
    "shoes": {
        "athletic": ["sneakers", "running_shoes", "athletic_shoes", "trainers", "basketball_shoes", "tennis_shoes"],
        "casual": [
            "loafers",
            "slip_ons",
            "boat_shoes",
            "espadrilles",
            "sandals",
            "flip_flops",
            "slides",
            "slippers",
            "mules",
            "clogs",
        ],
        "boots": [
            "ankle_boots",
            "knee_high_boots",
            "chelsea_boots",
            "combat_boots",
            "hiking_boots",
            "rain_boots",
            "boots",  # Generic fallback when specific boot type unknown
        ],
        "formal": ["dress_shoes", "oxfords", "derbies", "brogues", "heels", "pumps", "stilettos", "wedges"],
    },
    "accessories": {
        "head": ["hat", "cap", "beanie", "fedora", "baseball_cap"],
        "neck": ["scarf", "tie", "bow_tie", "necklace", "chain", "pendant"],
        "hands": ["gloves", "mittens", "rings", "bracelet", "watch", "cufflinks"],
        "waist": ["belt", "suspenders"],
        "other": ["sunglasses", "jewelry", "earrings"],
    },
    "bag": {
        "casual": ["backpack", "tote_bag", "crossbody_bag", "messenger_bag"],
        "formal": ["handbag", "clutch", "satchel", "briefcase"],
        "athletic": ["gym_bag", "duffel_bag"],
    },
}


# =============================================================================
# CLASSIFICATION FUNCTIONS
# =============================================================================


def classify_clothing_item(item_type: str, formality: int = 5) -> tuple[str, str]:
    """
    Classify a specific clothing type into category and subcategory.

    Args:
        item_type: Specific type from AI (e.g., "blazer", "t-shirt", "jeans")
        formality: Formality score 1-10 (helps with edge cases)

    Returns:
        Tuple of (category, subcategory)

    Example:
        classify_clothing_item("blazer", 8) → ("top", "outerwear")
        classify_clothing_item("t-shirt", 3) → ("top", "tees")
    """
    item_type_lower = item_type.lower().replace(" ", "_").replace("-", "_")

    # Search through taxonomy
    for category, subcategories in CLOTHING_TAXONOMY.items():
        for subcategory, types in subcategories.items():
            if item_type_lower in types:
                return (category, subcategory)

            # Fuzzy matching for common variations
            for type_variant in types:
                if type_variant in item_type_lower or item_type_lower in type_variant:
                    return (category, subcategory)

    # Fallback logic based on keywords
    item_lower = item_type.lower()

    # Upper body keywords
    if any(kw in item_lower for kw in ["jacket", "blazer", "coat", "outerwear", "parka"]):
        return ("top", "outerwear")
    elif any(kw in item_lower for kw in ["thermal", "undershirt", "base_layer", "base layer"]):
        return ("top", "underlayers")
    elif any(kw in item_lower for kw in ["shirt", "blouse"]):
        return ("top", "shirts" if formality >= 5 else "tees")
    elif any(kw in item_lower for kw in ["tee", "t-shirt", "polo"]):
        return ("top", "tees")
    elif any(kw in item_lower for kw in ["tank", "sleeveless", "cami", "bodysuit"]):
        return ("top", "tanks")
    elif any(kw in item_lower for kw in ["sweater", "hoodie", "sweatshirt"]):
        return ("top", "knitwear")

    # Lower body keywords
    elif any(kw in item_lower for kw in ["pants", "trousers", "slacks"]):
        if formality >= 7:
            return ("pants", "formal")
        else:
            return ("pants", "casual")
    elif any(kw in item_lower for kw in ["jeans", "denim", "chinos"]):
        return ("pants", "casual")
    elif any(kw in item_lower for kw in ["joggers", "sweatpants", "leggings"]) or any(
        kw in item_lower for kw in ["tights", "stockings"]
    ):
        return ("pants", "athletic")
    elif "shorts" in item_lower:
        return ("pants", "shorts")

    # Dresses and skirts
    elif "dress" in item_lower:
        if formality >= 7:
            return ("dress", "formal")
        elif formality >= 5:
            return ("dress", "work")
        else:
            return ("dress", "casual")
    elif "skirt" in item_lower:
        if formality >= 6:
            return ("skirt", "formal")
        else:
            return ("skirt", "casual")

    # Shoes
    elif any(kw in item_lower for kw in ["sneaker", "running", "athletic shoe"]):
        return ("shoes", "athletic")
    elif any(kw in item_lower for kw in ["boot", "boots"]):
        return ("shoes", "boots")
    elif any(kw in item_lower for kw in ["heel", "pump", "oxford", "dress shoe"]):
        return ("shoes", "formal")
    elif any(kw in item_lower for kw in ["sandal", "loafer", "slip-on"]):
        return ("shoes", "casual")

    # Accessories and bags
    elif any(kw in item_lower for kw in ["bag", "purse", "backpack"]):
        if "backpack" in item_lower or "tote" in item_lower:
            return ("bag", "casual")
        elif "gym" in item_lower or "duffel" in item_lower:
            return ("bag", "athletic")
        else:
            return ("bag", "formal")
    elif any(kw in item_lower for kw in ["hat", "scarf", "belt", "jewelry", "watch"]):
        return ("accessories", "other")

    # Default fallback
    return ("top", "tees")


def get_subcategory_examples(category: str, subcategory: str) -> list[str]:
    """Get example types for a given category/subcategory combination."""
    if category in CLOTHING_TAXONOMY and subcategory in CLOTHING_TAXONOMY[category]:
        return CLOTHING_TAXONOMY[category][subcategory][:5]  # Return first 5 examples
    return []


def get_all_types_for_prompt() -> str:
    """
    Generate a comprehensive list of specific types for the AI prompt.
    Returns a formatted string of example types.
    """
    examples = []
    for category, subcategories in CLOTHING_TAXONOMY.items():
        for subcategory, types in subcategories.items():
            examples.extend(types[:3])  # Take first 3 from each subcategory

    # Return a curated selection
    return ", ".join(
        [
            "blazer",
            "dress_shirt",
            "t-shirt",
            "tank_top",
            "hoodie",
            "cardigan",
            "jeans",
            "dress_pants",
            "chinos",
            "athletic_shorts",
            "joggers",
            "midi_skirt",
            "puffer_jacket",
            "trench_coat",
            "sneakers",
            "ankle_boots",
            "sundress",
            "cocktail_dress",
            "polo_shirt",
            "henley",
            "leggings",
        ]
    )


def validate_base_type(base_type: str) -> tuple[bool, str | None]:
    """
    Validate that a base_type exists in the taxonomy.

    Args:
        base_type: The type string to validate (e.g., "hoodie", "puffer jacket")

    Returns:
        Tuple of (is_valid: bool, corrected_type: Optional[str])
        - If valid: (True, normalized_type)
        - If fuzzy match found: (True, matched_type)
        - If not found: (False, None)

    Example:
        validate_base_type("hoodie") → (True, "hoodie")
        validate_base_type("puffer jacket") → (True, "puffer_jacket")
        validate_base_type("unknown item") → (False, None)
    """
    # Normalize input
    normalized = base_type.lower().replace(" ", "_").replace("-", "_")

    # Check exact match
    for category, subcategories in CLOTHING_TAXONOMY.items():
        for subcategory, types in subcategories.items():
            if normalized in types:
                return (True, normalized)

            # Fuzzy matching for variations
            for type_variant in types:
                if type_variant in normalized or normalized in type_variant:
                    return (True, type_variant)

                # Check word overlap (e.g., "dress pants" matches "dress_pants")
                normalized_words = set(normalized.split("_"))
                variant_words = set(type_variant.split("_"))
                if normalized_words == variant_words:
                    return (True, type_variant)

    return (False, None)


# =============================================================================
# LAYER SYSTEM
# =============================================================================
# Maps (category, subcategory) → default layer_position.
# layer_position is stored on closet_items at ingestion time.
# layer_role is stored on outfit_items and records the actual role in a specific outfit.
#
# Layer positions from innermost to outermost:
#   under   — undershirts, thermals, tanks, camisoles, tights (worn under other layers)
#   base    — primary visible top: tees, shirts, polos, blouses, flannels
#   mid     — layered over base: sweaters, hoodies, cardigans
#   outer   — outermost: blazers, jackets, coats
#   bottom  — pants, jeans, skirts, shorts
#   full    — dresses, jumpsuits (replaces base + bottom)
#   feet    — all shoes
#   accent  — accessories, bags
# =============================================================================

LAYER_MAP: dict[tuple[str, str], str] = {
    # Tops — under (hidden base layers, worn beneath other tops)
    ("top", "underlayers"): "under",  # undershirts, thermals, base layer tops
    ("top", "tanks"): "under",  # tanks, camisoles, bodysuits
    # Tops — base (primary visible top, standalone or layered under mid/outer)
    ("top", "tees"): "base",  # t-shirts, polos, henleys
    ("top", "shirts"): "base",  # dress shirts, blouses, flannels, button-downs
    # Tops — mid (over base, under outer)
    ("top", "knitwear"): "mid",  # sweaters, hoodies, cardigans
    # Tops — outer (always outermost upper body layer)
    ("top", "outerwear"): "outer",  # blazers, jackets, coats, parkas, vests
    # Bottoms
    ("pants", "formal"): "bottom",
    ("pants", "casual"): "bottom",
    ("pants", "athletic"): "bottom",  # includes tights/stockings (bottom_under when worn with dress)
    ("pants", "shorts"): "bottom",
    ("skirt", "casual"): "bottom",
    ("skirt", "formal"): "bottom",
    # Full body (replaces under + base + bottom)
    ("dress", "casual"): "full",
    ("dress", "formal"): "full",
    ("dress", "work"): "full",
    ("dress", "full"): "full",  # jumpsuits, rompers, overalls
    # Feet
    ("shoes", "athletic"): "feet",
    ("shoes", "casual"): "feet",
    ("shoes", "boots"): "feet",
    ("shoes", "formal"): "feet",
    # Accents
    ("accessories", "head"): "accent",
    ("accessories", "neck"): "accent",
    ("accessories", "hands"): "accent",
    ("accessories", "waist"): "accent",
    ("accessories", "other"): "accent",
    ("bag", "casual"): "accent",
    ("bag", "formal"): "accent",
    ("bag", "athletic"): "accent",
}

# Fallback when (category, subcategory) not in LAYER_MAP
CATEGORY_LAYER_DEFAULTS: dict[str, str] = {
    "top": "base",
    "pants": "bottom",
    "shorts": "bottom",
    "skirt": "bottom",
    "dress": "full",
    "shoes": "feet",
    "bag": "accent",
    "accessories": "accent",
    # When frontend sends 'outerwear' as the top-level category
    "outerwear": "outer",
}


def derive_layer_position(category: str, subcategory: str = None) -> str:
    """
    Derive the default layer_position for a closet item from its (category, subcategory).

    Called at item ingestion time. The result is stored as closet_items.layer_position.
    No user input needed — fully deterministic from taxonomy.

    Args:
        category:    Canonical category (e.g., 'top', 'pants', 'dress', 'outerwear')
        subcategory: Subcategory bucket (e.g., 'outerwear', 'knitwear', 'tees') OR
                     a raw item type (e.g., 'hoodie', 'blazer') — will be classified.

    Returns:
        layer_position string (one of the 8 valid positions)

    Example:
        derive_layer_position('top', 'outerwear')  → 'outer'
        derive_layer_position('top', 'knitwear')   → 'mid'
        derive_layer_position('dress', 'casual')   → 'full'
        derive_layer_position('pants', None)       → 'bottom'
        derive_layer_position('top', 'hoodie')     → 'mid'  (via classify fallback)
    """
    if subcategory:
        # 1. Direct LAYER_MAP lookup (subcategory is already a taxonomy bucket)
        result = LAYER_MAP.get((category, subcategory))
        if result:
            return result
        # 2. subcategory is a raw item type (e.g. 'hoodie', 'blazer') — classify it.
        #    Only attempt this for canonical taxonomy categories (top, pants, dress, …).
        #    Non-canonical categories like 'outerwear' would produce misleading
        #    classify results (e.g. 'outerwear' → ('top','tees') → 'base'),
        #    so we skip straight to CATEGORY_LAYER_DEFAULTS for those.
        if category in CLOTHING_TAXONOMY:
            try:
                _cat, _taxo_sub = classify_clothing_item(subcategory)
                # Only trust the classification if it maps back to the
                # same category.  "headwear" → (top, tees) is a
                # misclassification that would assign accessories to
                # the 'base' layer — skip it.
                if _cat == category:
                    result = LAYER_MAP.get((_cat, _taxo_sub))
                    if result:
                        return result
            except Exception:
                pass
    return CATEGORY_LAYER_DEFAULTS.get(category, "base")


# =============================================================================
# FLEX RULES
# Items whose layer_role in a specific outfit may differ from their layer_position.
# Flex is only triggered when:
#   A) A required slot has no native candidates (gap flex)
#   B) Weather demands a specific layer stack that shifts item roles
#
# Format: default_position → [(flex_to, allowed_item_types_set, penalty_float)]
#   penalty is subtracted from the item's composite_score when flexed.
#   Native items always win ties (nativeness is tiebreaker at equal penalty).
# =============================================================================

FLEX_RULES: dict[str, list] = {
    "under": [
        # Tanks/jerseys as standalone base in hot weather — no penalty, this is natural
        ("base", {"tank_top", "camisole", "sleeveless_top", "athletic_tank", "bodysuit", "jersey", "halter_top"}, 0.0),
    ],
    "base": [
        # Shirt worn under a sweater — small penalty, very common
        (
            "under",
            {"dress_shirt", "button_down", "oxford_shirt", "turtleneck", "henley", "long_sleeve_tee", "crewneck"},
            0.05,
        ),
        # Open flannel/casual shirt worn over a tee — moderate penalty
        ("mid", {"flannel_shirt", "casual_shirt", "chambray_shirt", "linen_shirt"}, 0.10),
    ],
    "mid": [
        # Cardigan as outermost layer in mild/spring weather — small penalty, very natural
        ("outer", {"cardigan", "vest", "waistcoat", "zip_hoodie"}, 0.05),
        # NOTE: sweaters and hoodies CANNOT flex to outer (see NO_FLEX)
    ],
    "outer": [
        # Vest worn under a heavier coat — moderate penalty, specific use case
        ("mid", {"vest", "waistcoat"}, 0.10),
        # NOTE: jackets and coats CANNOT flex to mid (see NO_FLEX)
    ],
}

# Items locked to their default layer_position — cannot flex regardless of context.
# Prevents nonsensical combinations (puffer jacket as mid-layer, blazer under a sweater).
NO_FLEX: frozenset = frozenset(
    {
        # Sweaters/hoodies cannot be outerwear on their own
        "sweater",
        "pullover",
        "knit_sweater",
        "cashmere_sweater",
        "hoodie",
        "sweatshirt",
        # Heavy outerwear cannot be mid-layer
        "puffer_jacket",
        "parka",
        "overcoat",
        "trench_coat",
        "leather_jacket",
        "bomber_jacket",
        "field_jacket",
        # Structured outer pieces don't go under other things
        "blazer",
        "sport_coat",
        "suit_jacket",
    }
)


# =============================================================================
# WEATHER → LAYER RULES
# Determines which layer slots are required, suggested, optional, or excluded
# based on weather. This replaces the LLM-driven `layers` object.
#
# Keys per weather condition:
#   required  — must be filled; outfit cannot exist without these slots
#   suggested — strongly preferred; emit gap signal if missing
#   optional  — include if it IMPROVES the outfit score
#   pick_one  — use exactly ONE of these slots (not both)
#   excluded  — never include in this weather
# =============================================================================

# accent_preferred_subcategories uses leaf values from CLOTHING_TAXONOMY['accessories'] and
# CLOTHING_TAXONOMY['bag']. Update these lists when the taxonomy expands with new accessory types.
# Post-TestFlight: consider inverting to excluded subcategories per weather (shorter, more maintainable).
WEATHER_LAYER_RULES: dict[str, dict] = {
    "Hot": {
        "required": ["bottom", "feet"],
        "pick_one": ["under", "base"],  # tank OR tee, not both — nobody layers in summer
        "suggested": ["accent"],  # accessories complete the look in any weather
        "optional": [],
        "excluded": ["mid", "outer"],  # no sweaters or jackets
        "accent_preferred_subcategories": [
            "sunglasses",
            "belt",
            "suspenders",
            "backpack",
            "tote_bag",
            "crossbody_bag",
            "messenger_bag",
            "jewelry",
            "earrings",
            "bracelet",
            "watch",
            "rings",
            "necklace",
        ],
    },
    "Warm": {
        "required": ["base", "bottom", "feet"],
        "pick_one": [],
        "suggested": ["accent"],  # accessories complete the look in any weather
        "optional": ["mid"],  # light cardigan maybe
        "excluded": ["outer"],  # no heavy jackets
        "accent_preferred_subcategories": [
            "sunglasses",
            "belt",
            "suspenders",
            "jewelry",
            "earrings",
            "bracelet",
            "watch",
            "rings",
            "necklace",
            "backpack",
            "tote_bag",
            "crossbody_bag",
            "messenger_bag",
            "handbag",
            "clutch",
            "satchel",
            "briefcase",
        ],
    },
    "Mild": {
        "required": ["base", "bottom", "feet"],
        "pick_one": [],
        "suggested": ["accent"],  # accessories expected in styled outfits
        "optional": ["under", "mid", "outer"],  # any combo works
        "excluded": [],
        "accent_preferred_subcategories": [
            "jewelry",
            "earrings",
            "bracelet",
            "watch",
            "rings",
            "necklace",
            "belt",
            "suspenders",
            "sunglasses",
            "scarf",
            "backpack",
            "tote_bag",
            "crossbody_bag",
            "messenger_bag",
            "handbag",
            "clutch",
            "satchel",
            "briefcase",
        ],
    },
    "Cool": {
        "required": ["base", "bottom", "feet"],
        "pick_one": [],
        "suggested": ["outer", "accent"],  # strongly recommend outer layer + accessory
        "optional": ["under", "mid"],
        "excluded": [],
        "accent_preferred_subcategories": [
            "scarf",
            "necklace",
            "belt",
            "suspenders",
            "watch",
            "bracelet",
            "rings",
            "jewelry",
            "earrings",
            "hat",
            "cap",
            "beanie",
            "fedora",
            "backpack",
            "tote_bag",
            "crossbody_bag",
            "messenger_bag",
            "handbag",
            "clutch",
            "satchel",
            "briefcase",
        ],
    },
    "Cold": {
        "required": ["base", "outer", "bottom", "feet"],
        "pick_one": [],
        "suggested": ["mid", "accent"],  # sweater under coat, scarf/gloves
        "optional": ["under"],  # thermal underneath
        "excluded": [],
        "accent_preferred_subcategories": [
            "scarf",
            "tie",
            "necklace",
            "hat",
            "cap",
            "beanie",
            "fedora",
            "gloves",
            "mittens",
            "watch",
            "bracelet",
            "rings",
            "jewelry",
            "earrings",
            "belt",
            "backpack",
            "tote_bag",
            "crossbody_bag",
            "messenger_bag",
            "handbag",
            "clutch",
            "satchel",
            "briefcase",
        ],
    },
}

# Layer order for saving/rendering full outfits (innermost → outermost)
# Includes bottom_under which is an outfit_items role (not a closet_items position)
OUTFIT_LAYER_DISPLAY_ORDER: list[str] = [
    "under",
    "base",
    "mid",
    "outer",  # upper body, innermost first
    "bottom",
    "bottom_under",
    "full",  # lower body
    "feet",  # shoes
    "accent",  # accessories last
]

# Layer order for item-level sorting (only valid layer_position values, no roles)
LAYER_DISPLAY_ORDER: list[str] = [
    "under",
    "base",
    "mid",
    "outer",
    "bottom",
    "full",
    "feet",
    "accent",
]


# =============================================================================
# RUNTIME VALIDATION
# =============================================================================

# Canonical categories (FASHN-native singular)
CANONICAL_CATEGORIES = frozenset(CLOTHING_TAXONOMY.keys())

# Startup assertion: validate taxonomy is well-formed
# NOTE: We use exact equality (not subset) to force conscious decisions
# when adding categories. This prevents accidental drift (e.g., adding "tops" plural).
#
# TO ADD A NEW CATEGORY:
#   1. Add to CLOTHING_TAXONOMY dict above
#   2. Update this assertion set
#   3. Update DB CHECK constraint in migration script
#   4. Update CATEGORY_DISPLAY_MAPPING for UI
#   5. Update CI DEPRECATED_TERMS if replacing an old category
#
assert {"top", "pants", "dress", "skirt", "shoes", "bag", "accessories"} == CANONICAL_CATEGORIES, (
    "CLOTHING_TAXONOMY keys must match canonical FASHN-native categories"
)


def validate_category(category: str) -> bool:
    """Check if category is in canonical set"""
    return category in CANONICAL_CATEGORIES


def normalize_category_name(category: str, strict: bool = True) -> str | None:
    """
    Normalize category names to canonical FASHN-native singular.

    Handles legacy inputs:
    - "upper_clothes" → "top" (SegFormer legacy)
    - "dresses" → "dress" (plural)
    - "skirts" → "skirt" (plural)
    - "bags" → "bag" (plural)
    - "tops" → "top" (common human input)
    - "bottoms" → "pants" (common human input)
    - "shoe" → "shoes" (singular variant)

    Args:
        category: Category name to normalize
        strict: Behavior on unknown categories:
                - True (default): Raise ValueError (use for DB writes)
                - False: Return None (use for lenient preview endpoints)

    Returns:
        Canonical category name, or None if strict=False and unknown

    Raises:
        ValueError: If strict=True and category is unknown
    """
    import logging

    logger = logging.getLogger(__name__)

    NORMALIZATION_MAP = {
        # Legacy SegFormer terms
        "upper_clothes": "top",
        # Plural variants (internal/legacy)
        "dresses": "dress",
        "skirts": "skirt",
        "bags": "bag",
        # Common human inputs / LLM outputs
        "tops": "top",  # Plural from user/LLM
        "bottoms": "pants",  # Display name → canonical
        "shoe": "shoes",  # Singular variant
        # Already canonical (pass-through)
        "top": "top",
        "pants": "pants",
        "dress": "dress",
        "skirt": "skirt",
        "shoes": "shoes",
        "bag": "bag",
        "accessories": "accessories",
    }

    normalized = NORMALIZATION_MAP.get(category.lower())

    if not normalized:
        if strict:
            # For DB writes: fail hard to prevent drift
            raise ValueError(f"Unknown category '{category}'. Valid categories: {CANONICAL_CATEGORIES}")
        else:
            # For preview endpoints: lenient (return None)
            logger.warning(f"Unknown category '{category}', returning None")
            return None

    if not validate_category(normalized):
        raise ValueError(f"Normalized category '{normalized}' not in CANONICAL_CATEGORIES")

    return normalized
