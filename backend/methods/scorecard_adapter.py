"""
Scorecard Data Adapter

Normalizes items from Mira's dual-level field storage into consistent
ScorecardItemView objects for evaluation.
"""

from typing import List, Dict, Any
import sys
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

# Add backend to path if not already there
backend_path = Path(__file__).parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from models.scorecard_models import ScorecardItemView


def normalize_item(item: Dict[str, Any]) -> ScorecardItemView:
    """
    Normalize a raw closet item into ScorecardItemView.
    
    Handles:
    - item_id vs id field name variations
    - category at top-level vs semantic_data
    - color/warmth at top-level vs semantic_data
    - Missing/null semantic_data
    
    Args:
        item: Raw item dict from database or API
        
    Returns:
        Normalized ScorecardItemView
    """
    return ScorecardItemView.from_item(item)


def normalize_outfit(items: List[Dict[str, Any]]) -> List[ScorecardItemView]:
    """
    Normalize an entire outfit (list of items) into ScorecardItemViews.
    
    Args:
        items: List of raw item dicts
        
    Returns:
        List of normalized ScorecardItemView objects
    """
    return [normalize_item(item) for item in items]


def extract_item_ids(items: List[Dict[str, Any]]) -> List[str]:
    """
    Extract item IDs from a list of raw items (handles id vs item_id).
    
    Args:
        items: List of raw item dicts
        
    Returns:
        List of item ID strings (UUIDs)
    """
    ids = []
    for item in items:
        item_id = item.get('item_id') or item.get('id')
        if item_id:
            ids.append(item_id)
    return ids


def get_category_aliases() -> Dict[str, List[str]]:
    """
    Get mapping of canonical categories to their aliases.
    
    Used for anchor matching (e.g., 'top' matches 'shirt', 'blouse', 'sweater').
    
    Returns:
        Dict mapping canonical name to list of aliases
    """
    return {
        'top': ['shirt', 'blouse', 'sweater', 't-shirt', 'tank_top', 'turtleneck', 'polo'],
        'bottom': ['pants', 'jeans', 'trousers', 'shorts', 'skirt', 'leggings'],
        'dress': ['dress', 'jumpsuit', 'romper'],
        'outerwear': ['jacket', 'coat', 'blazer', 'cardigan', 'vest', 'hoodie'],
        'shoes': ['shoes', 'sneakers', 'boots', 'heels', 'sandals', 'flats', 'loafers'],
        'accessory': ['hat', 'scarf', 'belt', 'bag', 'sunglasses', 'jewelry', 'watch']
    }


def matches_category(item_category: str, target_category: str) -> bool:
    """
    Check if item_category matches target_category, handling compound names.

    Uses token-based matching: splits on _, -, and space, then checks
    if any token matches an alias. This handles compounds like wool_coat,
    rain-coat, running shoes without substring false positives.

    Args:
        item_category: Category of the item (e.g., 'wool_coat', 'sneakers')
        target_category: Category to check against (e.g., 'outerwear', 'shoes')

    Returns:
        True if categories match (direct, alias, or token-based)
    """
    item_lower = item_category.lower().strip()
    target_lower = target_category.lower().strip()

    # Direct match
    if item_lower == target_lower:
        return True

    aliases = get_category_aliases()

    # Build alias set for target (include canonical + aliases)
    if target_lower in aliases:
        alias_set = set(aliases[target_lower]) | {target_lower}
    else:
        # Target might be an alias itself - find its canonical
        alias_set = {target_lower}
        for canonical, alias_list in aliases.items():
            if target_lower in alias_list:
                alias_set = set(alias_list) | {canonical}
                break

    # Exact match against alias set
    if item_lower in alias_set:
        return True

    # Token-based matching for compound categories
    # Split on _, -, and space (handles wool_coat, rain-coat, running shoes)
    item_tokens = set(re.split(r'[_\-\s]+', item_lower))

    # Check if any token matches an alias
    if item_tokens & alias_set:
        return True

    return False


def get_formality_value(item: ScorecardItemView, default: int = 3) -> int:
    """
    Get formality value with fallback to default.

    Args:
        item: Normalized item
        default: Default formality if not set (3 = neutral)

    Returns:
        Formality value (1-5)
    """
    if item.formality is not None:
        return item.formality
    logger.warning(f"Missing formality for item {item.item_id[:8]}... ({item.category}), using default {default}")
    return default


def get_warmth_value(item: ScorecardItemView, default: int = 3) -> int:
    """
    Get warmth value with fallback to default.

    Args:
        item: Normalized item
        default: Default warmth if not set (3 = moderate)

    Returns:
        Warmth value (1-5)
    """
    if item.warmth is not None:
        return item.warmth
    logger.debug(f"Missing warmth for item {item.item_id[:8]}... ({item.category}), using default {default}")
    return default


def has_weather_compatibility(item: ScorecardItemView, weather: str) -> bool:
    """
    Check if item is compatible with a weather condition.
    
    Args:
        item: Normalized item
        weather: Weather condition (e.g., 'rainy', 'hot', 'cold')
        
    Returns:
        True if item has compatible weather tags or warmth
    """
    weather_lower = weather.lower().strip()
    
    # Check explicit weather tags
    if weather_lower in [tag.lower() for tag in item.weather_tags]:
        return True
    
    # Warmth-based heuristics
    warmth = get_warmth_value(item)
    if weather_lower in ['hot', 'warm', 'sunny'] and warmth <= 2:
        return True
    if weather_lower in ['cold', 'freezing', 'winter'] and warmth >= 4:
        return True
    if weather_lower in ['rainy', 'wet'] and 'water_resistant' in item.style_tags:
        return True
    
    return False


def is_sporty_category(category: str) -> bool:
    """
    Check if a category is typically sporty/athletic.
    
    Args:
        category: Item category
        
    Returns:
        True if category is sporty
    """
    sporty_keywords = [
        'athletic', 'sport', 'gym', 'yoga', 'running',
        'sneaker', 'trainer', 'activewear', 'tracksuit'
    ]
    category_lower = category.lower()
    return any(keyword in category_lower for keyword in sporty_keywords)


def has_sporty_tags(item: ScorecardItemView) -> bool:
    """
    Check if item has sporty style tags.
    
    Args:
        item: Normalized item
        
    Returns:
        True if item has sporty tags
    """
    sporty_tags = ['athletic', 'sporty', 'activewear', 'gym', 'running']
    item_tags_lower = [tag.lower() for tag in item.style_tags]
    return any(tag in item_tags_lower for tag in sporty_tags)


def get_tone_category(color: str) -> str:
    """
    Categorize a color into warm/cool/neutral tone.
    
    Args:
        color: Color name
        
    Returns:
        'warm', 'cool', or 'neutral'
    """
    color_lower = color.lower().strip()
    
    warm_colors = [
        'red', 'orange', 'yellow', 'coral', 'peach', 'rust',
        'terracotta', 'burgundy', 'maroon', 'gold', 'amber'
    ]
    cool_colors = [
        'blue', 'green', 'purple', 'teal', 'turquoise', 'navy',
        'indigo', 'violet', 'mint', 'emerald', 'sapphire'
    ]
    
    if any(warm in color_lower for warm in warm_colors):
        return 'warm'
    if any(cool in color_lower for cool in cool_colors):
        return 'cool'
    
    return 'neutral'


def infer_formality_from_occasion(occasion: str) -> int:
    """
    Infer target formality level from occasion using scored keyword matching.

    Uses a specificity-based approach where multi-keyword matches score higher
    than single-keyword matches. This prevents ordering bugs like "Gym workout"
    matching 'work' before 'gym'.

    Args:
        occasion: Event type (e.g., "Casual", "Business", "Formal Event")

    Returns:
        Formality level (1-5)
    """
    occasion_lower = occasion.lower().strip()

    # Scored rules: (keywords_to_match, formality, specificity_score)
    # Higher specificity wins when multiple rules match
    rules = [
        # High specificity (multi-keyword) - score 10
        (['gym', 'workout'], 1, 10),
        (['black', 'tie'], 5, 10),
        (['dive', 'bar'], 2, 10),
        (['job', 'interview'], 4, 10),
        (['black', 'tie', 'funeral'], 5, 10),  # Rare but specific
        (['state', 'funeral'], 5, 10),
        (['garden', 'wedding'], 4, 10),        # Less formal than indoor
        (['beach', 'wedding'], 3, 10),         # Even less formal
        (['work', 'from', 'home'], 2, 10),     # Video calls - not 1
        (['country', 'club'], 4, 10),
        (['keynote', 'speaker'], 4, 10),       # Conference escalation
        (['conference', 'gala'], 5, 10),
        (['business', 'meeting'], 4, 8),
        (['fine', 'dining'], 5, 8),
        (['nice', 'dinner'], 4, 8),
        (['fancy', 'dinner'], 4, 8),
        (['date', 'night'], 3, 8),
        (['bar', 'crawl'], 2, 8),
        # Medium specificity (unambiguous single keywords) - score 5
        (['workout'], 1, 5),
        (['gym'], 1, 5),
        (['athletic'], 1, 5),
        (['exercise'], 1, 5),
        (['formal'], 5, 5),
        (['gala'], 5, 5),
        (['wedding'], 5, 5),
        (['cocktail'], 5, 5),
        (['brunch'], 2, 5),
        (['casual'], 2, 5),
        (['pub'], 2, 5),
        (['hangout'], 2, 5),
        (['fancy'], 4, 5),
        (['upscale'], 4, 5),
        (['elegant'], 4, 5),
        (['funeral'], 4, 5),                   # 4 by default, not 5
        (['memorial'], 4, 5),
        (['wfh'], 2, 5),                       # Video calls
        (['remote'], 2, 5),                    # Remote work day
        # Low specificity (context-dependent) - score 3
        # NOTE: 'work' removed per reviewer - too ambiguous
        (['interview'], 4, 3),
        (['presentation'], 4, 3),
        (['meeting'], 4, 3),  # Could be casual or formal, but default formal
        (['dinner'], 3, 3),
        (['restaurant'], 3, 3),
        (['bar'], 2, 3),
        (['weekend'], 2, 3),
        (['coffee'], 2, 3),
    ]

    best_match = None
    best_specificity = -1
    matched_keywords = None

    for keywords, formality, specificity in rules:
        if all(kw in occasion_lower for kw in keywords) and specificity > best_specificity:
            best_match = formality
            best_specificity = specificity
            matched_keywords = keywords

    # Log inference decision for debugging
    if best_match is not None:
        logger.debug(
            f"Formality inference: '{occasion}' matched {matched_keywords} → {best_match} "
            f"(specificity={best_specificity})"
        )
    else:
        logger.debug(f"Formality inference: '{occasion}' no match, defaulting to 3")

    return best_match if best_match is not None else 3  # Default: business casual


def build_canonical_targets(
    occasion: str,
    season: str,
    weather: str,
    formality: int | None = None
) -> Dict[str, Any]:
    """
    Build canonical targets dict matching scorecard expectations.
    
    This is the SINGLE source of truth for targets schema.
    
    Args:
        occasion: Event type (e.g., "Casual", "Business", "Formal")
        season: Season name (e.g., "Summer", "Winter", "All seasons")
        weather: Weather description (e.g., "hot", "cold", "mild", "rainy")
        formality: Target formality level (1-5). If None, inferred from occasion.
        
    Returns:
        Canonical targets dict with structured weather
    """
    # Infer formality from occasion if not explicitly provided
    if formality is None:
        formality = infer_formality_from_occasion(occasion)
    
    # Map weather string to structured format
    weather_map = {
        'hot': {'temperature': 'Hot', 'precipitation': False},
        'warm': {'temperature': 'Warm', 'precipitation': False},
        'mild': {'temperature': 'Mild', 'precipitation': False},
        'cool': {'temperature': 'Cool', 'precipitation': False},
        'cold': {'temperature': 'Cold', 'precipitation': False},
        'rainy': {'temperature': 'Mild', 'precipitation': True},
        'snowy': {'temperature': 'Cold', 'precipitation': True},
        'sunny': {'temperature': 'Warm', 'precipitation': False},
    }
    
    weather_lower = weather.lower().strip()
    weather_struct = weather_map.get(weather_lower, {'temperature': 'Mild', 'precipitation': False})
    
    return {
        'occasion': occasion,
        'season': season,
        'weather': weather_lower,  # Simple string for gates
        'weather_struct': weather_struct,  # Structured dict for LLM
        'formality': formality,  # 1-5 scale
        'target_vibes': [],
        'target_palette': []
    }


def scorecard_to_legacy_response(result) -> Dict[str, Any]:
    """
    Convert OutfitScore to legacy response format.
    
    This is the SINGLE place where field mapping happens.
    Unit test this thoroughly before integration.
    
    Args:
        result: OutfitScore from scorecard evaluation
        
    Returns:
        Legacy-compatible dict with score, reasoning, strengths, improvements
    """
    # Map dimensions to strengths (high-scoring dimensions)
    strengths = [
        d.reasoning for d in result.dimensions 
        if d.adjusted_score >= 7.0 and d.reasoning
    ]
    
    # Map suggested_fix to improvements (it's singular, not a list)
    improvements = []
    if result.suggested_fix:
        improvements.append(result.suggested_fix)
    
    # Add gate-triggered issues as improvements
    for gate in result.gates:
        if gate.triggered:
            improvements.append(gate.reason)
    
    return {
        # Legacy fields (backward compatible)
        'score': result.overall_score,
        'reasoning': _build_reasoning(result),
        'strengths': strengths[:3],
        'improvements': improvements[:3],
        
        # NEW: Detailed breakdown for enhanced UI
        'dimensions': {
            d.dimension.value: {
                'score': d.adjusted_score,
                'raw_score': d.raw_score,
                'reasoning': d.reasoning
            } for d in result.dimensions
        },
        'gates': [
            {
                'name': g.gate_name.value,
                'triggered': g.triggered,
                'cap': g.score_cap if g.triggered else None,
                'reason': g.reason
            } for g in result.gates
        ],
        'penalties': [
            {
                'name': p.penalty_name.value,
                'triggered': p.triggered,
                'amount': p.penalty_amount,
                'reason': p.reason
            } for p in result.penalties
        ],
        'suggested_fix': result.suggested_fix,
        'total_penalty': result.total_penalty,
        'active_gate_cap': result.active_gate_cap,
        'weakest_dimension': result.weakest_dimension.value if result.weakest_dimension else None
    }


def _build_reasoning(result) -> str:
    """Build human-readable reasoning from scorecard result."""
    parts = []
    
    # Add dimension summary
    for d in result.dimensions:
        if d.adjusted_score >= 7.0:
            parts.append(f"{d.dimension.value}: Strong")
        elif d.adjusted_score < 5.0:
            parts.append(f"{d.dimension.value}: Needs work")
    
    # Add gate warnings
    triggered_gates = [g for g in result.gates if g.triggered]
    if triggered_gates:
        parts.append(f"Issues: {', '.join(g.reason for g in triggered_gates)}")
    
    return ". ".join(parts) if parts else "Outfit evaluated"
