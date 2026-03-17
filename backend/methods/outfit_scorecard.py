"""
Outfit Scorecard Main Engine

Orchestrates gates → penalties → LLM evaluation flow.
Provides both single outfit scoring and batch evaluation.
"""

import json
import asyncio
import sys
from pathlib import Path
from typing import List, Dict, Any, Optional
from openai import AsyncOpenAI

from services.llm.openai_client import async_call_with_retry

# Add backend to path if not already there
backend_path = Path(__file__).parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from models.scorecard_models import (
    OutfitScore,
    DimensionScore,
    DimensionName,
    BatchEvaluationResponse,
    ScorecardItemView
)
from methods.scorecard_adapter import normalize_outfit, extract_item_ids
from methods.scorecard_gates import ScorecardGates
from methods.scorecard_penalties import ScorecardPenalties
from methods.scorecard_fixes import ScorecardFixes


class OutfitScorecard:
    """Main outfit evaluation engine implementing Gates → Penalties → LLM."""
    
    def __init__(self, openai_client: Optional[AsyncOpenAI] = None):
        """
        Initialize scorecard engine.
        
        Args:
            openai_client: OpenAI client for LLM evaluation (optional for testing)
        """
        self.gates = ScorecardGates()
        self.penalties = ScorecardPenalties()
        self.fixes = ScorecardFixes()
        self.client = openai_client
    
    async def evaluate(
        self,
        items: List[Dict[str, Any]],
        targets: Optional[Dict[str, Any]] = None,
        anchored_item_ids: List[str] = None,
        anchored_categories: List[str] = None,
        user_profile: Optional[Dict[str, Any]] = None,
        include_fix: bool = False
    ) -> OutfitScore:
        """
        Evaluate a single outfit.
        
        Args:
            items: Raw outfit items (unnormalized)
            targets: Target context (formality, weather, occasion, etc.)
            anchored_item_ids: Item UUIDs that must remain
            anchored_categories: Categories that should not be replaced
            user_profile: User preferences
            include_fix: Whether to generate fix suggestion
            
        Returns:
            Complete OutfitScore
        """
        anchored_item_ids = anchored_item_ids or []
        anchored_categories = anchored_categories or []
        targets = targets or {}
        
        # Step 1: Normalize items
        normalized_items = normalize_outfit(items)
        item_ids = extract_item_ids(items)
        
        # Step 2: Check gates
        gate_results = self.gates.check_all_gates(normalized_items, targets)
        active_gate_cap = self.gates.get_active_gate_cap(gate_results)
        
        # Step 3: Check penalties
        penalty_results = self.penalties.check_all_penalties(normalized_items, targets)
        total_penalty = self.penalties.get_total_penalty(penalty_results)
        
        # Step 4: Get LLM evaluation
        dimension_scores = await self._get_llm_evaluation(
            normalized_items,
            targets,
            user_profile,
            gate_results,
            penalty_results
        )
        
        # Step 5: Apply gates and penalties to dimension scores
        adjusted_dimensions = self._apply_constraints_to_dimensions(
            dimension_scores,
            active_gate_cap,
            total_penalty,
            gate_results,
            penalty_results
        )
        
        # Step 6: Calculate overall score (weighted average with gate cap)
        overall_score = self._calculate_overall_score(adjusted_dimensions, active_gate_cap)
        
        # Step 7: Build OutfitScore
        score = OutfitScore(
            item_ids=item_ids,
            gates=gate_results,
            active_gate_cap=active_gate_cap,
            penalties=penalty_results,
            total_penalty=total_penalty,
            dimensions=adjusted_dimensions,
            overall_score=overall_score,
            context={
                'targets': targets,
                'anchored_item_ids': anchored_item_ids,
                'anchored_categories': anchored_categories
            },
            weakest_dimension=self.fixes.identify_weakest_dimension(
                OutfitScore(
                    item_ids=item_ids,
                    gates=gate_results,
                    active_gate_cap=active_gate_cap,
                    penalties=penalty_results,
                    total_penalty=total_penalty,
                    dimensions=adjusted_dimensions,
                    overall_score=overall_score
                )
            )
        )
        
        # Step 8: Generate fix if requested
        if include_fix:
            fix_suggestion = self.fixes.generate_fix(
                score,
                normalized_items,
                anchored_item_ids,
                anchored_categories
            )
            if fix_suggestion:
                score.suggested_fix = fix_suggestion.reasoning
        
        return score
    
    async def evaluate_batch(
        self,
        outfits: List[List[Dict[str, Any]]],
        targets: Optional[Dict[str, Any]] = None,
        anchored_item_ids: List[str] = None,
        anchored_categories: List[str] = None,
        user_profile: Optional[Dict[str, Any]] = None
    ) -> BatchEvaluationResponse:
        """
        Evaluate multiple outfits in a single LLM call (batch optimization).
        
        Args:
            outfits: List of outfits, each outfit is a list of raw items
            targets: Target context
            anchored_item_ids: Anchored item IDs
            anchored_categories: Anchored categories
            user_profile: User preferences
            
        Returns:
            BatchEvaluationResponse with ranked outfits
        """
        anchored_item_ids = anchored_item_ids or []
        anchored_categories = anchored_categories or []
        targets = targets or {}
        
        # Step 1: Process gates and penalties for all outfits (deterministic)
        outfit_contexts = []
        for outfit_items in outfits:
            normalized = normalize_outfit(outfit_items)
            gates = self.gates.check_all_gates(normalized, targets)
            penalties = self.penalties.check_all_penalties(normalized, targets)
            
            outfit_contexts.append({
                'items': normalized,
                'item_ids': extract_item_ids(outfit_items),
                'gates': gates,
                'active_gate_cap': self.gates.get_active_gate_cap(gates),
                'penalties': penalties,
                'total_penalty': self.penalties.get_total_penalty(penalties)
            })
        
        # Step 2: Batch LLM evaluation (single API call for all outfits)
        batch_dimension_scores = await self._get_llm_evaluation_batch(
            [ctx['items'] for ctx in outfit_contexts],
            targets,
            user_profile
        )
        
        # Step 3: Build OutfitScore for each outfit
        scores = []
        for i, ctx in enumerate(outfit_contexts):
            dimension_scores = batch_dimension_scores[i]
            
            # Apply constraints
            adjusted_dimensions = self._apply_constraints_to_dimensions(
                dimension_scores,
                ctx['active_gate_cap'],
                ctx['total_penalty'],
                ctx['gates'],
                ctx['penalties']
            )
            
            # Calculate overall with gate cap
            overall = self._calculate_overall_score(adjusted_dimensions, ctx['active_gate_cap'])
            
            score = OutfitScore(
                item_ids=ctx['item_ids'],
                gates=ctx['gates'],
                active_gate_cap=ctx['active_gate_cap'],
                penalties=ctx['penalties'],
                total_penalty=ctx['total_penalty'],
                dimensions=adjusted_dimensions,
                overall_score=overall,
                context={
                    'targets': targets,
                    'anchored_item_ids': anchored_item_ids,
                    'anchored_categories': anchored_categories
                }
            )
            scores.append(score)
        
        # Step 4: Rank outfits by overall score
        ranked_indices = sorted(
            range(len(scores)),
            key=lambda i: scores[i].overall_score,
            reverse=True
        )
        
        # Step 5: Build response with metadata
        avg_score = sum(s.overall_score for s in scores) / len(scores) if scores else 0.0
        gate_trigger_count = sum(1 for s in scores if s.active_gate_cap < 10.0)
        
        return BatchEvaluationResponse(
            scores=scores,
            ranked_outfits=ranked_indices,
            evaluation_metadata={
                'total_outfits': len(outfits),
                'average_score': avg_score,
                'gate_triggers': gate_trigger_count,
                'best_score': scores[ranked_indices[0]].overall_score if ranked_indices else 0.0
            }
        )
    
    async def _get_llm_evaluation(
        self,
        items: List[ScorecardItemView],
        targets: Dict[str, Any],
        user_profile: Optional[Dict[str, Any]],
        gate_results: List,
        penalty_results: List
    ) -> List[DimensionScore]:
        """
        Get LLM evaluation for a single outfit.
        
        Args:
            items: Normalized outfit items
            targets: Target context
            user_profile: User preferences
            gate_results: Gate check results (for context)
            penalty_results: Penalty check results (for context)
            
        Returns:
            List of DimensionScore (raw scores from LLM)
        """
        if not self.client:
            # Return mock scores for testing
            return self._mock_dimension_scores()
        
        # Build prompt
        prompt = self._build_evaluation_prompt(
            items,
            targets,
            user_profile,
            gate_results,
            penalty_results
        )
        
        # Call LLM
        response = await async_call_with_retry(
            self.client,
            model="gpt-4o",
            messages=[
                {"role": "system", "content": "You are a professional fashion stylist evaluating outfit quality."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            response_format={"type": "json_object"}
        )
        
        # Parse response
        result = json.loads(response.choices[0].message.content)
        
        # Convert to DimensionScore objects
        dimension_scores = []
        for dim_name in ['context_fit', 'silhouette_balance', 'cohesion']:
            dim_data = result.get(dim_name, {})
            dimension_scores.append(
                DimensionScore(
                    dimension=DimensionName(dim_name),
                    raw_score=max(0.0, min(10.0, dim_data.get('score', 5.0))),
                    adjusted_score=0.0,  # Will be set later
                    reasoning=dim_data.get('reasoning', 'No reasoning provided')
                )
            )
        
        return dimension_scores
    
    async def _get_llm_evaluation_batch(
        self,
        outfits: List[List[ScorecardItemView]],
        targets: Dict[str, Any],
        user_profile: Optional[Dict[str, Any]]
    ) -> List[List[DimensionScore]]:
        """
        Get LLM evaluation for multiple outfits in one API call.
        
        Args:
            outfits: List of normalized outfit items
            targets: Target context
            user_profile: User preferences
            
        Returns:
            List of dimension scores for each outfit
        """
        if not self.client:
            # Return mock scores for testing
            return [self._mock_dimension_scores() for _ in outfits]
        
        # Build batch prompt
        prompt = self._build_batch_evaluation_prompt(outfits, targets, user_profile)
        
        # Call LLM
        response = await async_call_with_retry(
            self.client,
            model="gpt-4o",
            messages=[
                {"role": "system", "content": "You are a professional fashion stylist evaluating outfit quality."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            response_format={"type": "json_object"}
        )
        
        # Parse response
        result = json.loads(response.choices[0].message.content)
        outfits_data = result.get('outfits', [])
        
        # Convert to DimensionScore objects
        all_scores = []
        for outfit_data in outfits_data:
            dimension_scores = []
            for dim_name in ['context_fit', 'silhouette_balance', 'cohesion', 'color_harmony']:
                dim_data = outfit_data.get(dim_name, {})
                dimension_scores.append(
                    DimensionScore(
                        dimension=DimensionName(dim_name),
                        raw_score=max(0.0, min(10.0, dim_data.get('score', 5.0))),
                        adjusted_score=0.0,  # Will be set later
                        reasoning=dim_data.get('reasoning', 'No reasoning provided')
                    )
                )
            all_scores.append(dimension_scores)
        
        return all_scores
    
    def _apply_constraints_to_dimensions(
        self,
        dimension_scores: List[DimensionScore],
        gate_cap: float,
        total_penalty: float,
        gate_results: List,
        penalty_results: List
    ) -> List[DimensionScore]:
        """
        Apply penalties to dimension scores.
        Note: Gates cap overall score only, NOT individual dimensions.
        This preserves the LLM's judgment on each dimension.
        
        Args:
            dimension_scores: Raw LLM scores
            gate_cap: Active gate cap (applied to overall only)
            total_penalty: Total penalty amount
            gate_results: Gate check results
            penalty_results: Penalty check results
            
        Returns:
            Adjusted dimension scores
        """
        adjusted = []
        
        # Find triggered gates for metadata
        triggered_gates = [g for g in gate_results if g.triggered]
        gate_applied = min(triggered_gates, key=lambda g: g.score_cap).gate_name if triggered_gates else None
        penalties_applied = [p.penalty_name for p in penalty_results if p.triggered]
        
        for dim in dimension_scores:
            # Only apply penalties, keep raw score intact
            # Gates will cap the overall weighted average, not individual dims
            adjusted_score = max(0.0, dim.raw_score - total_penalty)
            
            adjusted.append(
                DimensionScore(
                    dimension=dim.dimension,
                    raw_score=dim.raw_score,
                    adjusted_score=adjusted_score,
                    reasoning=dim.reasoning,
                    gate_applied=gate_applied,
                    penalties_applied=penalties_applied
                )
            )
        
        return adjusted
    
    def _calculate_overall_score(
        self,
        dimensions: List[DimensionScore],
        gate_cap: float = 10.0
    ) -> float:
        """
        Calculate weighted overall score from dimensions.
        
        Weights (MVP - 3 dimensions):
        - context_fit: 35%
        - silhouette_balance: 30%
        - cohesion: 35%
        
        Note: Gate cap is applied to overall score, not individual dimensions.
        This preserves LLM judgment on each dimension.
        
        Args:
            dimensions: Adjusted dimension scores
            gate_cap: Maximum allowed overall score from gates
            
        Returns:
            Overall score (0-10)
        """
        weights = {
            DimensionName.CONTEXT_FIT: 0.35,
            DimensionName.SILHOUETTE_BALANCE: 0.30,
            DimensionName.COHESION: 0.35
        }
        
        weighted_sum = 0.0
        for dim in dimensions:
            weight = weights.get(dim.dimension, 0.0)
            weighted_sum += dim.adjusted_score * weight
        
        # Apply gate cap to overall score only
        return max(0.0, min(gate_cap, weighted_sum))
    
    def _build_evaluation_prompt(
        self,
        items: List[ScorecardItemView],
        targets: Dict[str, Any],
        user_profile: Optional[Dict[str, Any]],
        gate_results: List,
        penalty_results: List
    ) -> str:
        """Build LLM prompt for single outfit evaluation."""
        # Serialize items
        items_desc = []
        for item in items:
            desc = f"- {item.category}"
            if item.color:
                desc += f", {item.color}"
            if item.pattern:
                desc += f", {item.pattern}"
            if item.formality:
                desc += f" (formality: {item.formality}/5)"
            items_desc.append(desc)
        
        prompt = f"""Evaluate this outfit across 3 dimensions on a 0-10 scale:

OUTFIT ITEMS:
{chr(10).join(items_desc)}

TARGET CONTEXT:
{json.dumps(targets, indent=2)}

DIMENSIONS TO EVALUATE:
1. context_fit (35%): How well does the outfit match the occasion, formality, and weather?
2. silhouette_balance (30%): Are the proportions and fit balanced (e.g., fitted + loose)?
3. cohesion (35%): Do all items work together stylistically (no sporty+formal clashes)?

Note: Color harmony is handled separately by penalties. Focus on fit, balance, and style cohesion.

Respond in JSON format:
{{
  "context_fit": {{"score": 8.5, "reasoning": "..."}},
  "silhouette_balance": {{"score": 7.0, "reasoning": "..."}},
  "cohesion": {{"score": 9.0, "reasoning": "..."}}
}}"""
        
        return prompt
    
    def _build_batch_evaluation_prompt(
        self,
        outfits: List[List[ScorecardItemView]],
        targets: Dict[str, Any],
        user_profile: Optional[Dict[str, Any]]
    ) -> str:
        """Build LLM prompt for batch outfit evaluation."""
        outfits_desc = []
        for i, items in enumerate(outfits):
            items_str = ", ".join([f"{item.category} ({item.color or 'no color'})" for item in items])
            outfits_desc.append(f"Outfit {i+1}: {items_str}")
        
        prompt = f"""Evaluate these {len(outfits)} outfits across 3 dimensions (0-10 scale each):

{chr(10).join(outfits_desc)}

TARGET CONTEXT:
{json.dumps(targets, indent=2)}

DIMENSIONS:
1. context_fit (35%): Match with occasion/formality/weather
2. silhouette_balance (30%): Proportions and fit balance
3. cohesion (35%): Style consistency (no clashes)

Note: Color harmony handled by penalties. Focus on fit, balance, and style.

Respond in JSON:
{{
  "outfits": [
    {{
      "context_fit": {{"score": 8.5, "reasoning": "..."}},
      "silhouette_balance": {{"score": 7.0, "reasoning": "..."}},
      "cohesion": {{"score": 9.0, "reasoning": "..."}}
    }},
    ...
  ]
}}"""
        
        return prompt
    
    def _mock_dimension_scores(self) -> List[DimensionScore]:
        """Generate mock scores for testing (when no LLM client)."""
        return [
            DimensionScore(
                dimension=DimensionName.CONTEXT_FIT,
                raw_score=7.5,
                adjusted_score=0.0,
                reasoning="Mock score for testing"
            ),
            DimensionScore(
                dimension=DimensionName.SILHOUETTE_BALANCE,
                raw_score=8.0,
                adjusted_score=0.0,
                reasoning="Mock score for testing"
            ),
            DimensionScore(
                dimension=DimensionName.COHESION,
                raw_score=7.0,
                adjusted_score=0.0,
                reasoning="Mock score for testing"
            )
        ]
