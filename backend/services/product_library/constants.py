"""
Shared constants for the product library and inspo pipeline.

Single source of truth for aesthetic taxonomies. Adding a new aesthetic
means adding it here AND adding companion entries to:
  - methods/generation/inspo.py (_AESTHETIC_VIBES, _AESTHETIC_FORMALITY,
    _AESTHETIC_PALETTES, _AESTHETIC_ROTATIONS)
  - optionally AESTHETIC_ADJACENCY below for natural-neighbor behavior

Previously scattered across tagger.py, inspo.py, gap_mapper.py, and
discovery.py — consolidated so forgetting any one place no longer
silently breaks scoring/tagging for the new aesthetic.
"""

from __future__ import annotations

# The 9 aesthetic taxonomies Eura supports. Mirrors onboarding StyleStep
# and style_dna tags so user prefs and product tags match cleanly.
ALLOWED_AESTHETICS: list[str] = [
    "minimalist",
    "streetwear",
    "classic",
    "bohemian",
    "edgy",
    "preppy",
    "athleisure",
    "rugged",
    "smart-casual",
]

# Which aesthetics share enough DNA that items from one can work in outfits
# targeting the other. Used for:
#   1. Mild aesthetic boost (+0.05) instead of full penalty in scoring
#   2. Style stretch rotation — push users toward adjacent aesthetics
#   3. Widening inspo discovery pool to include adjacent items
AESTHETIC_ADJACENCY: dict[str, set[str]] = {
    "minimalist": {"classic", "smart-casual"},
    "streetwear": {"edgy", "athleisure"},
    "classic": {"preppy", "smart-casual", "minimalist"},
    "bohemian": {"rugged"},
    "edgy": {"streetwear", "rugged"},
    "preppy": {"classic", "smart-casual"},
    "athleisure": {"streetwear", "rugged"},
    "rugged": {"edgy", "athleisure", "bohemian"},
    "smart-casual": {"classic", "preppy", "minimalist"},
}
