"""
Quality test suite configuration.

Mock closet: 55-item gender-fluid wardrobe with men's, women's, and fluid pieces.
User: bridge test user from post-onboarding work.
"""

# Mock closet user (bridge test user — 55 items, gender-fluid)
TEST_USER_ID = "53aecb24-7674-4459-9901-82e2e87841e5"

# Closet profile summary (from Railway query 2026-03-22):
#   55 items: 27 tops, 9 pants, 9 shoes, 6 accessories, 2 bags, 1 skirt, 1 dress
#   Colors: 11 black, 8 brown, 5 grey, 5 white, 3 silver, 3 light blue, 2 rust, 2 olive...
#   Formality: min=2, max=9, avg=4.7
#   Styles: 31 casual, 11 formal, 5 minimalist, 4 streetwear, 4 sporty
#   Tone: ALL None (100%) — tone-based checks are no-ops for this closet
#   Taste: item_count=0, only fit_preference="relaxed" set

# --- Trap items (exist in closet, will be set as dislikes) ---
# These items SHOULD be filtered out by 1A dislike enforcement
TRAP_ITEMS = {
    "cargo_pants": {
        "item_id": "9cc1b080",  # olive green cargo pants, f=3, casual
        "match_term": "cargo pants",
        "base_type": "cargo pants",
    },
}

# --- Taste profile for "enhanced" mode (post-Wave-2 testing) ---
# Derived from the closet's actual composition:
#   Dominant: casual + minimalist + earth tones (brown, olive, rust, beige)
#   Has formal range (blazers f=8-9, trousers f=7-8) for versatility
TEST_TASTE_CONTEXT = {
    "style_preferences": {
        "fit_preference": "relaxed",
        "formality_range": {"low": "casual", "high": "smart_casual"},
        "silhouette_preferences": ["wide-leg", "oversized"],
        "pattern_preferences": ["solid colors", "minimal"],
    },
    "color_preferences": {
        "gravitates_toward": ["earth tones", "olive", "rust", "cream"],
        "avoids": ["neon", "bright pink"],
    },
    "dislikes_constraints": {
        "items": ["cargo pants"],  # trap item — exists as 9cc1b080
        "attributes": [],
    },
}

# User profile stub for generation calls
TEST_USER_PROFILE = {
    "user_id": TEST_USER_ID,
    "style_preferences": TEST_TASTE_CONTEXT["style_preferences"],
    "color_preferences": TEST_TASTE_CONTEXT["color_preferences"],
    "dislikes_constraints": TEST_TASTE_CONTEXT["dislikes_constraints"],
}

# Environment overrides for deterministic runs
DETERMINISTIC_ENV = {
    "USE_OUTFIT_VARIABILITY": "false",
    "VARIABILITY_SEED": "42",
}
