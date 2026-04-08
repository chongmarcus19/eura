"""
TOON (Token-Oriented Object Notation) encoding utilities for LLM prompts.

Converts structured data to TOON format before embedding in OpenAI prompts,
reducing token usage by 30-60% on structured/tabular data.

Usage:
    from utils.toon_encoder import toon_encode, format_items_toon

    # Generic encoding
    toon_str = toon_encode({"key": "value", "items": [...]})

    # Format closet/outfit items for prompts
    items_text = format_items_toon(items_list)
"""

import logging
from typing import Any

logger = logging.getLogger(__name__)

try:
    from toon import encode as _toon_encode

    TOON_AVAILABLE = True
except ImportError:
    TOON_AVAILABLE = False
    logger.warning("python-toon not installed, falling back to JSON encoding")


def toon_encode(data: Any) -> str:
    """Encode data to TOON format, falling back to JSON if unavailable."""
    if TOON_AVAILABLE:
        try:
            return _toon_encode(data)
        except Exception as e:
            logger.warning(f"TOON encoding failed, falling back to JSON: {e}")
    import json

    return json.dumps(data, indent=2, default=str)


def format_items_toon(items: list[dict]) -> str:
    """
    Format a list of clothing items for LLM prompt inclusion using TOON.

    Extracts structured fields from items and their semantic_data,
    then encodes as a TOON table for maximum token efficiency.

    Args:
        items: List of item dicts with category, color, style, semantic_data

    Returns:
        TOON-formatted string ready for prompt embedding
    """
    rows = []
    for item in items:
        semantic = item.get("semantic_data", {})
        row = {
            "name": semantic.get("display_name", item.get("category", "Unknown")),
            "category": item.get("category", "Unknown"),
            "color": item.get("color", semantic.get("color", "Unknown")),
            "style": item.get("style", semantic.get("style", "Unknown")),
            "material": semantic.get("material", "Unknown"),
            "pattern": semantic.get("pattern", "Unknown"),
        }
        formality = semantic.get("formality")
        if formality is not None:
            row["formality"] = formality
        vibes = semantic.get("vibes")
        if vibes and isinstance(vibes, list):
            row["vibes"] = vibes
        tone = semantic.get("tone")
        if tone:
            row["tone"] = tone
        seasonality = semantic.get("seasonality")
        if seasonality:
            row["seasonality"] = seasonality
        rows.append(row)

    return toon_encode(rows)


def format_outfit_candidates_toon(candidates: list[dict], occasion: str, season: str, weather: str) -> str:
    """
    Format outfit candidates for batch scoring prompt using TOON.

    Args:
        candidates: List of candidate outfits with item_details
        occasion: Event/occasion context
        season: Season context
        weather: Weather context

    Returns:
        TOON-formatted string for the batch scoring prompt
    """
    outfits = []
    for i, candidate in enumerate(candidates, 1):
        items = candidate.get("item_details", [])
        outfit_items = []
        for item in items:
            semantic = item.get("semantic_data", {})
            entry = {
                "category": item.get("category", "unknown"),
                "color": item.get("color", "unknown"),
                "style": semantic.get("style", "casual"),
                "tone": semantic.get("tone", "neutral"),
            }
            # 4D: Enrich with material, fit, formality, vibes for better LLM judgment
            _material = semantic.get("material", "")
            if _material and isinstance(_material, list):
                _material = _material[0] if _material else ""
            if _material and _material.lower() not in ("unknown", "none", ""):
                entry["material"] = _material
            _fit = semantic.get("fit", "")
            if _fit and _fit.lower() not in ("unknown", "none", ""):
                entry["fit"] = _fit
            _formality = semantic.get("formality")
            if _formality is not None:
                try:
                    entry["formality"] = int(_formality)
                except (ValueError, TypeError):
                    pass  # Skip malformed formality (e.g., "unknown", "7.0")
            _vibes = semantic.get("vibes", [])
            if _vibes and isinstance(_vibes, list):
                entry["vibes"] = _vibes[:2]
            pattern = semantic.get("pattern", "")
            if pattern and pattern.lower() not in ("plain", "solid", "none"):
                entry["pattern"] = pattern
            # Thermal warmth + seasonality: lets the LLM reason about weather fit.
            # Key is "thermal_warmth" (not "warmth") to avoid confusion with color tone warmth.
            _warmth = semantic.get("warmth_rating")
            if _warmth is not None:
                try:
                    entry["thermal_warmth"] = int(_warmth)
                except (ValueError, TypeError):
                    pass
            _seasonality = semantic.get("seasonality", "")
            if _seasonality and str(_seasonality).lower() not in ("all-season", "all", "unknown", "none", ""):
                entry["season"] = _seasonality
            outfit_items.append(entry)
        outfits.append(
            {
                "outfit_number": i,
                "items": outfit_items,
                "embedding_score": round(candidate.get("composite_score", 0), 2),
            }
        )

    payload = {
        "context": {"occasion": occasion, "season": season, "weather": weather},
        "outfits": outfits,
    }
    return toon_encode(payload)
