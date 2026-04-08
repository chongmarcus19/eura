"""Map closet gaps to search queries and hypothetical items."""

STARTER_ESSENTIALS = [
    {
        "label": "White T-Shirt",
        "query": "white t-shirt mens",
        "hypothetical": {
            "category": "top",
            "color": "white",
            "formality": 3,
            "vibes": ["casual"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "cotton",
            "baseType": "t-shirt",
        },
    },
    {
        "label": "Black Pants",
        "query": "black slim pants mens",
        "hypothetical": {
            "category": "pants",
            "color": "black",
            "formality": 5,
            "vibes": ["versatile"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "cotton",
            "baseType": "pants",
        },
    },
    {
        "label": "Jeans",
        "query": "blue jeans mens slim",
        "hypothetical": {
            "category": "pants",
            "color": "blue",
            "formality": 3,
            "vibes": ["casual"],
            "tone": "cool",
            "pattern": "solid",
            "material": "denim",
            "baseType": "jeans",
        },
    },
    {
        "label": "Versatile Sneakers",
        "query": "white sneakers mens casual",
        "hypothetical": {
            "category": "shoes",
            "color": "white",
            "formality": 3,
            "vibes": ["casual"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "leather",
            "baseType": "sneakers",
        },
    },
    {
        "label": "Neutral Jacket",
        "query": "navy bomber jacket mens",
        "hypothetical": {
            "category": "top",
            "color": "navy",
            "formality": 4,
            "vibes": ["casual"],
            "tone": "cool",
            "pattern": "solid",
            "material": "polyester",
            "baseType": "jacket",
        },
    },
]


def map_gap_to_query(gap: dict) -> str:
    category = gap.get("category", "")
    recommendations = gap.get("recommendations", [])
    description = gap.get("description", "")

    if recommendations:
        return f"{recommendations[0]} clothing"
    if category and category != "all":
        return f"{category} clothing essential"
    return description[:50] if description else "wardrobe essential"


def gap_to_hypothetical(gap: dict) -> dict:
    category = gap.get("category", "top")
    recs = gap.get("recommendations", [])
    first_rec = recs[0].lower() if recs else ""

    color = "neutral"
    for c in ["white", "black", "blue", "navy", "gray", "brown", "beige"]:
        if c in first_rec:
            color = c
            break

    formality = 5
    if any(w in first_rec for w in ["casual", "t-shirt", "sneaker", "jeans"]):
        formality = 3
    elif any(w in first_rec for w in ["formal", "dress", "blazer"]):
        formality = 7

    cat_map = {
        "tops": "top",
        "bottoms": "pants",
        "top": "top",
        "pants": "pants",
        "shoes": "shoes",
        "dress": "dress",
    }
    mapped_cat = cat_map.get(category, "top")

    return {
        "category": mapped_cat,
        "color": color,
        "formality": formality,
        "vibes": ["versatile"],
        "tone": "neutral",
        "pattern": "solid",
        "material": "cotton",
        "baseType": first_rec.split()[-1] if first_rec else mapped_cat,
    }


def get_starter_essentials(next_purchases: list, gender: str = "male") -> list:
    suffix = "womens" if gender == "female" else "mens"
    essentials = []
    for item in STARTER_ESSENTIALS:
        query = item["query"].replace("mens", suffix)
        essentials.append({**item, "query": query})
    return essentials[:5]
