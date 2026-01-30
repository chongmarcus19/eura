"""
Reverse Search Configuration

Category-aware display rules and confidence thresholds for dual-representation architecture.
Determines when to show canonical product images vs user photos based on item category.
"""

from typing import Literal, Dict, Any

# =============================================================================
# Category Display Rules
# =============================================================================

DisplayPriority = Literal['canonical', 'user_photo']

CATEGORY_DISPLAY_RULES: Dict[str, Dict[str, DisplayPriority]] = {
    # Shoes & Accessories: Canonical-first (standardized products easier to recognize)
    'shoes': {
        'primary': 'canonical',
        'fallback': 'user_photo'
    },
    'accessories': {
        'primary': 'canonical',
        'fallback': 'user_photo'
    },
    
    # Outerwear, Tops, Pants: User photo-first (personal fit/color matters)
    'tops': {
        'primary': 'user_photo',
        'fallback': 'canonical'
    },
    'pants': {
        'primary': 'user_photo',
        'fallback': 'canonical'
    },
    'outerwear': {
        'primary': 'user_photo',
        'fallback': 'canonical'
    },
    'skirts': {
        'primary': 'user_photo',
        'fallback': 'canonical'
    },
    'dresses': {
        'primary': 'user_photo',
        'fallback': 'canonical'
    },
    'bags': {
        'primary': 'canonical',
        'fallback': 'user_photo'
    }
}

# =============================================================================
# Confidence Thresholds
# =============================================================================

CONFIDENCE_THRESHOLDS = {
    'high': 0.80,      # Strong match - use canonical confidently
    'medium': 0.50,    # Moderate match - use representative equivalent
    'low': 0.50        # Weak match - fall back to user photo
}

# =============================================================================
# Reverse Search Settings
# =============================================================================

REVERSE_SEARCH_CONFIG = {
    # Maximum number of canonical matches to return
    'max_results': 5,
    
    # Minimum confidence score to include a match
    'min_confidence': 0.3,
    
    # Prefer exact matches over similar items
    'prefer_exact_match': True,
    
    # Filter out results without product URLs
    'require_product_url': True,
    
    # Filter out results without images
    'require_image': True
}

# =============================================================================
# Helper Functions
# =============================================================================

def get_display_priority(category: str, confidence: float) -> DisplayPriority:
    """
    Determine which image to display based on category and confidence.
    
    Args:
        category: Item category (shoes, tops, pants, etc.)
        confidence: Reverse search confidence score (0-1)
        
    Returns:
        'canonical' or 'user_photo'
    """
    rules = CATEGORY_DISPLAY_RULES.get(category, {
        'primary': 'user_photo',  # Default: user photo first
        'fallback': 'canonical'
    })
    
    # If confidence is high, use primary preference
    if confidence >= CONFIDENCE_THRESHOLDS['high']:
        return rules['primary']
    
    # If confidence is low, use fallback
    if confidence < CONFIDENCE_THRESHOLDS['low']:
        return rules['fallback']
    
    # Medium confidence: still use primary but mark as uncertain
    return rules['primary']


def should_use_canonical(category: str, confidence: float) -> bool:
    """
    Check if canonical image should be used for display.
    
    Args:
        category: Item category
        confidence: Reverse search confidence score
        
    Returns:
        True if canonical image should be displayed
    """
    return get_display_priority(category, confidence) == 'canonical'


def get_confidence_level(confidence: float) -> Literal['high', 'medium', 'low']:
    """
    Classify confidence score into levels.
    
    Args:
        confidence: Score between 0-1
        
    Returns:
        'high', 'medium', or 'low'
    """
    if confidence >= CONFIDENCE_THRESHOLDS['high']:
        return 'high'
    elif confidence >= CONFIDENCE_THRESHOLDS['medium']:
        return 'medium'
    else:
        return 'low'
