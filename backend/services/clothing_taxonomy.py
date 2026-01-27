"""
Hierarchical clothing classification system.

Structure:
CATEGORY (top-level) → SUBCATEGORY (grouping) → TYPE (specific item)

This taxonomy is used for:
- AI classification of uploaded items
- Gap analysis benchmarks
- Closet organization and filtering
"""

from typing import Dict, List, Optional, Tuple


# =============================================================================
# CLOTHING HIERARCHY
# =============================================================================

CLOTHING_TAXONOMY = {
    'upper_clothes': {
        'outerwear': [
            'blazer', 'sport_coat', 'suit_jacket',
            'jacket', 'denim_jacket', 'leather_jacket', 'bomber_jacket', 'field_jacket',
            'coat', 'trench_coat', 'pea_coat', 'overcoat', 'puffer_jacket', 'parka',
            'cardigan', 'vest', 'waistcoat'
        ],
        'shirts': [
            'dress_shirt', 'button_down', 'oxford_shirt', 'chambray_shirt',
            'casual_shirt', 'flannel_shirt', 'linen_shirt',
            'blouse', 'tunic'
        ],
        'tees': [
            't_shirt', 'tee', 'graphic_tee', 'v_neck', 'crew_neck',
            'polo_shirt', 'henley', 'long_sleeve_tee'
        ],
        'tanks': [
            'tank_top', 'sleeveless_top', 'athletic_tank', 'camisole', 'halter_top',
            'jersey'  # Generic fallback for jerseys (basketball, football, sports)
        ],
        'knitwear': [
            'sweater', 'pullover', 'knit_sweater', 'cashmere_sweater',
            'hoodie', 'sweatshirt', 'zip_hoodie',
            'turtleneck', 'crewneck'
        ]
    },
    
    'pants': {
        'formal': [
            'dress_pants', 'slacks', 'trousers', 'suit_pants',
            'pleated_pants', 'flat_front_pants'
        ],
        'casual': [
            'jeans', 'denim', 'skinny_jeans', 'straight_jeans', 'bootcut_jeans',
            'chinos', 'khakis', 'corduroys', 'cargo_pants'
        ],
        'athletic': [
            'joggers', 'sweatpants', 'track_pants', 'athletic_pants',
            'leggings', 'yoga_pants', 'running_tights'
        ],
        'shorts': [
            'shorts', 'denim_shorts', 'chino_shorts', 'cargo_shorts',
            'athletic_shorts', 'running_shorts', 'board_shorts',
            'bermuda_shorts', 'jorts'
        ]
    },
    
    'dresses': {
        'casual': [
            'sundress', 'maxi_dress', 't_shirt_dress', 'shirt_dress',
            'wrap_dress', 'slip_dress'
        ],
        'formal': [
            'cocktail_dress', 'evening_gown', 'ball_gown',
            'little_black_dress', 'formal_dress'
        ],
        'work': [
            'shift_dress', 'sheath_dress', 'a-line_dress',
            'midi_dress', 'pencil_dress'
        ]
    },
    
    'skirts': {
        'casual': [
            'denim_skirt', 'mini_skirt', 'midi_skirt', 'maxi_skirt',
            'skater_skirt', 'wrap_skirt'
        ],
        'formal': [
            'pencil_skirt', 'a-line_skirt', 'pleated_skirt'
        ]
    },
    
    'shoes': {
        'athletic': [
            'sneakers', 'running_shoes', 'athletic_shoes', 'trainers',
            'basketball_shoes', 'tennis_shoes'
        ],
        'casual': [
            'loafers', 'slip_ons', 'boat_shoes', 'espadrilles',
            'sandals', 'flip_flops', 'slides'
        ],
        'boots': [
            'ankle_boots', 'knee_high_boots', 'chelsea_boots',
            'combat_boots', 'hiking_boots', 'rain_boots',
            'boots'  # Generic fallback when specific boot type unknown
        ],
        'formal': [
            'dress_shoes', 'oxfords', 'derbies', 'brogues',
            'heels', 'pumps', 'stilettos', 'wedges'
        ]
    },
    
    'accessories': {
        'head': ['hat', 'cap', 'beanie', 'fedora', 'baseball_cap'],
        'neck': ['scarf', 'tie', 'bow_tie', 'necklace'],
        'hands': ['gloves', 'mittens', 'rings', 'bracelet', 'watch'],
        'waist': ['belt', 'suspenders'],
        'other': ['sunglasses', 'jewelry', 'earrings']
    },
    
    'bags': {
        'casual': ['backpack', 'tote_bag', 'crossbody_bag', 'messenger_bag'],
        'formal': ['handbag', 'clutch', 'satchel', 'briefcase'],
        'athletic': ['gym_bag', 'duffel_bag']
    }
}


# =============================================================================
# CLASSIFICATION FUNCTIONS
# =============================================================================

def classify_clothing_item(item_type: str, formality: int = 5) -> Tuple[str, str]:
    """
    Classify a specific clothing type into category and subcategory.
    
    Args:
        item_type: Specific type from AI (e.g., "blazer", "t-shirt", "jeans")
        formality: Formality score 1-10 (helps with edge cases)
        
    Returns:
        Tuple of (category, subcategory)
        
    Example:
        classify_clothing_item("blazer", 8) → ("upper_clothes", "outerwear")
        classify_clothing_item("t-shirt", 3) → ("upper_clothes", "tees")
    """
    item_type_lower = item_type.lower().replace(' ', '_').replace('-', '_')
    
    # Search through taxonomy
    for category, subcategories in CLOTHING_TAXONOMY.items():
        for subcategory, types in subcategories.items():
            if item_type_lower in types:
                return (category, subcategory)
            
            # Fuzzy matching for common variations
            for type_variant in types:
                if type_variant in item_type_lower or item_type_lower in type_variant:
                    return (category, subcategory)
    
    # Fallback logic based on keywords
    item_lower = item_type.lower()
    
    # Upper body keywords
    if any(kw in item_lower for kw in ['jacket', 'blazer', 'coat']):
        return ('upper_clothes', 'outerwear')
    elif any(kw in item_lower for kw in ['shirt', 'blouse']):
        return ('upper_clothes', 'shirts' if formality >= 5 else 'tees')
    elif any(kw in item_lower for kw in ['tee', 't-shirt', 'polo']):
        return ('upper_clothes', 'tees')
    elif any(kw in item_lower for kw in ['tank', 'sleeveless', 'cami']):
        return ('upper_clothes', 'tanks')
    elif any(kw in item_lower for kw in ['sweater', 'hoodie', 'sweatshirt']):
        return ('upper_clothes', 'knitwear')
    
    # Lower body keywords
    elif any(kw in item_lower for kw in ['pants', 'trousers', 'slacks']):
        if formality >= 7:
            return ('pants', 'formal')
        else:
            return ('pants', 'casual')
    elif any(kw in item_lower for kw in ['jeans', 'denim', 'chinos']):
        return ('pants', 'casual')
    elif any(kw in item_lower for kw in ['joggers', 'sweatpants', 'leggings']):
        return ('pants', 'athletic')
    elif 'shorts' in item_lower:
        return ('pants', 'shorts')
    
    # Dresses and skirts
    elif 'dress' in item_lower:
        if formality >= 7:
            return ('dresses', 'formal')
        elif formality >= 5:
            return ('dresses', 'work')
        else:
            return ('dresses', 'casual')
    elif 'skirt' in item_lower:
        if formality >= 6:
            return ('skirts', 'formal')
        else:
            return ('skirts', 'casual')
    
    # Shoes
    elif any(kw in item_lower for kw in ['sneaker', 'running', 'athletic shoe']):
        return ('shoes', 'athletic')
    elif any(kw in item_lower for kw in ['boot', 'boots']):
        return ('shoes', 'boots')
    elif any(kw in item_lower for kw in ['heel', 'pump', 'oxford', 'dress shoe']):
        return ('shoes', 'formal')
    elif any(kw in item_lower for kw in ['sandal', 'loafer', 'slip-on']):
        return ('shoes', 'casual')
    
    # Accessories and bags
    elif any(kw in item_lower for kw in ['bag', 'purse', 'backpack']):
        if 'backpack' in item_lower or 'tote' in item_lower:
            return ('bags', 'casual')
        elif 'gym' in item_lower or 'duffel' in item_lower:
            return ('bags', 'athletic')
        else:
            return ('bags', 'formal')
    elif any(kw in item_lower for kw in ['hat', 'scarf', 'belt', 'jewelry', 'watch']):
        return ('accessories', 'other')
    
    # Default fallback
    return ('upper_clothes', 'tees')


def get_subcategory_examples(category: str, subcategory: str) -> List[str]:
    """Get example types for a given category/subcategory combination."""
    if category in CLOTHING_TAXONOMY and subcategory in CLOTHING_TAXONOMY[category]:
        return CLOTHING_TAXONOMY[category][subcategory][:5]  # Return first 5 examples
    return []


def get_all_types_for_prompt() -> str:
    """
    Generate a comprehensive list of specific types for the AI prompt.
    Returns a formatted string of example types.
    """
    examples = []
    for category, subcategories in CLOTHING_TAXONOMY.items():
        for subcategory, types in subcategories.items():
            examples.extend(types[:3])  # Take first 3 from each subcategory
    
    # Return a curated selection
    return ', '.join([
        'blazer', 'dress_shirt', 't-shirt', 'tank_top', 'hoodie', 'cardigan',
        'jeans', 'dress_pants', 'chinos', 'athletic_shorts', 'joggers',
        'midi_skirt', 'puffer_jacket', 'trench_coat', 'sneakers', 'ankle_boots',
        'sundress', 'cocktail_dress', 'polo_shirt', 'henley', 'leggings'
    ])


def validate_base_type(base_type: str) -> Tuple[bool, Optional[str]]:
    """
    Validate that a base_type exists in the taxonomy.
    
    Args:
        base_type: The type string to validate (e.g., "hoodie", "puffer jacket")
        
    Returns:
        Tuple of (is_valid: bool, corrected_type: Optional[str])
        - If valid: (True, normalized_type)
        - If fuzzy match found: (True, matched_type)
        - If not found: (False, None)
        
    Example:
        validate_base_type("hoodie") → (True, "hoodie")
        validate_base_type("puffer jacket") → (True, "puffer_jacket")
        validate_base_type("unknown item") → (False, None)
    """
    # Normalize input
    normalized = base_type.lower().replace(' ', '_').replace('-', '_')
    
    # Check exact match
    for category, subcategories in CLOTHING_TAXONOMY.items():
        for subcategory, types in subcategories.items():
            if normalized in types:
                return (True, normalized)
            
            # Fuzzy matching for variations
            for type_variant in types:
                if type_variant in normalized or normalized in type_variant:
                    return (True, type_variant)
                
                # Check word overlap (e.g., "dress pants" matches "dress_pants")
                normalized_words = set(normalized.split('_'))
                variant_words = set(type_variant.split('_'))
                if normalized_words == variant_words:
                    return (True, type_variant)
    
    return (False, None)
