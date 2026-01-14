"""
Mira Mart - Compatibility Matching Engine

Simple category + color matching rules for V1.
Determines which closet items work well with gap products.
"""

from typing import List, Dict, Any
import logging

logger = logging.getLogger(__name__)


# Color compatibility rules (simplified for V1)
COLOR_COMPATIBILITY = {
    "white": ["black", "blue", "navy", "gray", "brown", "beige", "red", "green"],
    "black": ["white", "gray", "blue", "red", "beige", "brown"],
    "navy": ["white", "beige", "gray", "brown", "red"],
    "gray": ["white", "black", "navy", "blue", "beige", "brown"],
    "blue": ["white", "beige", "gray", "brown"],
    "beige": ["white", "navy", "blue", "brown", "gray"],
    "brown": ["white", "beige", "navy", "blue", "cream"],
    "red": ["black", "white", "navy", "gray"],
    "green": ["white", "beige", "brown", "navy"]
}

# Category pairing rules (what goes with what)
CATEGORY_PAIRS = {
    "tops": ["bottoms", "outerwear", "shoes", "accessories"],
    "bottoms": ["tops", "shoes", "outerwear", "accessories"],
    "shoes": ["tops", "bottoms", "outerwear"],
    "outerwear": ["tops", "bottoms", "shoes", "accessories"],
    "accessories": ["tops", "bottoms", "outerwear"]
}


class CompatibilityEngine:
    """Matches gap products with existing closet items"""
    
    def __init__(self):
        self.color_rules = COLOR_COMPATIBILITY
        self.category_rules = CATEGORY_PAIRS
    
    def find_compatible_items(
        self,
        product: Dict[str, Any],
        closet_items: List[Dict[str, Any]],
        max_items: int = 5
    ) -> List[Dict[str, Any]]:
        """
        Find closet items compatible with a product.
        
        Args:
            product: Product dict with category and color
            closet_items: List of closet item dicts
            max_items: Maximum compatible items to return
        
        Returns:
            List of compatible closet items with compatibility scores
        """
        # Extract product attributes
        product_category = product.get("category", "").lower()
        product_color = self._normalize_color(product.get("color", ""))
        
        compatible_items = []
        
        for item in closet_items:
            # Calculate compatibility score
            score = self._calculate_compatibility(
                product_category, product_color,
                item.get("category", "").lower(),
                self._normalize_color(item.get("color", ""))
            )
            
            if score > 0:
                item_copy = item.copy()
                item_copy["compatibility_score"] = score
                item_copy["match_reason"] = self._get_match_reason(
                    product_category, product_color,
                    item.get("category"), item.get("color")
                )
                compatible_items.append(item_copy)
        
        # Sort by compatibility score (descending)
        compatible_items.sort(key=lambda x: x["compatibility_score"], reverse=True)
        
        # Return top matches
        return compatible_items[:max_items]
    
    def _calculate_compatibility(
        self,
        product_category: str,
        product_color: str,
        item_category: str,
        item_color: str
    ) -> float:
        """
        Calculate compatibility score (0.0 to 1.0).
        
        Scoring:
        - Category match: 0.5
        - Color compatibility: 0.5
        """
        score = 0.0
        
        # Category compatibility
        if product_category and item_category:
            compatible_categories = self.category_rules.get(product_category, [])
            if item_category in compatible_categories:
                score += 0.5
        
        # Color compatibility
        if product_color and item_color:
            compatible_colors = self.color_rules.get(product_color, [])
            if item_color in compatible_colors or product_color == item_color:
                score += 0.5
        
        return score
    
    def _normalize_color(self, color: str) -> str:
        """Normalize color names to standard values"""
        if not color:
            return ""
        
        color = color.lower().strip()
        
        # Map common variations
        color_map = {
            "khaki": "beige",
            "tan": "beige",
            "cream": "beige",
            "charcoal": "gray",
            "grey": "gray",
            "denim": "blue",
            "indigo": "blue",
            "burgundy": "red",
            "maroon": "red",
            "olive": "green",
            "forest": "green"
        }
        
        return color_map.get(color, color)
    
    def _get_match_reason(
        self,
        product_category: str,
        product_color: str,
        item_category: str,
        item_color: str
    ) -> str:
        """Generate human-readable match reason"""
        reasons = []
        
        if product_category and item_category:
            compatible_categories = self.category_rules.get(product_category, [])
            if item_category in compatible_categories:
                reasons.append(f"Pairs well as {item_category}")
        
        if product_color and item_color:
            compatible_colors = self.color_rules.get(product_color, [])
            if item_color in compatible_colors:
                reasons.append(f"{item_color.title()} complements {product_color}")
            elif product_color == item_color:
                reasons.append(f"Matching {product_color} tones")
        
        return " • ".join(reasons) if reasons else "Style compatible"


def get_compatible_closet_items(
    product: Dict[str, Any],
    closet_items: List[Dict[str, Any]],
    max_items: int = 5
) -> List[Dict[str, Any]]:
    """
    Convenience function to get compatible items.
    
    Args:
        product: Product dictionary
        closet_items: List of closet items
        max_items: Max items to return
    
    Returns:
        List of compatible items with scores
    """
    engine = CompatibilityEngine()
    return engine.find_compatible_items(product, closet_items, max_items)
