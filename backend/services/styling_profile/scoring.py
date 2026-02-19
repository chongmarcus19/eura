"""
Styling Profile Scoring Module

Pure functions for scoring outfit items against user's styling profile.
All functions are stateless and have no side effects (no DB, no LLM calls).

Phase 2: Scoring Integration
Phase 2.5: Taste Profile Integration (Pinterest onboarding signals)
"""

from typing import Dict, Optional, List
from .color_utils import colors_similar


# =============================================================================
# SEASON CONSTRAINT TABLES
# =============================================================================

# Loudness ranges by color season (from spec Section 3.3)
SEASON_LOUDNESS_RANGE = {
    "Soft Autumn": (2, 6),
    "Soft Summer": (2, 5),
    "Bright Winter": (4, 9),
    "Bright Spring": (5, 10),
    "Clear Spring": (4, 8),
    "Deep Autumn": (3, 7),
    "Deep Winter": (3, 8),
    "Light Spring": (4, 7),
    "Light Summer": (3, 6),
    "Warm Spring": (4, 8),
    "Warm Autumn": (3, 7),
    "Cool Summer": (2, 6),
    "Cool Winter": (3, 8),
}

# Natural contrast level by color season (from spec Section 3.5)
SEASON_CONTRAST = {
    "Soft Autumn": 3.0,
    "Soft Summer": 2.5,
    "Bright Winter": 9.0,
    "Bright Spring": 8.0,
    "Clear Spring": 7.5,
    "Deep Autumn": 6.0,
    "Deep Winter": 8.5,
    "Light Spring": 5.0,
    "Light Summer": 4.0,
    "Warm Spring": 6.5,
    "Warm Autumn": 5.5,
    "Cool Summer": 4.5,
    "Cool Winter": 7.0,
}

# =============================================================================
# KEYWORD SETS (aligned with DialInitializer for consistency)
# =============================================================================

STRUCTURED_ITEM_SIGNALS = {'tailored', 'fitted', 'slim', 'formal', 'blazer', 'structured'}
RELAXED_ITEM_SIGNALS = {'oversized', 'relaxed', 'loose', 'casual', 'comfortable', 'slouchy'}

CLASSIC_ITEM_VIBES = {'classic', 'timeless', 'traditional', 'elegant', 'preppy', 'heritage'}
EXPERIMENTAL_ITEM_VIBES = {'streetwear', 'edgy', 'avant-garde', 'statement', 'trendy', 'modern'}

NEUTRAL_COLORS = {
    'black', 'white', 'gray', 'grey', 'navy', 'beige', 
    'cream', 'tan', 'brown', 'charcoal', 'ivory'
}

# =============================================================================
# FIT PREFERENCE SCORING
# =============================================================================

# Category to fit group mapping
CATEGORY_TO_FIT_GROUP = {
    # Tops
    'top': 'tops', 'shirt': 'tops', 'blouse': 'tops',
    't-shirt': 'tops', 'tee': 'tops', 'sweater': 'tops',
    'hoodie': 'tops', 'polo': 'tops', 'henley': 'tops',
    'tank': 'tops', 'cardigan': 'tops',
    'jacket': 'tops', 'blazer': 'tops', 'coat': 'tops',
    # Bottoms
    'pants': 'bottoms', 'jeans': 'bottoms', 'trousers': 'bottoms',
    'shorts': 'bottoms', 'skirt': 'bottoms', 'chinos': 'bottoms',
    'bottoms': 'bottoms',
}

# Fit conflict matrix: (preferred, actual) -> score
FIT_SCORES = {
    ('slim', 'slim'): 1.0,
    ('slim', 'fitted'): 1.0,       # fitted ≈ slim
    ('slim', 'tailored'): 1.0,     # tailored ≈ slim
    ('slim', 'regular'): 0.7,      # one step away
    ('slim', 'oversized'): 0.3,    # strong conflict
    ('slim', 'relaxed'): 0.3,      # strong conflict
    ('slim', 'loose'): 0.3,        # strong conflict
    ('regular', 'slim'): 0.7,
    ('regular', 'fitted'): 0.7,
    ('regular', 'tailored'): 0.7,
    ('regular', 'regular'): 1.0,
    ('regular', 'oversized'): 0.7,
    ('regular', 'relaxed'): 0.7,
    ('regular', 'loose'): 0.7,
    ('oversized', 'slim'): 0.3,    # strong conflict
    ('oversized', 'fitted'): 0.3,  # strong conflict
    ('oversized', 'tailored'): 0.3,
    ('oversized', 'regular'): 0.7, # one step away
    ('oversized', 'oversized'): 1.0,
    ('oversized', 'relaxed'): 1.0, # relaxed ≈ oversized
    ('oversized', 'loose'): 1.0,   # loose ≈ oversized
}


# =============================================================================
# SCORING FUNCTIONS
# =============================================================================

def score_personal_color_palette(
    item_semantic_data: Dict,
    color_palette: Dict
) -> float:
    """
    Score 0.0-1.0: how well item color matches user's biological color palette.

    Args:
        item_semantic_data: Item's semantic_data dict. Expected fields:
            - color (str): primary color, e.g. "navy", "rust"
            - secondary_color (str, optional): secondary color
            - tone (str, optional): "warm", "cool", "neutral"
        color_palette: User's biological palette from selfie analysis:
            - season (str): e.g. "Soft Autumn"
            - best_colors (list[str]): flattering colors
            - avoid_colors (list[str]): unflattering colors
            - undertone (str): "warm", "cool", "neutral"

    Returns:
        float 0.0-1.0:
        - 1.0: item color is in best_colors (exact match)
        - 0.85: item color is in same color family as a best_color
        - 0.65: item is a safe neutral for this season
        - 0.6: item tone matches undertone but no specific color match
        - 0.5: no data / unknown color (neutral default)
        - 0.35: item tone mismatches undertone
        - 0.2: item color is in same family as an avoid_color
        - 0.1: item color is in avoid_colors (exact match)

    Graceful degradation:
        - No color_palette → 0.5
        - No item color → 0.5
        - Empty best_colors/avoid_colors → 0.5
    """
    # Graceful: no palette
    if not color_palette:
        return 0.5
    
    # Extract item colors
    item_color = item_semantic_data.get('color', '').lower().strip()
    item_secondary = item_semantic_data.get('secondary_color', '').lower().strip()
    item_tone = item_semantic_data.get('tone', '').lower().strip()
    
    # Graceful: no item color
    if not item_color:
        return 0.5
    
    # Extract palette data
    best_colors = [c.lower().strip() for c in color_palette.get('best_colors', [])]
    avoid_colors = [c.lower().strip() for c in color_palette.get('avoid_colors', [])]
    palette_undertone = color_palette.get('undertone', '').lower().strip()
    season = color_palette.get('season', '')
    
    # Graceful: empty palette
    if not best_colors and not avoid_colors:
        return 0.5
    
    # 1. Check exact match in best_colors
    if item_color in best_colors:
        return 1.0
    
    # 2. Check color family match with best_colors
    for best in best_colors:
        if colors_similar(item_color, best):
            return 0.85
    
    # 3. Check exact match in avoid_colors
    if item_color in avoid_colors:
        return 0.1
    
    # 4. Check color family match with avoid_colors
    for avoid in avoid_colors:
        if colors_similar(item_color, avoid):
            return 0.2
    
    # 5. Check if it's a safe neutral color
    if item_color in NEUTRAL_COLORS:
        # Some seasons can't wear pure black/white well
        if season.startswith("Soft") and item_color in ["black", "bright white"]:
            return 0.5  # Not ideal but acceptable
        else:
            return 0.65  # Generally safe neutral
    
    # 6. Tone matching (when no specific color match found)
    if item_tone and palette_undertone:
        if item_tone == palette_undertone:
            return 0.6  # Tone alignment is good
        elif item_tone != 'neutral' and palette_undertone != 'neutral':
            return 0.35  # Tone conflict (warm item + cool undertone)
    
    # 7. Unknown/no match
    return 0.5


def score_fit_preference(
    item_semantic_data: Dict,
    item_category: str,
    fit_preferences: Dict
) -> float:
    """
    Multiplier 0.3-1.0: how well item fit matches user's preference.

    Args:
        item_semantic_data: Item's semantic_data dict. Expected fields:
            - fit (str, optional): "slim", "regular", "oversized", etc.
        item_category: Item's category, e.g. "top", "pants", "jacket"
        fit_preferences: User's fit preferences:
            - tops (str): "slim" | "regular" | "oversized"
            - bottoms (str): "slim" | "regular" | "oversized"
            - source (str): "onboarding" | "closet_analysis"
            - confidence (str): "low" | "medium" | "high"

    Returns:
        float 0.3-1.0:
        - 1.0: exact match (user wants oversized, item is oversized)
        - 0.7: acceptable mismatch (user wants oversized, item is regular)
        - 0.3: strong conflict (user wants slim, item is oversized)

    Graceful degradation:
        - No fit on item → 1.0 (no penalty)
        - No fit_preferences → 1.0
        - Category doesn't map to top/bottom → 1.0
    """
    # Graceful: no fit preferences
    if not fit_preferences:
        return 1.0
    
    # Extract item fit
    item_fit = item_semantic_data.get('fit', '').lower().strip()
    
    # Graceful: no fit on item
    if not item_fit:
        return 1.0
    
    # Map category to fit group
    category_lower = item_category.lower().strip()
    fit_group = CATEGORY_TO_FIT_GROUP.get(category_lower)
    
    # Graceful: category doesn't map to top/bottom
    if not fit_group:
        return 1.0
    
    # Get user's preferred fit for this group
    preferred_fit = fit_preferences.get(fit_group, '').lower().strip()
    
    # Graceful: no preference for this group
    if not preferred_fit:
        return 1.0
    
    # Look up score in fit matrix
    score = FIT_SCORES.get((preferred_fit, item_fit))
    
    # If exact combination not in matrix, return neutral
    if score is None:
        return 1.0
    
    return score


def score_dial_alignment(
    item_semantic_data: Dict,
    style_dials: Dict
) -> float:
    """
    Multiplier 0.85-1.15: how well item aligns with user's style dials.

    Checks 4 dials (contrast is handled separately via color_palette):

    1. minimal_maximal:
       - Item pattern in ["solid", "plain", "none", ""] → item_is_minimal
       - Dial < 4 (minimal user) + minimal item → 1.12 boost
       - Dial > 7 (maximal user) + patterned item → 1.12 boost
       - Conflicts → 0.88 penalty

    2. quiet_loud:
       - Item color in NEUTRAL_COLORS → item_is_quiet
       - Dial < 4 (quiet user) + quiet item → 1.10 boost
       - Dial > 7 (loud user) + bold item → 1.10 boost
       - Conflicts → 0.90 penalty

    3. structured_relaxed:
       - Item style/fit in structured keywords → item_is_structured
       - Item style/fit in relaxed keywords → item_is_relaxed
       - Dial < 4 (structured user) + structured item → 1.10 boost
       - Dial > 7 (relaxed user) + relaxed item → 1.10 boost
       - Conflicts → 0.90 penalty

    4. classic_experimental:
       - Item vibes contain classic keywords → item_is_classic
       - Item vibes contain experimental keywords → item_is_experimental
       - Dial < 4 (classic user) + classic item → 1.05 boost
       - Dial > 7 (experimental user) + experimental item → 1.05 boost
       - Conflicts → 0.95 penalty

    Final result: average of all applicable adjustments.
    If no adjustments apply → 1.0

    Graceful degradation:
        - Missing item fields → that dial check skipped
        - Missing dial values → that check skipped
        - All neutral dials (4-7) → no adjustments → 1.0
    """
    # Graceful: no style dials
    if not style_dials:
        return 1.0
    
    adjustments = []
    
    # Extract item attributes
    item_pattern = item_semantic_data.get('pattern', '').lower().strip()
    item_color = item_semantic_data.get('color', '').lower().strip()
    item_style = item_semantic_data.get('style', '').lower().strip()
    item_fit = item_semantic_data.get('fit', '').lower().strip()
    item_base_type = item_semantic_data.get('base_type', '').lower().strip()
    item_vibes_list = item_semantic_data.get('vibes', [])
    item_vibes = set(v.lower().strip() for v in item_vibes_list)
    
    # 1. MINIMAL/MAXIMAL DIAL
    minimal_dial = style_dials.get('minimal_maximal')
    if minimal_dial is not None and item_pattern is not None:
        item_is_minimal = item_pattern in ('solid', 'plain', 'none', '')
        
        if minimal_dial < 4:  # Minimal user
            if item_is_minimal:
                adjustments.append(1.12)  # Boost
            else:
                adjustments.append(0.88)  # Penalty
        elif minimal_dial > 7:  # Maximal user
            if not item_is_minimal:
                adjustments.append(1.12)  # Boost
            else:
                adjustments.append(0.88)  # Penalty
    
    # 2. QUIET/LOUD DIAL
    quiet_dial = style_dials.get('quiet_loud')
    if quiet_dial is not None and item_color:
        item_is_quiet = item_color in NEUTRAL_COLORS
        
        if quiet_dial < 4:  # Quiet user
            if item_is_quiet:
                adjustments.append(1.10)  # Boost
            else:
                adjustments.append(0.90)  # Penalty
        elif quiet_dial > 7:  # Loud user
            if not item_is_quiet:
                adjustments.append(1.10)  # Boost
            else:
                adjustments.append(0.90)  # Penalty
    
    # 3. STRUCTURED/RELAXED DIAL
    structured_dial = style_dials.get('structured_relaxed')
    if structured_dial is not None and (item_style or item_fit or item_base_type):
        combined_style = f"{item_style} {item_fit} {item_base_type}"
        item_is_structured = any(s in combined_style for s in STRUCTURED_ITEM_SIGNALS)
        item_is_relaxed = any(s in combined_style for s in RELAXED_ITEM_SIGNALS)
        
        if structured_dial < 4:  # Structured user
            if item_is_structured:
                adjustments.append(1.10)  # Boost
            elif item_is_relaxed:
                adjustments.append(0.90)  # Penalty
        elif structured_dial > 7:  # Relaxed user
            if item_is_relaxed:
                adjustments.append(1.10)  # Boost
            elif item_is_structured:
                adjustments.append(0.90)  # Penalty
    
    # 4. CLASSIC/EXPERIMENTAL DIAL
    classic_dial = style_dials.get('classic_experimental')
    if classic_dial is not None and item_vibes:
        item_is_classic = bool(item_vibes & CLASSIC_ITEM_VIBES)
        item_is_experimental = bool(item_vibes & EXPERIMENTAL_ITEM_VIBES)
        
        if classic_dial < 4:  # Classic user
            if item_is_classic:
                adjustments.append(1.05)  # Boost
            elif item_is_experimental:
                adjustments.append(0.95)  # Penalty
        elif classic_dial > 7:  # Experimental user
            if item_is_experimental:
                adjustments.append(1.05)  # Boost
            elif item_is_classic:
                adjustments.append(0.95)  # Penalty
    
    # Average all applicable adjustments.
    # Design choice: averaging prevents any single dial from dominating.
    # Trade-off: more applicable dials dilute each other's effect.
    # Alternative (multiplication) was considered but averaging keeps the
    # multiplier range tighter (0.85-1.15) which is safer for scoring stability.
    if adjustments:
        return sum(adjustments) / len(adjustments)
    else:
        return 1.0  # No adjustments = neutral


def adjust_targets_with_dials(
    base_targets: Dict,
    style_dials: Dict,
    color_palette: Optional[Dict] = None
) -> Dict:
    """
    Post-process LLM-inferred targets using user's style dials.
    Returns a NEW dict (never mutates input).

    Adjustments:

    1. structured_relaxed:
       - < 4 (structured) → target_formality += 1 (capped at 10)
       - > 7 (relaxed) → target_formality -= 1 (floored at 1)

    2. minimal_maximal:
       - < 4 (minimal) → append "clean", "simple" to target_vibes
       - > 7 (maximal) → append "layered", "textured" to target_vibes

    3. quiet_loud:
       - < 4 (quiet) → nudge palette toward muted/neutral versions
       - > 7 (loud) → nudge palette toward saturated/bold versions
       - CONSTRAINED by color season if color_palette provided:
         Soft seasons cap loudness, Bright seasons allow more

    4. classic_experimental:
       - < 4 (classic) → append "classic", "timeless" to target_vibes
       - > 7 (experimental) → append "modern", "fashion-forward" to target_vibes

    IMPORTANT: Does NOT replace user's explicit color requests.
    Only nudges when the palette has 3+ colors (indicating LLM chose
    defaults, not user-specified colors).

    Args:
        base_targets: Output of infer_outfit_targets()
        style_dials: User's 5 dials (0-10 scale)
        color_palette: Optional biological palette for constraint enforcement

    Returns:
        New dict with adjusted targets (original not mutated)
    """
    # CRITICAL: Create a deep copy to avoid mutating input
    import copy
    targets = copy.deepcopy(base_targets)
    
    # Graceful: no dials
    if not style_dials:
        return targets
    
    # 1. STRUCTURED/RELAXED → Adjust formality
    structured_dial = style_dials.get('structured_relaxed')
    if structured_dial is not None:
        current_formality = targets.get('target_formality', 5)
        
        if structured_dial < 4:  # Structured user
            targets['target_formality'] = min(10, current_formality + 1)
        elif structured_dial > 7:  # Relaxed user
            targets['target_formality'] = max(1, current_formality - 1)
    
    # 2. MINIMAL/MAXIMAL → Adjust vibes
    minimal_dial = style_dials.get('minimal_maximal')
    if minimal_dial is not None:
        target_vibes = targets.get('target_vibes', [])
        
        if minimal_dial < 4:  # Minimal user
            if 'clean' not in target_vibes:
                target_vibes.append('clean')
            if 'simple' not in target_vibes:
                target_vibes.append('simple')
        elif minimal_dial > 7:  # Maximal user
            if 'layered' not in target_vibes:
                target_vibes.append('layered')
            if 'textured' not in target_vibes:
                target_vibes.append('textured')
        
        targets['target_vibes'] = target_vibes
    
    # 3. QUIET/LOUD → Nudge palette (if not explicit color request)
    quiet_loud_dial = style_dials.get('quiet_loud')
    target_palette = targets.get('target_palette', [])
    
    # Only nudge when LLM chose generic palette (3+ colors = not explicit request)
    if quiet_loud_dial is not None and len(target_palette) >= 3:
        effective_loud = quiet_loud_dial
        
        # Constrain by season if available
        if color_palette and color_palette.get('season'):
            season = color_palette['season']
            min_loud, max_loud = SEASON_LOUDNESS_RANGE.get(season, (0, 10))
            effective_loud = max(min_loud, min(max_loud, effective_loud))
        
        if effective_loud < 4:  # Quiet user
            # Nudge toward muted: replace bold colors with neutral alternatives
            BOLD_TO_MUTED = {
                'red': 'burgundy', 'blue': 'navy', 'green': 'olive',
                'yellow': 'mustard', 'orange': 'rust', 'pink': 'blush',
                'purple': 'plum',
            }
            adjusted_palette = []
            for color in target_palette:
                adjusted_palette.append(BOLD_TO_MUTED.get(color.lower(), color))
            targets['target_palette'] = adjusted_palette
        
        elif effective_loud > 7:  # Loud user
            # Nudge toward bold: replace muted colors with saturated alternatives
            MUTED_TO_BOLD = {
                'beige': 'camel', 'gray': 'charcoal', 'navy': 'cobalt',
                'olive': 'emerald', 'tan': 'rust', 'cream': 'white',
                'blush': 'coral',
            }
            adjusted_palette = []
            for color in target_palette:
                adjusted_palette.append(MUTED_TO_BOLD.get(color.lower(), color))
            targets['target_palette'] = adjusted_palette
    
    # 4. CLASSIC/EXPERIMENTAL → Adjust vibes
    classic_dial = style_dials.get('classic_experimental')
    if classic_dial is not None:
        target_vibes = targets.get('target_vibes', [])
        
        if classic_dial < 4:  # Classic user
            if 'classic' not in target_vibes:
                target_vibes.append('classic')
            if 'timeless' not in target_vibes:
                target_vibes.append('timeless')
        elif classic_dial > 7:  # Experimental user
            if 'modern' not in target_vibes:
                target_vibes.append('modern')
            if 'fashion-forward' not in target_vibes:
                target_vibes.append('fashion-forward')
        
        targets['target_vibes'] = target_vibes

    return targets


# =============================================================================
# TASTE PROFILE SCORING (Phase 2.5 — Pinterest onboarding signals)
# =============================================================================

def score_taste_alignment(
    item_semantic_data: Dict,
    taste_profile: Dict
) -> float:
    """
    Multiplier 0.85-1.15: how well an item aligns with the user's taste profile
    from Pinterest onboarding and uploaded reference images.

    This is a SEPARATE signal from color_palette (biological flattery from selfie)
    and style_dials (abstract numeric preferences). Taste profile captures:
      - colors the user is DRAWN TO (aspirational, not biological)
      - vibes the user gravitates toward in reference images
      - formality range the user's references cluster around

    Input shape (from compute_taste_profile):
        taste_profile = {
            "colors":    [{"name": "navy", "count": 5}, ...],  # top 8 by frequency
            "vibes":     [{"name": "classic", "percentage": 40}, ...],  # top 5
            "formality": {"min": 4, "max": 8, "avg": 6.2},
        }

    Scoring logic:
        1. COLOR MATCH (0-3 checks):
           - Item primary color in top taste colors → boost
           - Item color family match with top taste colors → smaller boost
           - Item color in bottom taste colors or absent → no penalty (neutral)

        2. VIBE MATCH (0-2 checks):
           - Item vibes overlap with top taste vibes → boost proportional to overlap
           - No overlap → slight penalty if taste vibes are specific

        3. FORMALITY FIT:
           - Item formality inside taste formality range → boost
           - Item formality outside range → penalty proportional to distance

    Final: average of applicable adjustments (same pattern as score_dial_alignment).
    Returns 1.0 when no taste data or no item data (graceful degradation).

    Args:
        item_semantic_data: Item's semantic_data dict
        taste_profile: Output of compute_taste_profile()

    Returns:
        float 0.85-1.15 multiplier
    """
    if not taste_profile:
        return 1.0

    taste_colors = taste_profile.get('colors', [])
    taste_vibes = taste_profile.get('vibes', [])
    taste_formality = taste_profile.get('formality', {})

    # Nothing to score against
    if not taste_colors and not taste_vibes and not taste_formality:
        return 1.0

    adjustments = []

    # ── 1. COLOR MATCH ──────────────────────────────────────────────────────
    item_color = item_semantic_data.get('color', '').lower().strip()
    if item_color and taste_colors:
        # Extract taste color names, ranked by frequency
        taste_color_names = [c['name'].lower().strip() for c in taste_colors if c.get('name')]

        # Top 3 = strong preference, rest = mild preference
        top_taste_colors = taste_color_names[:3]
        other_taste_colors = taste_color_names[3:]

        matched = False

        # Exact match with top colors → strong boost
        if item_color in top_taste_colors:
            adjustments.append(1.12)
            matched = True

        # Color family match with top colors → moderate boost
        if not matched:
            for tc in top_taste_colors:
                if colors_similar(item_color, tc):
                    adjustments.append(1.08)
                    matched = True
                    break

        # Exact or family match with other taste colors → mild boost
        if not matched:
            for tc in other_taste_colors:
                if item_color == tc or colors_similar(item_color, tc):
                    adjustments.append(1.04)
                    matched = True
                    break

        # No match at all — neutral (don't penalize items just because
        # the user didn't pin that color; they might still own/like it)
        if not matched:
            adjustments.append(1.0)

    # ── 2. VIBE MATCH ───────────────────────────────────────────────────────
    item_vibes_list = item_semantic_data.get('vibes', [])
    item_vibes = set(v.lower().strip() for v in item_vibes_list)

    if item_vibes and taste_vibes:
        taste_vibe_names = set(v['name'].lower().strip() for v in taste_vibes if v.get('name'))

        # Also check expanded vibe synonyms for fuzzy matching
        vibe_synonyms = {
            'classic': {'classic', 'timeless', 'traditional', 'elegant'},
            'casual': {'casual', 'relaxed', 'everyday', 'laid-back'},
            'polished': {'polished', 'sophisticated', 'refined', 'put-together'},
            'edgy': {'edgy', 'bold', 'streetwear', 'urban'},
            'minimalist': {'minimalist', 'minimal', 'clean', 'simple'},
            'bohemian': {'bohemian', 'boho', 'artsy', 'eclectic'},
            'sporty': {'sporty', 'athletic', 'activewear'},
            'cozy': {'cozy', 'comfortable', 'warm', 'soft'},
            'romantic': {'romantic', 'feminine', 'soft', 'delicate'},
        }

        # Expand taste vibes with synonyms
        expanded_taste_vibes = set(taste_vibe_names)
        for tv in taste_vibe_names:
            if tv in vibe_synonyms:
                expanded_taste_vibes.update(vibe_synonyms[tv])

        # Expand item vibes with synonyms
        expanded_item_vibes = set(item_vibes)
        for iv in item_vibes:
            if iv in vibe_synonyms:
                expanded_item_vibes.update(vibe_synonyms[iv])

        overlap = expanded_item_vibes & expanded_taste_vibes
        overlap_ratio = len(overlap) / max(1, len(taste_vibe_names))

        if overlap_ratio >= 0.5:
            adjustments.append(1.10)   # Strong vibe alignment
        elif overlap_ratio > 0:
            adjustments.append(1.05)   # Partial vibe alignment
        else:
            # No overlap — mild penalty only if taste vibes are specific (3+)
            if len(taste_vibe_names) >= 3:
                adjustments.append(0.95)
            else:
                adjustments.append(1.0)

    # ── 3. FORMALITY FIT ────────────────────────────────────────────────────
    item_formality = item_semantic_data.get('formality')
    if item_formality is not None and taste_formality:
        try:
            item_f = int(item_formality)
            f_min = int(taste_formality.get('min', 1))
            f_max = int(taste_formality.get('max', 10))

            if f_min <= item_f <= f_max:
                # Inside the user's comfort zone → boost
                adjustments.append(1.08)
            else:
                # Outside — penalty proportional to distance, clamped
                distance = min(abs(item_f - f_min), abs(item_f - f_max))
                # distance 1 → 0.96, distance 2 → 0.92, distance 3+ → 0.88
                penalty = max(0.88, 1.0 - distance * 0.04)
                adjustments.append(penalty)
        except (ValueError, TypeError):
            pass  # Bad data — skip this check

    # ── COMBINE ─────────────────────────────────────────────────────────────
    if adjustments:
        raw = sum(adjustments) / len(adjustments)
        # Clamp to 0.85-1.15 range (same as dial_alignment)
        return max(0.85, min(1.15, raw))
    else:
        return 1.0
