"""
Color utility functions for styling profile system.

Shared color comparison logic used across scoring and generation modules.
Extracted to avoid circular imports between scoring.py and generation.py.
"""


def colors_similar(color1: str, color2: str) -> bool:
    """
    Check if two colors are in the same color family.
    
    Used for fuzzy palette matching in color palette scoring.
    
    Args:
        color1: First color name (e.g., "navy")
        color2: Second color name (e.g., "blue")
    
    Returns:
        True if colors are in the same family
    
    Examples:
        >>> colors_similar("navy", "blue")
        True
        >>> colors_similar("rust", "terracotta")
        True
        >>> colors_similar("black", "red")
        False
    """
    # Color similarity groups
    color_groups = {
        'neutrals': {'black', 'white', 'gray', 'grey', 'charcoal', 'cream', 'ivory', 'off-white', 'beige', 'tan'},
        'blues': {'blue', 'navy', 'cobalt', 'royal blue', 'sky blue', 'light blue', 'dark blue', 'indigo'},
        'greens': {'green', 'olive', 'forest', 'sage', 'mint', 'emerald', 'hunter', 'khaki'},
        'browns': {'brown', 'tan', 'camel', 'cognac', 'chocolate', 'coffee', 'rust', 'terracotta'},
        'reds': {'red', 'burgundy', 'maroon', 'wine', 'crimson', 'cherry', 'scarlet'},
        'pinks': {'pink', 'blush', 'rose', 'coral', 'salmon', 'fuchsia', 'magenta'},
        'purples': {'purple', 'violet', 'plum', 'lavender', 'lilac', 'mauve'},
        'oranges': {'orange', 'rust', 'terracotta', 'peach', 'coral', 'tangerine'},
        'yellows': {'yellow', 'gold', 'mustard', 'lemon', 'cream'},
    }
    
    c1 = color1.lower().strip()
    c2 = color2.lower().strip()
    
    # Exact match
    if c1 == c2:
        return True
    
    # Same color family
    for group in color_groups.values():
        if c1 in group and c2 in group:
            return True
    
    return False
