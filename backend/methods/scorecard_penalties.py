"""
Scorecard Penalties (Soft Reductions)

Soft penalties that reduce scores for aesthetic issues without hard-failing.
Applied after gates but before LLM evaluation.
"""

from typing import List, Dict, Any
from collections import Counter
import sys
from pathlib import Path

# Add backend to path if not already there
backend_path = Path(__file__).parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from models.scorecard_models import PenaltyResult, PenaltyName, ScorecardItemView
from methods.scorecard_adapter import get_tone_category


class ScorecardPenalties:
    """Evaluates soft penalties for outfit scoring."""
    
    def __init__(self):
        """Initialize penalty checker."""
        pass
    
    def check_all_penalties(
        self,
        items: List[ScorecardItemView],
        targets: Dict[str, Any] | None = None,
        recent_outfit_item_ids: set | None = None,
        anchor_item_ids: set | None = None
    ) -> List[PenaltyResult]:
        """
        Check all penalties for an outfit.

        Args:
            items: Normalized outfit items
            targets: Optional target context (formality, weather, etc.)
            recent_outfit_item_ids: Set of item IDs from recent outfits (for variety)
            anchor_item_ids: Set of anchor item IDs to exempt from recency penalty

        Returns:
            List of PenaltyResult objects
        """
        targets = targets or {}
        results = []

        # Penalty 1: Color Overload
        results.append(self.check_color_overload(items))

        # Penalty 2: Tone Mixing
        results.append(self.check_tone_mixing(items))

        # Penalty 3: Pattern Clash
        results.append(self.check_pattern_clash(items))

        # Penalty 4: Footwear Formality Mismatch (only for formal contexts)
        results.append(self.check_footwear_formality_mismatch(
            items,
            target_formality=targets.get('formality')
        ))

        # Penalty 5: Low Data Quality
        results.append(self.check_data_quality(items))

        # Penalty 6: Recent Item Usage (encourages variety)
        results.append(self.check_recent_item_usage(
            items,
            recent_outfit_item_ids=recent_outfit_item_ids,
            anchor_item_ids=anchor_item_ids
        ))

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

    def check_footwear_formality_mismatch(
        self,
        items: List[ScorecardItemView],
        target_formality: int | None = None
    ) -> PenaltyResult:
        """
        Penalty 4: Footwear Formality Mismatch.

        Penalizes casual footwear at formal occasions, regardless of tags.
        This catches sneakers at formal events even without 'athletic' tag.

        Per reviewer: Only trigger when target_formality >= 7 AND shoe formality <= 4.
        Don't penalize for casual/creative contexts where sneakers are fine.

        Penalty: -1.0 for casual shoes at formal occasion.

        Args:
            items: Outfit items
            target_formality: Target formality level (1-10), or None if not specified

        Returns:
            PenaltyResult
        """
        from methods.scorecard_adapter import matches_category, get_formality_value

        # Find shoes
        shoes = [item for item in items if matches_category(item.category, 'shoes')]

        if not shoes:
            return PenaltyResult(
                penalty_name=PenaltyName.FOOTWEAR_FORMALITY_MISMATCH,
                triggered=False,
                penalty_amount=0.0,
                reason="No footwear to check"
            )

        # Get shoe formality (use lowest if multiple)
        shoe_formalities = [get_formality_value(s) for s in shoes]
        shoe_formality = min(shoe_formalities)

        # Only check if we have a formal target context (7+ on 1-10 scale)
        # Per reviewer: casual/creative contexts allow sneakers
        if target_formality is None or target_formality < 7:
            return PenaltyResult(
                penalty_name=PenaltyName.FOOTWEAR_FORMALITY_MISMATCH,
                triggered=False,
                penalty_amount=0.0,
                reason=f"Casual context (target={target_formality}) - footwear check skipped",
                metadata={'shoe_formality': shoe_formality, 'target_formality': target_formality}
            )

        # Casual shoes (formality <= 4) with formal context (>= 7)
        if shoe_formality <= 4:
            return PenaltyResult(
                penalty_name=PenaltyName.FOOTWEAR_FORMALITY_MISMATCH,
                triggered=True,
                penalty_amount=1.0,  # Moderate penalty
                reason=f"Casual footwear (formality={shoe_formality}) at formal occasion (target={target_formality})",
                metadata={
                    'shoe_formality': shoe_formality,
                    'target_formality': target_formality,
                    'formality_gap': target_formality - shoe_formality
                }
            )

        return PenaltyResult(
            penalty_name=PenaltyName.FOOTWEAR_FORMALITY_MISMATCH,
            triggered=False,
            penalty_amount=0.0,
            reason="Footwear formality appropriate",
            metadata={'shoe_formality': shoe_formality, 'target_formality': target_formality}
        )

    def check_data_quality(self, items: List[ScorecardItemView]) -> PenaltyResult:
        """
        Penalty 5: Low Data Quality.

        Penalizes outfits where >50% of key fields are missing.
        This signals low confidence in scoring accuracy.

        Penalty: -0.5 if >50% of formality/warmth data is missing.

        Args:
            items: Outfit items

        Returns:
            PenaltyResult
        """
        missing_formality = sum(1 for item in items if item.formality is None)
        missing_warmth = sum(1 for item in items if item.warmth is None)
        total_fields = len(items) * 2  # formality + warmth per item
        missing_count = missing_formality + missing_warmth
        missing_ratio = missing_count / total_fields if total_fields > 0 else 0

        if missing_ratio > 0.5:
            return PenaltyResult(
                penalty_name=PenaltyName.LOW_DATA_QUALITY,
                triggered=True,
                penalty_amount=0.5,  # Low penalty - just a signal
                reason=(
                    f"Low data confidence: {missing_formality}/{len(items)} items missing formality, "
                    f"{missing_warmth}/{len(items)} missing warmth"
                ),
                metadata={
                    'missing_formality': missing_formality,
                    'missing_warmth': missing_warmth,
                    'missing_ratio': round(missing_ratio, 2),
                    'item_count': len(items)
                }
            )

        return PenaltyResult(
            penalty_name=PenaltyName.LOW_DATA_QUALITY,
            triggered=False,
            penalty_amount=0.0,
            reason="Data quality acceptable",
            metadata={'missing_ratio': round(missing_ratio, 2)}
        )

    def check_recent_item_usage(
        self,
        items: List[ScorecardItemView],
        recent_outfit_item_ids: set | None = None,
        anchor_item_ids: set | None = None
    ) -> PenaltyResult:
        """
        Penalty 6: Recent Item Usage.

        Penalizes outfits containing items that were used in recent outfits.
        Encourages variety in outfit suggestions across sessions.

        Anchor items (user-requested) are exempt from this penalty.

        Recency penalty calibration:
        - 0.5 per item: ~half point reduction, noticeable but not disqualifying
        - 1.5 max: equivalent to minor gate; won't disqualify good outfits alone

        Args:
            items: Outfit items
            recent_outfit_item_ids: Set of item IDs from recent outfits
            anchor_item_ids: Set of anchor item IDs to exempt from penalty

        Returns:
            PenaltyResult
        """
        if not recent_outfit_item_ids:
            return PenaltyResult(
                penalty_name=PenaltyName.RECENT_ITEM_USAGE,
                triggered=False,
                penalty_amount=0.0,
                reason="No recent outfit history available"
            )

        # Exempt anchor items from recency penalty (user explicitly requested them)
        exempt_ids = anchor_item_ids or set()

        # Find items that were recently used (excluding anchors)
        recently_used = [
            item.item_id for item in items
            if item.item_id in recent_outfit_item_ids
            and item.item_id not in exempt_ids
        ]

        if not recently_used:
            return PenaltyResult(
                penalty_name=PenaltyName.RECENT_ITEM_USAGE,
                triggered=False,
                penalty_amount=0.0,
                reason="No non-anchor items from recent outfits",
                metadata={'exempt_anchors': list(exempt_ids & recent_outfit_item_ids) if exempt_ids else []}
            )

        # Tiered penalty: 0.5 per item, capped at 1.5
        penalty_per_item = 0.5
        max_penalty = 1.5
        penalty = min(len(recently_used) * penalty_per_item, max_penalty)

        return PenaltyResult(
            penalty_name=PenaltyName.RECENT_ITEM_USAGE,
            triggered=True,
            penalty_amount=penalty,
            reason=f"{len(recently_used)} item(s) used in recent outfits (penalty: -{penalty:.1f})",
            metadata={
                'recently_used_item_ids': recently_used,
                'recent_item_count': len(recently_used),
                'exempt_anchor_ids': list(exempt_ids) if exempt_ids else []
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
