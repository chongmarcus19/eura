"""
Shared constants for the controller package.
Avoids duplication between image_processing.py and closet_handlers.py.
"""

# Jewelry types — route to CLIPSeg instead of FASHN (too small for segmentation)
JEWELRY_TYPES = frozenset(
    {
        "necklace",
        "rings",
        "bracelet",
        "watch",
        "jewelry",
        "earrings",
        "ring",
        "chain",
    }
)

# Closet item filters — which categories/types are saved to DB
ALLOWED_CATEGORIES = frozenset({"top", "pants", "shoes", "accessories"})
EXCLUDED_BASE_TYPES = frozenset(
    {
        "bag",
        "tights",
        "clothing item",
        "accessory",
        "scarf",
        "belt",
    }
)

# Comparison/reference keywords — used by rating and generation handlers
RATING_COMPARISON_KEYWORDS = (
    "match",
    "compare",
    "like this",
    "similar to",
    "versus",
    "vs",
    "against",
    "fit this",
    "work for",
    "work for this",
    "vibe",
)

GENERATION_COMPARISON_KEYWORDS = (
    "like this",
    "similar to",
    "match this",
    "inspired by",
    "like the",
    "from this",
    "based on",
    "matching",
)

# Category inference from natural language — shared by rejection + refine handlers
CATEGORY_KEYWORDS = {
    "top": ["shirt", "top", "hoodie", "sweater", "blouse", "tee", "t-shirt", "polo"],
    "pants": ["pants", "jeans", "trousers", "shorts", "bottoms", "chinos", "slacks"],
    "shoes": ["shoes", "sneakers", "boots", "footwear", "heels", "sandals", "loafers", "flats"],
    "dress": ["dress", "gown", "romper", "jumpsuit"],
    "skirt": ["skirt"],
    "outerwear": ["coat", "jacket", "blazer", "cardigan", "parka", "vest"],
    "bag": ["bag", "handbag", "purse", "tote", "clutch", "backpack", "sling bag"],
    "accessories": [
        "accessory",
        "accessories",
        "hat",
        "cap",
        "scarf",
        "belt",
        "watch",
        "jewelry",
        "necklace",
        "earring",
        "bracelet",
        "ring",
        "tie",
        "glasses",
        "sunglasses",
    ],
}
