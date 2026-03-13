"""
Update mock closet items with proper aesthetic tags and enriched vibes.

Maps each item to the onboarding aesthetic options it can serve:
  minimalist, classic, streetwear, bohemian, preppy, romantic, edgy,
  athleisure, rugged, smart-casual, avant-garde

Also updates the `style` field to be more specific where appropriate,
and adds `occasions` to semantic_data.

Run: cd backend && python3 scripts/update_mock_closet_aesthetics.py
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from services.storage.closet_db import ClosetDatabase

db = ClosetDatabase()
MOCK_CLOSET_USER_ID = "53aecb24-7674-4459-9901-82e2e87841e5"

# ---------------------------------------------------------------------------
# Aesthetic mapping per item (by display_name)
# Each item gets: aesthetics (list), updated style, updated vibes
# ---------------------------------------------------------------------------

ITEM_UPDATES = {
    # === MEN'S TOPS ===
    "white t-shirt": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "classic", "streetwear", "athleisure"],
        "vibes": ["minimalist", "clean", "versatile"],
    },
    "light blue shirt": {
        "style": "classic",
        "aesthetics": ["classic", "preppy", "smart-casual"],
        "vibes": ["classic", "sophisticated", "polished"],
    },
    "Nirvana graphic t-shirt": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "edgy"],
        "vibes": ["edgy", "retro", "urban", "bold"],
    },
    "black graphic t-shirt": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "edgy"],
        "vibes": ["urban", "bold", "edgy"],
    },
    "rust henley": {
        "style": "rugged",
        "aesthetics": ["rugged", "bohemian", "classic"],
        "vibes": ["cozy", "rustic", "earthy", "rugged"],
    },
    "light grey hoodie": {
        "style": "athleisure",
        "aesthetics": ["athleisure", "streetwear"],
        "vibes": ["comfortable", "sporty", "casual", "athletic"],
    },
    "green and white striped sweatshirt": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "preppy", "athleisure"],
        "vibes": ["retro", "sporty", "casual", "playful"],
    },
    "dark green sweater": {
        "style": "classic",
        "aesthetics": ["classic", "rugged", "smart-casual", "minimalist"],
        "vibes": ["cozy", "classic", "earthy", "refined"],
    },
    "olive green jacket": {
        "style": "rugged",
        "aesthetics": ["rugged", "streetwear", "bohemian"],
        "vibes": ["utilitarian", "rugged", "earthy", "outdoorsy"],
    },
    "brown jacket": {
        "style": "classic",
        "aesthetics": ["classic", "rugged", "smart-casual"],
        "vibes": ["retro", "classic", "rugged", "warm"],
    },
    "black blazer": {
        "style": "formal",
        "aesthetics": ["classic", "smart-casual", "edgy", "minimalist"],
        "vibes": ["classic", "elegant", "sharp", "polished"],
    },

    # === MEN'S BOTTOMS ===
    "dark blue jeans": {
        "style": "classic",
        "aesthetics": ["classic", "streetwear", "smart-casual", "rugged"],
        "vibes": ["classic", "versatile", "timeless"],
    },
    "khaki jeans": {
        "style": "classic",
        "aesthetics": ["classic", "preppy", "smart-casual", "rugged"],
        "vibes": ["classic", "versatile", "earthy"],
    },
    "navy track pants": {
        "style": "athleisure",
        "aesthetics": ["athleisure", "streetwear"],
        "vibes": ["athletic", "sporty", "casual"],
    },
    "grey trousers": {
        "style": "classic",
        "aesthetics": ["classic", "smart-casual", "minimalist"],
        "vibes": ["classic", "sophisticated", "polished"],
    },

    # === MEN'S SHOES ===
    "white sneakers": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "streetwear", "athleisure", "smart-casual"],
        "vibes": ["minimalist", "clean", "modern"],
    },
    "grey sneakers": {
        "style": "athleisure",
        "aesthetics": ["athleisure", "streetwear"],
        "vibes": ["sporty", "casual", "athletic"],
    },
    "black loafers": {
        "style": "classic",
        "aesthetics": ["classic", "smart-casual", "preppy"],
        "vibes": ["classic", "sophisticated", "polished"],
    },

    # === MEN'S ACCESSORIES ===
    "silver chain necklace": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "edgy"],
        "vibes": ["modern", "edgy", "urban", "bold"],
    },
    "brown leather sling bag": {
        "style": "classic",
        "aesthetics": ["classic", "rugged", "smart-casual"],
        "vibes": ["sleek", "modern", "versatile"],
    },

    # === WOMEN'S TOPS ===
    "black t-shirt": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "edgy", "streetwear", "classic"],
        "vibes": ["minimalist", "classic", "versatile"],
    },
    "rust blouse": {
        "style": "bohemian",
        "aesthetics": ["bohemian", "romantic", "classic"],
        "vibes": ["bohemian", "earthy", "feminine", "warm"],
    },
    "lavender long-sleeve top": {
        "style": "romantic",
        "aesthetics": ["romantic", "minimalist", "preppy"],
        "vibes": ["soft", "feminine", "gentle", "romantic"],
    },
    "grey sweater": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "classic", "smart-casual"],
        "vibes": ["classic", "understated", "clean", "refined"],
    },
    "blue cardigan": {
        "style": "classic",
        "aesthetics": ["classic", "preppy", "smart-casual"],
        "vibes": ["cozy", "classic", "polished"],
    },
    "camel blazer": {
        "style": "classic",
        "aesthetics": ["classic", "smart-casual", "preppy", "minimalist"],
        "vibes": ["classic", "sophisticated", "polished", "refined"],
    },
    "burgundy jacket": {
        "style": "edgy",
        "aesthetics": ["edgy", "streetwear", "bohemian"],
        "vibes": ["chic", "modern", "bold", "statement"],
    },
    "black cropped jacket": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "edgy"],
        "vibes": ["modern", "sleek", "edgy", "urban"],
    },
    "black long sleeve top": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "edgy", "classic"],
        "vibes": ["chic", "versatile", "sleek", "minimalist"],
    },
    "black slip dress": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "romantic", "edgy", "avant-garde"],
        "vibes": ["elegant", "chic", "sleek", "sophisticated"],
    },
    "light blue striped shirt": {
        "style": "classic",
        "aesthetics": ["classic", "preppy", "smart-casual"],
        "vibes": ["classic", "polished", "fresh"],
    },

    # === WOMEN'S BOTTOMS ===
    "navy wide-leg pants": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "classic", "smart-casual"],
        "vibes": ["chic", "modern", "polished"],
    },
    "olive green cargo pants": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "rugged", "bohemian", "edgy"],
        "vibes": ["utilitarian", "rugged", "earthy", "urban"],
    },
    "brown wide-leg trousers": {
        "style": "classic",
        "aesthetics": ["classic", "smart-casual", "bohemian", "romantic"],
        "vibes": ["chic", "sophisticated", "elegant"],
    },
    "black jeans": {
        "style": "edgy",
        "aesthetics": ["edgy", "streetwear", "minimalist", "classic"],
        "vibes": ["versatile", "edgy", "modern", "sleek"],
    },
    "light blue jeans": {
        "style": "classic",
        "aesthetics": ["classic", "bohemian", "preppy"],
        "vibes": ["vintage", "relaxed", "casual", "fresh"],
    },
    "silk skirt": {
        "style": "romantic",
        "aesthetics": ["romantic", "classic", "avant-garde"],
        "vibes": ["elegant", "sophisticated", "feminine", "luxurious"],
    },

    # === WOMEN'S SHOES ===
    "brown suede ankle boot": {
        "style": "bohemian",
        "aesthetics": ["bohemian", "classic", "rugged"],
        "vibes": ["rustic", "chic", "earthy", "bohemian"],
    },
    "black leather flats": {
        "style": "classic",
        "aesthetics": ["classic", "minimalist", "preppy", "smart-casual"],
        "vibes": ["classic", "polished", "clean", "minimalist"],
    },

    # === WOMEN'S ACCESSORIES ===
    "diamond eternity band": {
        "style": "classic",
        "aesthetics": ["classic", "romantic", "minimalist"],
        "vibes": ["luxurious", "elegant", "timeless"],
    },
    "brown leather handbag": {
        "style": "classic",
        "aesthetics": ["classic", "smart-casual", "preppy"],
        "vibes": ["luxurious", "classic", "polished"],
    },

    # === UNISEX ===
    "silver hoop earrings": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "edgy", "bohemian", "streetwear"],
        "vibes": ["elegant", "chic", "modern"],
    },
    "light green button-up shirt": {
        "style": "classic",
        "aesthetics": ["classic", "preppy", "smart-casual", "bohemian"],
        "vibes": ["relaxed", "natural", "fresh"],
    },
    "black sunglasses": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "edgy", "minimalist", "classic"],
        "vibes": ["modern", "chic", "cool"],
    },
    "orange sweatshirt": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "athleisure"],
        "vibes": ["cozy", "vibrant", "bold", "sporty"],
    },
    "white and green sneakers": {
        "style": "athleisure",
        "aesthetics": ["athleisure", "streetwear", "preppy"],
        "vibes": ["retro", "sporty", "casual", "athletic"],
    },
    "brown leather belt": {
        "style": "classic",
        "aesthetics": ["classic", "rugged", "smart-casual", "preppy"],
        "vibes": ["classic", "timeless", "versatile"],
    },
    "grey sweatpants": {
        "style": "athleisure",
        "aesthetics": ["athleisure", "streetwear"],
        "vibes": ["comfortable", "relaxed", "sporty", "athletic"],
    },
    "brown leather boot": {
        "style": "rugged",
        "aesthetics": ["rugged", "classic", "bohemian"],
        "vibes": ["rugged", "classic", "earthy", "outdoorsy"],
    },
    "grey blazer": {
        "style": "classic",
        "aesthetics": ["classic", "smart-casual", "minimalist", "preppy"],
        "vibes": ["classic", "elegant", "polished"],
    },
    "green cap": {
        "style": "streetwear",
        "aesthetics": ["streetwear", "athleisure", "rugged"],
        "vibes": ["relaxed", "sporty", "casual"],
    },
    "beige sweatshirt": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "athleisure", "classic"],
        "vibes": ["minimalist", "comfortable", "clean", "neutral"],
    },
    # Second instances (same display_name, different item_id)
    "white tank top": {
        "style": "minimalist",
        "aesthetics": ["minimalist", "romantic", "athleisure", "bohemian"],
        "vibes": ["minimalist", "clean", "simple", "fresh"],
    },
}


def update_items():
    items = db.get_user_items(MOCK_CLOSET_USER_ID)
    updated = 0
    skipped = 0

    for item in items:
        sd = item.get("semantic_data", {}) or {}
        display_name = sd.get("display_name", "")

        if display_name not in ITEM_UPDATES:
            print(f"  SKIP: {display_name} (no mapping)")
            skipped += 1
            continue

        updates = ITEM_UPDATES[display_name]
        new_style = updates.get("style", item.get("style"))
        new_aesthetics = updates.get("aesthetics", [])
        new_vibes = updates.get("vibes", sd.get("vibes", []))

        # Update semantic_data
        sd["aesthetics"] = new_aesthetics
        sd["vibes"] = new_vibes

        # Write to DB
        item_id = str(item["item_id"])
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE closet_items
                SET style = %s,
                    semantic_data = %s
                WHERE item_id = %s AND user_id = %s
                """,
                (new_style, __import__("json").dumps(sd), item_id, MOCK_CLOSET_USER_ID),
            )

        print(f"  OK: {display_name:<40} style={new_style:<15} aesthetics={new_aesthetics}")
        updated += 1

    print(f"\nDone: {updated} updated, {skipped} skipped")


if __name__ == "__main__":
    print("Updating mock closet aesthetic tags...\n")
    update_items()

    # Verify
    print("\n--- Verification ---")
    items = db.get_user_items(MOCK_CLOSET_USER_ID)
    from collections import Counter
    style_dist = Counter()
    aesthetic_dist = Counter()
    for item in items:
        sd = item.get("semantic_data", {}) or {}
        style_dist[item.get("style", "?")] += 1
        for a in sd.get("aesthetics", []):
            aesthetic_dist[a] += 1

    print(f"\nStyle distribution: {dict(style_dist.most_common())}")
    print(f"\nAesthetic coverage:")
    for aesthetic, count in sorted(aesthetic_dist.items(), key=lambda x: -x[1]):
        print(f"  {aesthetic:<15} {count} items")
