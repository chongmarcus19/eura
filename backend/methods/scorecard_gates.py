"""
Scorecard Gates (Hard Constraints)

Deterministic checks that cap outfit scores when critical rules are violated.
Gates implement the "Gates → Penalties → LLM" architecture.
"""

from typing import List, Dict, Any, Optional
import sys
from pathlib import Path

# Add backend to path if not already there
backend_path = Path(__file__).parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from models.scorecard_models import GateResult, GateName, ScorecardItemView
from methods.scorecard_adapter import (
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
        
        # Gate 4: Occasion Formality Floor
        if 'formality' in targets:
            results.append(self.check_occasion_formality_floor(items, targets['formality']))

        # Gate 5: Occasion Formality Ceiling (overdressed)
        if 'formality' in targets:
            results.append(self.check_occasion_formality_ceiling(items, targets['formality']))

        # Gate 6: Required Layers (only for rating, not generation)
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
        Gate 2: Weather Mismatch (Enhanced with critical violations).

        Triggers if significant outfit items are incompatible with weather.

        Critical violations (instant fail with cap 3.0):
        - warmth=5 item in hot weather (wool coat in summer)
        - warmth=1 item in cold weather (tank top in winter)

        Standard violations (>30% threshold, cap 4.0):
        - Heavy items (warmth >= 4) in hot weather
        - Light items (warmth <= 2) in cold weather
        - No water-resistant outerwear in rainy weather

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

        mismatches = []
        critical_mismatches = []  # Absolute violations
        weather_lower = weather.lower().strip()

        for item in significant_items:
            warmth = get_warmth_value(item)

            # Hot weather checks
            if weather_lower in ['hot', 'warm', 'sunny', 'summer']:
                if warmth >= 5:  # CRITICAL: warmth=5 in hot is always wrong
                    critical_mismatches.append(f"{item.category} (warmth=5) in hot weather")
                elif warmth >= 4:
                    mismatches.append(f"{item.category} (warmth={warmth}) too warm for {weather}")

            # Cold weather checks
            elif weather_lower in ['cold', 'freezing', 'winter', 'snowy']:
                if warmth <= 1:  # CRITICAL: warmth=1 in cold is always wrong
                    critical_mismatches.append(f"{item.category} (warmth=1) in cold weather")
                elif warmth <= 2:
                    mismatches.append(f"{item.category} (warmth={warmth}) too cold for {weather}")

            # Rainy weather (unchanged)
            elif weather_lower in ['rainy', 'wet'] and not has_weather_compatibility(item, weather):
                if matches_category(item.category, 'outerwear'):
                    mismatches.append(f"{item.category} lacks rain protection")

        # Critical mismatches trigger immediately (regardless of count)
        if critical_mismatches:
            return GateResult(
                gate_name=GateName.WEATHER_MISMATCH,
                triggered=True,
                score_cap=3.0,  # Severe cap for critical violations
                reason=f"Critical weather violation: {critical_mismatches[0]}",
                metadata={
                    'weather': weather,
                    'critical_mismatches': critical_mismatches,
                    'mismatches': mismatches,
                    'significant_item_count': len(significant_items)
                }
            )

        # Existing percentage-based logic
        mismatch_rate = len(mismatches) / len(significant_items) if significant_items else 0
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
    
    def check_occasion_formality_floor(
        self,
        items: List[ScorecardItemView],
        target_formality: int
    ) -> GateResult:
        """
        Gate 4: Occasion Formality Floor.
        
        Triggers if outfit's average formality is significantly below what the occasion requires.
        This catches cases like wearing gym clothes to a formal event.
        
        Rules:
        - If target formality is 5 (very formal) and outfit avg ≤ 2: cap at 2.0 (critical mismatch)
        - If target formality is 4-5 and outfit avg ≤ 2: cap at 3.0 (severe underdressed)
        - If absolute diff ≥ 2: cap at 5.0 (moderate underdressed)
        
        Args:
            items: Outfit items
            target_formality: Target formality level (1-5)
            
        Returns:
            GateResult
        """
        formalities = [get_formality_value(item) for item in items]
        
        if not formalities:
            return GateResult(
                gate_name=GateName.OCCASION_FORMALITY_FLOOR,
                triggered=False,
                score_cap=10.0,
                reason="No items with formality data"
            )
        
        avg_formality = sum(formalities) / len(formalities)
        formality_diff = target_formality - avg_formality
        
        # Critical: Very formal occasion (5) with athletic/casual wear (≤2)
        if target_formality >= 5 and avg_formality <= 2:
            return GateResult(
                gate_name=GateName.OCCASION_FORMALITY_FLOOR,
                triggered=True,
                score_cap=2.0,
                reason=(
                    f"Critical underdressed: outfit avg formality {avg_formality:.1f} "
                    f"far below target {target_formality} (black tie / formal event)"
                ),
                metadata={
                    'avg_formality': avg_formality,
                    'target_formality': target_formality,
                    'formality_diff': formality_diff,
                    'formalities': formalities
                }
            )
        
        # Severe: Formal occasion (4-5) with casual wear (≤2.5)
        # This catches t-shirts (formality 2) even when paired with slightly nicer pants
        if target_formality >= 4 and avg_formality <= 2.5:
            return GateResult(
                gate_name=GateName.OCCASION_FORMALITY_FLOOR,
                triggered=True,
                score_cap=3.0,
                reason=(
                    f"Severe underdressed: outfit avg formality {avg_formality:.1f} "
                    f"far below target {target_formality} (business/formal)"
                ),
                metadata={
                    'avg_formality': avg_formality,
                    'target_formality': target_formality,
                    'formality_diff': formality_diff,
                    'formalities': formalities
                }
            )
        
        # Moderate: Significant gap (≥1.5 levels) - tightened from 2
        if formality_diff >= 1.5:
            return GateResult(
                gate_name=GateName.OCCASION_FORMALITY_FLOOR,
                triggered=True,
                score_cap=5.0,
                reason=(
                    f"Underdressed: outfit avg formality {avg_formality:.1f} "
                    f"is {formality_diff:.1f} levels below target {target_formality}"
                ),
                metadata={
                    'avg_formality': avg_formality,
                    'target_formality': target_formality,
                    'formality_diff': formality_diff,
                    'formalities': formalities
                }
            )
        
        # Pass: Formality is appropriate
        return GateResult(
            gate_name=GateName.OCCASION_FORMALITY_FLOOR,
            triggered=False,
            score_cap=10.0,
            reason=f"Formality appropriate: outfit avg {avg_formality:.1f} vs target {target_formality}",
            metadata={
                'avg_formality': avg_formality,
                'target_formality': target_formality,
                'formality_diff': formality_diff,
                'formalities': formalities
            }
        )

    def check_occasion_formality_ceiling(
        self,
        items: List[ScorecardItemView],
        target_formality: int
    ) -> GateResult:
        """
        Gate 5: Occasion Formality Ceiling (Overdressed).

        Triggers if outfit is significantly OVERDRESSED for the occasion.

        Hybrid approach per reviewers:
        1. max-based: If target <= 2 AND max_formality >= 5 (tux-level item), definitely overdressed
        2. avg-based: If avg_formality - target >= 2 AND min > target, uniform overdressing
        3. min-check: Only trigger avg-based if min_formality > target (intentional contrast OK)

        Example scenarios:
        - Tuxedo at dive bar (target=2, max=5): TRIGGERS (max check)
        - Blazer + jeans at brunch (target=2, min=2, avg=3): PASSES (intentional contrast)
        - Full suit at casual coffee (target=2, min=4, avg=4): TRIGGERS (uniform overdressing)

        Args:
            items: Outfit items
            target_formality: Target formality level (1-5)

        Returns:
            GateResult
        """
        formalities = [get_formality_value(item) for item in items]

        if not formalities:
            return GateResult(
                gate_name=GateName.OCCASION_FORMALITY_CEILING,
                triggered=False,
                score_cap=10.0,
                reason="No items with formality data"
            )

        min_formality = min(formalities)
        max_formality = max(formalities)
        avg_formality = sum(formalities) / len(formalities)
        overdressed_diff = avg_formality - target_formality

        # Check 1: Tux-level item on casual occasion
        # target <= 2 (casual) AND any item at formality 5 (black-tie level)
        if target_formality <= 2 and max_formality >= 5:
            return GateResult(
                gate_name=GateName.OCCASION_FORMALITY_CEILING,
                triggered=True,
                score_cap=3.0,  # Severe - tuxedo at dive bar is a 3 at best
                reason=(
                    f"Severely overdressed: formal item (formality={max_formality}) "
                    f"at very casual occasion (target={target_formality})"
                ),
                metadata={
                    'min_formality': min_formality,
                    'max_formality': max_formality,
                    'avg_formality': avg_formality,
                    'target_formality': target_formality,
                    'trigger_reason': 'max_formality_check'
                }
            )

        # Check 2: Uniform overdressing (all items above target)
        # Only trigger if min_formality > target (no intentional contrast)
        # AND avg significantly above target
        if overdressed_diff >= 2 and min_formality > target_formality:
            return GateResult(
                gate_name=GateName.OCCASION_FORMALITY_CEILING,
                triggered=True,
                score_cap=4.5,  # Moderate
                reason=(
                    f"Overdressed: entire outfit formal (min={min_formality}, avg={avg_formality:.1f}) "
                    f"for occasion (target={target_formality})"
                ),
                metadata={
                    'min_formality': min_formality,
                    'max_formality': max_formality,
                    'avg_formality': avg_formality,
                    'target_formality': target_formality,
                    'trigger_reason': 'uniform_overdressing'
                }
            )

        return GateResult(
            gate_name=GateName.OCCASION_FORMALITY_CEILING,
            triggered=False,
            score_cap=10.0,
            reason=f"Formality appropriate: outfit avg {avg_formality:.1f} vs target {target_formality}",
            metadata={
                'min_formality': min_formality,
                'max_formality': max_formality,
                'avg_formality': avg_formality,
                'target_formality': target_formality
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
