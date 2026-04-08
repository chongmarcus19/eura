"""
Color utility functions for styling profile system.

Shared color comparison logic used across scoring and generation modules.
Extracted to avoid circular imports between scoring.py and generation.py.
"""

import math

# ── Color name → CIE Lab lookup table (common fashion colors) ───────────────
# Lab values approximated from standard sRGB conversions.
# Format: (L*, a*, b*)
COLOR_NAME_TO_LAB = {
    # Neutrals
    "black": (0, 0, 0),
    "white": (100, 0, 0),
    "gray": (53, 0, 0),
    "grey": (53, 0, 0),
    "charcoal": (25, 0, 0),
    "cream": (95, -2, 10),
    "ivory": (97, -1, 8),
    "off-white": (93, -1, 5),
    "beige": (86, 2, 17),
    "tan": (72, 8, 25),
    # Blues
    "blue": (32, 79, -108),
    "navy": (15, 18, -45),
    "cobalt": (35, 30, -75),
    "royal blue": (30, 55, -95),
    "sky blue": (70, -10, -30),
    "light blue": (75, -10, -25),
    "dark blue": (18, 20, -50),
    "indigo": (20, 30, -60),
    "baby blue": (80, -8, -18),
    # Greens
    "green": (46, -52, 40),
    "olive": (52, -10, 30),
    "forest": (30, -35, 25),
    "sage": (60, -12, 12),
    "mint": (78, -30, 8),
    "emerald": (42, -55, 25),
    "hunter": (25, -30, 18),
    "khaki": (68, -2, 25),
    # Browns
    "brown": (40, 18, 30),
    "camel": (65, 10, 30),
    "cognac": (48, 22, 35),
    "chocolate": (30, 15, 25),
    "coffee": (35, 12, 22),
    "rust": (42, 35, 40),
    "terracotta": (50, 30, 35),
    # Reds
    "red": (53, 80, 67),
    "burgundy": (25, 35, 15),
    "maroon": (25, 32, 12),
    "wine": (28, 35, 10),
    "crimson": (40, 65, 40),
    "cherry": (35, 55, 25),
    "scarlet": (48, 72, 55),
    # Pinks
    "pink": (75, 35, 5),
    "blush": (82, 18, 8),
    "rose": (60, 40, 10),
    "coral": (62, 45, 35),
    "salmon": (68, 35, 25),
    "fuchsia": (55, 80, -15),
    "magenta": (50, 75, -20),
    # Purples
    "purple": (30, 55, -50),
    "violet": (35, 60, -55),
    "plum": (32, 40, -30),
    "lavender": (75, 18, -22),
    "lilac": (70, 22, -25),
    "mauve": (60, 25, -10),
    # Oranges
    "orange": (68, 45, 65),
    "peach": (80, 18, 25),
    "tangerine": (65, 50, 60),
    # Yellows
    "yellow": (95, -15, 85),
    "gold": (75, 5, 55),
    "mustard": (68, 5, 55),
    "lemon": (92, -18, 75),
    # Multi
    "multicolor": None,
    "multi-color": None,
    "rainbow": None,
    "colorful": None,
}


def delta_e_ciede2000(lab1: tuple, lab2: tuple) -> float:
    """Calculate CIEDE2000 color difference between two CIE Lab colors.

    Simplified implementation covering the core perceptual weighting.
    Returns a value where 0 = identical, ~2.3 = just noticeable difference,
    and values > 50 indicate very different colors.
    """
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2

    # Step 1: Calculate Cab, hab
    C1 = math.sqrt(a1**2 + b1**2)
    C2 = math.sqrt(a2**2 + b2**2)
    C_avg = (C1 + C2) / 2.0

    G = 0.5 * (1.0 - math.sqrt(C_avg**7 / (C_avg**7 + 25.0**7)))
    a1p = a1 * (1.0 + G)
    a2p = a2 * (1.0 + G)

    C1p = math.sqrt(a1p**2 + b1**2)
    C2p = math.sqrt(a2p**2 + b2**2)

    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360

    # Step 2: Calculate delta values
    dLp = L2 - L1
    dCp = C2p - C1p

    if C1p * C2p == 0:
        dhp = 0.0
    elif abs(h2p - h1p) <= 180:
        dhp = h2p - h1p
    elif h2p - h1p > 180:
        dhp = h2p - h1p - 360
    else:
        dhp = h2p - h1p + 360

    dHp = 2.0 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2.0))

    # Step 3: Calculate CIEDE2000 weighting functions
    Lp_avg = (L1 + L2) / 2.0
    Cp_avg = (C1p + C2p) / 2.0

    if C1p * C2p == 0:
        hp_avg = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hp_avg = (h1p + h2p) / 2.0
    elif h1p + h2p < 360:
        hp_avg = (h1p + h2p + 360) / 2.0
    else:
        hp_avg = (h1p + h2p - 360) / 2.0

    T = (
        1.0
        - 0.17 * math.cos(math.radians(hp_avg - 30))
        + 0.24 * math.cos(math.radians(2 * hp_avg))
        + 0.32 * math.cos(math.radians(3 * hp_avg + 6))
        - 0.20 * math.cos(math.radians(4 * hp_avg - 63))
    )

    SL = 1.0 + 0.015 * (Lp_avg - 50) ** 2 / math.sqrt(20 + (Lp_avg - 50) ** 2)
    SC = 1.0 + 0.045 * Cp_avg
    SH = 1.0 + 0.015 * Cp_avg * T

    RT_term = math.sqrt(Cp_avg**7 / (Cp_avg**7 + 25.0**7))
    d_theta = 30.0 * math.exp(-(((hp_avg - 275) / 25.0) ** 2))
    RC = 2.0 * RT_term
    RT = -math.sin(math.radians(2 * d_theta)) * RC

    dE = math.sqrt((dLp / SL) ** 2 + (dCp / SC) ** 2 + (dHp / SH) ** 2 + RT * (dCp / SC) * (dHp / SH))
    return dE


def color_perceptual_similarity(color1: str, color2: str) -> float:
    """Return a 0-1 similarity score using CIEDE2000 perceptual distance.

    Falls back to categorical matching for unknown color names.
    1.0 = identical, 0.0 = maximally different.
    """
    c1 = color1.lower().strip()
    c2 = color2.lower().strip()

    if c1 == c2:
        return 1.0

    lab1 = COLOR_NAME_TO_LAB.get(c1)
    lab2 = COLOR_NAME_TO_LAB.get(c2)

    if lab1 is None or lab2 is None:
        # Fallback to categorical matching
        return 1.0 if colors_similar(c1, c2) else 0.0

    de = delta_e_ciede2000(lab1, lab2)
    # Map Delta-E to 0-1 similarity: de=0 → 1.0, de≥50 → 0.0
    return max(0.0, 1.0 - de / 50.0)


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
        "neutrals": {"black", "white", "gray", "grey", "charcoal", "cream", "ivory", "off-white", "beige", "tan"},
        "blues": {"blue", "navy", "cobalt", "royal blue", "sky blue", "light blue", "dark blue", "indigo"},
        "greens": {"green", "olive", "forest", "sage", "mint", "emerald", "hunter", "khaki"},
        "browns": {"brown", "tan", "camel", "cognac", "chocolate", "coffee", "rust", "terracotta"},
        "reds": {"red", "burgundy", "maroon", "wine", "crimson", "cherry", "scarlet"},
        "pinks": {"pink", "blush", "rose", "coral", "salmon", "fuchsia", "magenta"},
        "purples": {"purple", "violet", "plum", "lavender", "lilac", "mauve"},
        "oranges": {"orange", "rust", "terracotta", "peach", "coral", "tangerine"},
        "yellows": {"yellow", "gold", "mustard", "lemon", "cream"},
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
