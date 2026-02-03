"""
Scorecard Gates (Hard Constraints)

Deterministic checks that cap outfit scores when critical rules are violated.
Gates implement the "Gates → Penalties → LLM" architecture.
"""

from typing import List, Dict, Any, Optional
from backend.models.scorecard_models import GateResult, GateName, ScorecardItemView
from backend.methods.scorecard_adapter import (
    get_formality_value,
    get_warmth_value,
    has_weather_compatibility,
    is_sporty_category,
    has_sporty_tags,
    matches_category
)


class ScorecardGates:
    """Evaluates hard gates for outfit scoring."""
    
    def __init__(self):
        """Initialize gate checker."""
        pass
    
    def check_all_gates(
        self,
        items: List[ScorecardItemView],
        targets: Optional[Dict[str, Any]] = None
    ) -> List[GateResult]:
        """
        Check all gates for an outfit.
        
        Args:
            items: Normalized outfit items
            targets: Target context (formality, weather, etc.)
            
        Returns:
            List of GateResult objects
        """
        targets = targets or {}
        results = []
        
        # Gate 1: Formality Spread
        results.append(self.check_formality_spread(items))
        
        # Gate 2: Weather Mismatch
        if 'weather' in targets:
            results.append(self.check_weather_mismatch(items, targets['weather']))
        
        # Gate 3: Sporty + Formal
        results.append(self.check_sporty_formal(items))
        
        # Gate 4: Required Layers (only for rating, not generation)
        # This is checked separately based on endpoint context
        
        return results
    
    def check_formality_spread(
        self,
        items: List[ScorecardItemView]
    ) -> GateResult:
        """
        Gate 1: Formality Spread > 3 levels.
        
        Triggers if outfit has items spanning more than 3 formality levels.
        Note: Formality is constrained to 1-5 scale in our model,
        so max possible spread is 4. Threshold of >3 means spread of 4 triggers.
        
        Caps score at 3.0 (severe mismatch).
        
        Args:
            items: Outfit items
            
        Returns:
            GateResult
        """
        formalities = [get_formality_value(item) for item in items]
        
        if not formalities:
            return GateResult(
                gate_name=GateName.FORMALITY_SPREAD,
                triggered=False,
                score_cap=10.0,
                reason="No items with formality data"
            )
        
        min_form = min(formalities)
        max_form = max(formalities)
        spread = max_form - min_form
        
        triggered = spread > 3
        
        return GateResult(
            gate_name=GateName.FORMALITY_SPREAD,
            triggered=triggered,
            score_cap=3.0 if triggered else 10.0,
            reason=(
                f"Formality spread of {spread} exceeds limit (min={min_form}, max={max_form})"
                if triggered else
                f"Formality spread of {spread} is acceptable"
            ),
            metadata={
                'spread': spread,
                'min_formality': min_form,
                'max_formality': max_form,
                'formalities': formalities
            }
        )
    
    def check_weather_mismatch(
        self,
        items: List[ScorecardItemView],
        weather: str
    ) -> GateResult:
        """
        Gate 2: Weather Mismatch.
        
        Triggers if significant outfit items are incompatible with weather.
        Examples:
        - Heavy coat in 'hot' weather
        - Shorts in 'cold' weather
        - No water-resistant items in 'rainy' weather
        
        Caps score at 4.0 (severe weather inappropriateness).
        
        Args:
            items: Outfit items
            weather: Target weather condition
            
        Returns:
            GateResult
        """
        # Focus on significant items (not accessories)
        significant_categories = ['top', 'bottom', 'dress', 'outerwear']
        significant_items = [
            item for item in items
            if any(matches_category(item.category, cat) for cat in significant_categories)
        ]
        
        if not significant_items:
            return GateResult(
                gate_name=GateName.WEATHER_MISMATCH,
                triggered=False,
                score_cap=10.0,
                reason="No significant items to check weather compatibility"
            )
        
        # Count mismatches
        mismatches = []
        weather_lower = weather.lower().strip()
        
        for item in significant_items:
            warmth = get_warmth_value(item)
            
            # Hot weather + high warmth
            if weather_lower in ['hot', 'warm', 'sunny', 'summer'] and warmth >= 4:
                mismatches.append(f"{item.category} (warmth={warmth}) too warm for {weather}")
            
            # Cold weather + low warmth
            elif weather_lower in ['cold', 'freezing', 'winter', 'snowy'] and warmth <= 2:
                mismatches.append(f"{item.category} (warmth={warmth}) too cold for {weather}")
            
            # Rainy but no protection
            elif weather_lower in ['rainy', 'wet'] and not has_weather_compatibility(item, weather):
                # Only flag if it's an outer layer
                if matches_category(item.category, 'outerwear'):
                    mismatches.append(f"{item.category} lacks rain protection")
        
        # Trigger if >30% of significant items mismatch
        mismatch_rate = len(mismatches) / len(significant_items)
        triggered = mismatch_rate > 0.3
        
        return GateResult(
            gate_name=GateName.WEATHER_MISMATCH,
            triggered=triggered,
            score_cap=4.0 if triggered else 10.0,
            reason=(
                f"Weather mismatch: {', '.join(mismatches[:2])}"
                if triggered else
                f"Weather compatibility OK for {weather}"
            ),
            metadata={
                'weather': weather,
                'mismatches': mismatches,
                'mismatch_rate': mismatch_rate,
                'significant_item_count': len(significant_items)
            }
        )
    
    def check_sporty_formal(
        self,
        items: List[ScorecardItemView]
    ) -> GateResult:
        """
        Gate 3: Sporty + Formal.
        
        Triggers if outfit contains both sporty/athletic items AND formal items
        (formality >= 4).
        
        Caps score at 4.0 (severe style clash).
        
        Args:
            items: Outfit items
            
        Returns:
            GateResult
        """
        sporty_items = []
        formal_items = []
        
        for item in items:
            formality = get_formality_value(item)
            
            # Check if sporty
            if is_sporty_category(item.category) or has_sporty_tags(item):
                sporty_items.append(item.category)
            
            # Check if formal
            if formality >= 4:
                formal_items.append(f"{item.category} (formality={formality})")
        
        triggered = bool(sporty_items and formal_items)
        
        return GateResult(
            gate_name=GateName.SPORTY_FORMAL,
            triggered=triggered,
            score_cap=4.0 if triggered else 10.0,
            reason=(
                f"Sporty items ({', '.join(sporty_items[:2])}) clash with formal items ({', '.join(formal_items[:2])})"
                if triggered else
                "No sporty-formal conflict"
            ),
            metadata={
                'sporty_items': sporty_items,
                'formal_items': formal_items
            }
        )
    
    def check_required_layers(
        self,
        items: List[ScorecardItemView],
        required_categories: List[str]
    ) -> GateResult:
        """
        Gate 4: Required Layers.
        
        Triggers if outfit is missing required categories.
        Used primarily for rating endpoint (not generation).
        
        Caps score at 5.0 (incomplete outfit).
        
        Args:
            items: Outfit items
            required_categories: Categories that must be present (e.g., ['top', 'bottom'])
            
        Returns:
            GateResult
        """
        present_categories = {item.category.lower() for item in items}
        missing = []
        
        for required in required_categories:
            required_lower = required.lower()
            # Check if any item matches this required category (including aliases)
            if not any(matches_category(item.category, required_lower) for item in items):
                missing.append(required)
        
        triggered = bool(missing)
        
        return GateResult(
            gate_name=GateName.REQUIRED_LAYERS,
            triggered=triggered,
            score_cap=5.0 if triggered else 10.0,
            reason=(
                f"Missing required categories: {', '.join(missing)}"
                if triggered else
                "All required categories present"
            ),
            metadata={
                'required_categories': required_categories,
                'missing_categories': missing,
                'present_categories': list(present_categories)
            }
        )
    
    def get_active_gate_cap(self, gate_results: List[GateResult]) -> float:
        """
        Get the most restrictive score cap from triggered gates.
        
        Args:
            gate_results: All gate check results
            
        Returns:
            Lowest score cap from triggered gates (10.0 if none triggered)
        """
        triggered_gates = [g for g in gate_results if g.triggered]
        
        if not triggered_gates:
            return 10.0
        
        return min(g.score_cap for g in triggered_gates)
