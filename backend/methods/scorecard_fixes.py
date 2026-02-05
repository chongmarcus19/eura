"""
Scorecard Fix Suggestions

Generates actionable fix suggestions based on scorecard evaluation results.
"""

import sys
from pathlib import Path
from typing import Optional, List

# Add backend to path if not already there
backend_path = Path(__file__).parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from models.scorecard_models import OutfitScore, DimensionName, ScorecardItemView


class ScorecardFixes:
    """Generates fix suggestions for low-scoring outfits."""
    
    def __init__(self):
        """Initialize fix generator."""
        pass
    
    def identify_weakest_dimension(self, score: OutfitScore) -> Optional[DimensionName]:
        """
        Identify the weakest scoring dimension.
        
        Args:
            score: OutfitScore with dimensions
            
        Returns:
            DimensionName of weakest dimension, or None
        """
        if not score.dimensions:
            return None
        
        weakest = min(score.dimensions, key=lambda d: d.adjusted_score)
        return weakest.dimension
    
    def generate_fix(
        self,
        score: OutfitScore,
        items: List[ScorecardItemView],
        anchored_item_ids: List[str],
        anchored_categories: List[str]
    ) -> Optional['FixSuggestion']:
        """
        Generate a fix suggestion based on evaluation results.
        
        Args:
            score: Complete outfit score
            items: Normalized items
            anchored_item_ids: Items that cannot be changed
            anchored_categories: Categories that cannot be changed
            
        Returns:
            FixSuggestion or None
        """
        # Simple heuristic-based fix generation
        suggestions = []
        
        # If gate triggered, address the gate
        triggered_gates = [g for g in score.gates if g.triggered]
        if triggered_gates:
            gate = triggered_gates[0]
            reasoning = f"Fix the issue: {gate.reason}"
            suggestions.append(reasoning)
        
        # If penalties, address the penalty
        triggered_penalties = [p for p in score.penalties if p.triggered]
        if triggered_penalties:
            penalty = triggered_penalties[0]
            reasoning = f"Improve: {penalty.reason}"
            suggestions.append(reasoning)
        
        # If weakest dimension, address it
        if score.weakest_dimension:
            weakest_dim = next((d for d in score.dimensions if d.dimension == score.weakest_dimension), None)
            if weakest_dim and weakest_dim.adjusted_score < 6.0:
                reasoning = f"Strengthen {score.weakest_dimension.value}: {weakest_dim.reasoning}"
                suggestions.append(reasoning)
        
        if suggestions:
            return FixSuggestion(reasoning=suggestions[0])
        
        return None


class FixSuggestion:
    """Simple fix suggestion."""
    def __init__(self, reasoning: str):
        self.reasoning = reasoning
