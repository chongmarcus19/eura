"""
Scorecard Penalties (Soft Reductions)

Soft penalties that reduce scores for aesthetic issues without hard-failing.
Applied after gates but before LLM evaluation.
"""

from typing import List, Dict, Any
from collections import Counter
from backend.models.scorecard_models import PenaltyResult, PenaltyName, ScorecardItemView
from backend.methods.scorecard_adapter import get_tone_category


class ScorecardPenalties:
    """Evaluates soft penalties for outfit scoring."""
    
    def __init__(self):
        """Initialize penalty checker."""
        pass
    
    def check_all_penalties(
        self,
        items: List[ScorecardItemView]
    ) -> List[PenaltyResult]:
        """
        Check all penalties for an outfit.
        
        Args:
            items: Normalized outfit items
            
        Returns:
            List of PenaltyResult objects
        """
        results = []
        
        # Penalty 1: Color Overload
        results.append(self.check_color_overload(items))
        
        # Penalty 2: Tone Mixing
        results.append(self.check_tone_mixing(items))
        
        # Penalty 3: Pattern Clash
        results.append(self.check_pattern_clash(items))
        
        return results
    
    def check_color_overload(
        self,
        items: List[ScorecardItemView]
    ) -> PenaltyResult:
        """
        Penalty 1: Color Overload.
        
        Penalizes outfits with too many distinct colors (>4 excluding neutrals).
        
        Penalty: -1.0 per color beyond 4.
        
        Args:
            items: Outfit items
            
        Returns:
            PenaltyResult
        """
        # Define neutral colors that don't count toward limit
        neutrals = {
            'black', 'white', 'gray', 'grey', 'beige', 'cream',
            'ivory', 'tan', 'khaki', 'brown', 'nude', 'navy'
        }
        
        # Collect all non-neutral colors
        colors = []
        for item in items:
            if item.color:
                color_lower = item.color.lower().strip()
                if color_lower not in neutrals:
                    colors.append(color_lower)
            
            if item.secondary_color:
                sec_lower = item.secondary_color.lower().strip()
                if sec_lower not in neutrals:
                    colors.append(sec_lower)
        
        # Count unique non-neutral colors
        unique_colors = set(colors)
        color_count = len(unique_colors)
        
        # Tiered penalty: 3 colors = -0.5, 4+ colors = -1.5
        if color_count <= 2:
            triggered = False
            penalty = 0.0
            reason = f"{color_count} non-neutral colors is acceptable"
        elif color_count == 3:
            triggered = True
            penalty = 0.5
            reason = f"3 non-neutral colors (minor overload, penalty: -0.5)"
        else:  # 4+
            triggered = True
            penalty = 1.5
            reason = f"{color_count} non-neutral colors (major overload, penalty: -1.5)"
        
        return PenaltyResult(
            penalty_name=PenaltyName.COLOR_OVERLOAD,
            triggered=triggered,
            penalty_amount=penalty,
            reason=reason,
            metadata={
                'non_neutral_colors': list(unique_colors),
                'color_count': color_count
            }
        )
    
    def check_tone_mixing(
        self,
        items: List[ScorecardItemView]
    ) -> PenaltyResult:
        """
        Penalty 2: Tone Mixing (Warm + Cool).
        
        Penalizes mixing warm and cool tones without sufficient neutrals.
        
        Penalty: -1.5 if both warm and cool present with <50% neutrals.
        
        Args:
            items: Outfit items
            
        Returns:
            PenaltyResult
        """
        warm_items = []
        cool_items = []
        neutral_items = []
        
        for item in items:
            if not item.color:
                continue
            
            tone = get_tone_category(item.color)
            
            if tone == 'warm':
                warm_items.append(f"{item.category} ({item.color})")
            elif tone == 'cool':
                cool_items.append(f"{item.category} ({item.color})")
            else:
                neutral_items.append(f"{item.category} ({item.color})")
        
        total_items = len(warm_items) + len(cool_items) + len(neutral_items)
        
        if total_items == 0:
            return PenaltyResult(
                penalty_name=PenaltyName.TONE_MIXING,
                triggered=False,
                penalty_amount=0.0,
                reason="No color data to evaluate tone mixing"
            )
        
        # Trigger if both warm and cool present
        has_both_tones = bool(warm_items and cool_items)
        neutral_ratio = len(neutral_items) / total_items
        
        if not has_both_tones:
            triggered = False
            penalty = 0.0
            reason = "Not mixing warm and cool tones"
        else:
            # Tiered penalty based on neutral ratio
            if neutral_ratio == 0:
                triggered = True
                penalty = 1.0
                reason = "Mixing warm/cool tones with no neutrals (penalty: -1.0)"
            elif neutral_ratio < 0.5:
                triggered = True
                penalty = 0.5
                reason = f"Mixing warm/cool tones with low neutrals ({neutral_ratio:.0%}, penalty: -0.5)"
            else:
                triggered = False
                penalty = 0.0
                reason = f"Tone mixing acceptable with adequate neutrals ({neutral_ratio:.0%})"
        
        return PenaltyResult(
            penalty_name=PenaltyName.TONE_MIXING,
            triggered=triggered,
            penalty_amount=penalty,
            reason=(
                f"Mixing warm and cool tones without enough neutrals (penalty: -{penalty:.1f})"
                if triggered else
                f"Tone balance acceptable ({neutral_ratio:.0%} neutrals)"
            ),
            metadata={
                'warm_items': warm_items,
                'cool_items': cool_items,
                'neutral_items': neutral_items,
                'neutral_ratio': neutral_ratio
            }
        )
    
    def check_pattern_clash(
        self,
        items: List[ScorecardItemView]
    ) -> PenaltyResult:
        """
        Penalty 3: Pattern Clash.
        
        Penalizes outfits with multiple bold/busy patterns competing for attention.
        
        Penalty: -1.0 per extra bold pattern beyond 1.
        
        Args:
            items: Outfit items
            
        Returns:
            PenaltyResult
        """
        # Define bold patterns that clash
        bold_patterns = {
            'stripes', 'striped', 'plaid', 'checkered', 'checkerboard',
            'floral', 'animal_print', 'leopard', 'zebra', 'polka_dot',
            'geometric', 'paisley', 'abstract'
        }
        
        # Count items with bold patterns
        patterned_items = []
        for item in items:
            if not item.pattern:
                continue
            
            pattern_lower = item.pattern.lower().strip()
            
            # Check if pattern is bold
            if any(bold in pattern_lower for bold in bold_patterns):
                patterned_items.append(f"{item.category} ({item.pattern})")
        
        pattern_count = len(patterned_items)
        
        # Tiered penalty: 2 patterns = -0.5, 3+ patterns = -1.5
        if pattern_count <= 1:
            triggered = False
            penalty = 0.0
            reason = f"{pattern_count} bold pattern(s) is acceptable"
        elif pattern_count == 2:
            triggered = True
            penalty = 0.5
            reason = "2 bold patterns (minor clash risk, penalty: -0.5)"
        else:  # 3+
            triggered = True
            penalty = 1.5
            reason = f"{pattern_count} bold patterns (major clash risk, penalty: -1.5)"
        
        return PenaltyResult(
            penalty_name=PenaltyName.PATTERN_CLASH,
            triggered=triggered,
            penalty_amount=penalty,
            reason=reason,
            metadata={
                'patterned_items': patterned_items,
                'pattern_count': pattern_count
            }
        )
    
    def get_total_penalty(self, penalty_results: List[PenaltyResult]) -> float:
        """
        Sum all triggered penalties, capped at 4.0.
        
        Args:
            penalty_results: All penalty check results
            
        Returns:
            Total penalty amount to subtract from scores (max 4.0)
        """
        total = sum(p.penalty_amount for p in penalty_results if p.triggered)
        return min(total, 4.0)
