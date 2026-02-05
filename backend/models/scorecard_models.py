"""
Outfit Scorecard Data Models

Pydantic models for structured outfit evaluation including gates, penalties, 
LLM dimensions, and overall scoring.
"""

from typing import Optional, List, Dict, Any, Literal
from pydantic import BaseModel, Field, field_validator
from enum import Enum


class DimensionName(str, Enum):
    """LLM-evaluated dimensions for outfit quality."""
    CONTEXT_FIT = "context_fit"
    SILHOUETTE_BALANCE = "silhouette_balance"
    COHESION = "cohesion"


class GateName(str, Enum):
    """Hard deterministic gates that cap scores."""
    FORMALITY_SPREAD = "formality_spread"
    WEATHER_MISMATCH = "weather_mismatch"
    SPORTY_FORMAL = "sporty_formal"
    REQUIRED_LAYERS = "required_layers"
    OCCASION_FORMALITY_FLOOR = "occasion_formality_floor"  # Outfit too casual for occasion
    OCCASION_FORMALITY_CEILING = "occasion_formality_ceiling"  # Outfit too formal for occasion


class PenaltyName(str, Enum):
    """Soft penalties that reduce scores."""
    COLOR_OVERLOAD = "color_overload"
    TONE_MIXING = "tone_mixing"
    PATTERN_CLASH = "pattern_clash"
    FOOTWEAR_FORMALITY_MISMATCH = "footwear_formality_mismatch"  # Casual shoes at formal occasion
    LOW_DATA_QUALITY = "low_data_quality"  # Missing formality/warmth data
    RECENT_ITEM_USAGE = "recent_item_usage"  # Items used in recent outfits (encourages variety)


class GateResult(BaseModel):
    """Result of a single gate check."""
    gate_name: GateName
    triggered: bool
    score_cap: float = Field(
        10.0, 
        ge=0.0, 
        le=10.0,
        description="Maximum allowed score if triggered (0-10)"
    )
    reason: str = Field(
        description="Human-readable explanation of why gate triggered"
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Additional context (e.g., formality values, categories)"
    )

    @field_validator('score_cap')
    @classmethod
    def clamp_score_cap(cls, v: float) -> float:
        """Ensure score cap is within valid range."""
        return max(0.0, min(10.0, v))


class PenaltyResult(BaseModel):
    """Result of a single soft penalty check."""
    penalty_name: PenaltyName
    triggered: bool
    penalty_amount: float = Field(
        0.0,
        ge=0.0,
        description="Points deducted from score (0-10)"
    )
    reason: str = Field(
        description="Human-readable explanation of penalty"
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Additional context (e.g., color counts, tone details)"
    )

    @field_validator('penalty_amount')
    @classmethod
    def clamp_penalty(cls, v: float) -> float:
        """Ensure penalty is non-negative."""
        return max(0.0, v)


class DimensionScore(BaseModel):
    """LLM-evaluated score for a single dimension."""
    dimension: DimensionName
    raw_score: float = Field(
        ge=0.0,
        le=10.0,
        description="LLM's raw score before applying gates/penalties"
    )
    adjusted_score: float = Field(
        ge=0.0,
        le=10.0,
        description="Final score after gates/penalties"
    )
    reasoning: str = Field(
        description="LLM's detailed justification for the score"
    )
    gate_applied: Optional[GateName] = Field(
        None,
        description="Gate that capped this dimension (if any)"
    )
    penalties_applied: List[PenaltyName] = Field(
        default_factory=list,
        description="Penalties that reduced this dimension"
    )

    @field_validator('raw_score', 'adjusted_score')
    @classmethod
    def clamp_scores(cls, v: float) -> float:
        """Ensure scores are within valid range."""
        return max(0.0, min(10.0, v))


class OutfitScore(BaseModel):
    """Complete scorecard for a single outfit."""
    outfit_id: Optional[str] = Field(
        None,
        description="Unique identifier for the outfit (if stored)"
    )
    item_ids: List[str] = Field(
        description="UUIDs of items in the outfit"
    )
    
    # Gates (hard constraints)
    gates: List[GateResult] = Field(
        default_factory=list,
        description="All gate checks performed"
    )
    active_gate_cap: float = Field(
        10.0,
        ge=0.0,
        le=10.0,
        description="Lowest score cap from triggered gates"
    )
    
    # Penalties (soft reductions)
    penalties: List[PenaltyResult] = Field(
        default_factory=list,
        description="All penalty checks performed"
    )
    total_penalty: float = Field(
        0.0,
        ge=0.0,
        description="Sum of all triggered penalties"
    )
    
    # LLM Dimensions
    dimensions: List[DimensionScore] = Field(
        default_factory=list,
        description="Scores for each evaluated dimension"
    )
    
    # Overall Score
    overall_score: float = Field(
        ge=0.0,
        le=10.0,
        description="Final weighted average score"
    )
    
    # Metadata
    context: Optional[Dict[str, Any]] = Field(
        None,
        description="Evaluation context (targets, anchors, etc.)"
    )
    weakest_dimension: Optional[DimensionName] = Field(
        None,
        description="Dimension with lowest adjusted score"
    )
    suggested_fix: Optional[str] = Field(
        None,
        description="High-level suggestion for improvement"
    )

    @field_validator('overall_score', 'active_gate_cap')
    @classmethod
    def clamp_overall(cls, v: float) -> float:
        """Ensure overall score is within valid range."""
        return max(0.0, min(10.0, v))

    @field_validator('total_penalty')
    @classmethod
    def clamp_penalty_total(cls, v: float) -> float:
        """Ensure total penalty is non-negative."""
        return max(0.0, v)


class FixSuggestion(BaseModel):
    """Suggested fix for the weakest dimension."""
    target_dimension: DimensionName = Field(
        description="Dimension being addressed"
    )
    current_score: float = Field(
        ge=0.0,
        le=10.0,
        description="Current score for this dimension"
    )
    fix_type: Literal["replace", "add", "remove"] = Field(
        description="Type of fix suggested"
    )
    item_to_change: Optional[str] = Field(
        None,
        description="Item ID to replace/remove (if applicable)"
    )
    item_category: Optional[str] = Field(
        None,
        description="Category of item to change"
    )
    reasoning: str = Field(
        description="Why this fix would improve the score"
    )
    expected_improvement: Optional[float] = Field(
        None,
        ge=0.0,
        description="Expected score increase (best guess)"
    )


class BatchEvaluationRequest(BaseModel):
    """Request for evaluating multiple outfits."""
    outfits: List[List[Dict[str, Any]]] = Field(
        description="List of outfits, each outfit is a list of items"
    )
    targets: Optional[Dict[str, Any]] = Field(
        None,
        description="Target context (formality, vibe, weather, etc.)"
    )
    anchored_item_ids: List[str] = Field(
        default_factory=list,
        description="Item UUIDs that must remain in outfit"
    )
    anchored_categories: List[str] = Field(
        default_factory=list,
        description="Categories that should not be replaced (e.g., 'top', 'pants')"
    )
    user_profile: Optional[Dict[str, Any]] = Field(
        None,
        description="User preferences and constraints"
    )


class BatchEvaluationResponse(BaseModel):
    """Response from batch evaluation."""
    scores: List[OutfitScore] = Field(
        description="Scorecard for each outfit"
    )
    ranked_outfits: List[int] = Field(
        description="Indices of outfits sorted by score (best first)"
    )
    evaluation_metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Aggregate stats (avg score, gate triggers, etc.)"
    )


class ScorecardItemView(BaseModel):
    """Normalized view of a closet item for scorecard evaluation.
    
    Handles the dual-level field storage in Mira's data model:
    - item_id: Always at top level
    - category: Can be top-level OR in semantic_data
    - Semantic fields: In semantic_data JSONB, with potential top-level fallbacks
    """
    item_id: str = Field(description="UUID of the item")
    category: str = Field(description="Item category (normalized)")
    
    # Semantic descriptors (from semantic_data JSONB)
    formality: Optional[int] = Field(None, ge=1, le=5)
    vibe: Optional[str] = None
    color: Optional[str] = None
    secondary_color: Optional[str] = None
    pattern: Optional[str] = None
    fit: Optional[str] = None
    length: Optional[str] = None
    sleeve_length: Optional[str] = None
    neckline: Optional[str] = None
    material: Optional[str] = None
    warmth: Optional[int] = Field(None, ge=1, le=5)
    weather_tags: List[str] = Field(default_factory=list)
    style_tags: List[str] = Field(default_factory=list)
    
    # Keep raw data for debugging
    raw_item: Dict[str, Any] = Field(
        default_factory=dict,
        description="Original item dict for debugging"
    )

    @classmethod
    def from_item(cls, item: Dict[str, Any]) -> "ScorecardItemView":
        """Create normalized view from raw database item."""
        semantic = item.get('semantic_data', {}) or {}
        
        # Validate item_id exists (critical for scorecard)
        item_id = item.get('item_id', item.get('id', ''))
        if not item_id:
            raise ValueError(
                f"Item missing required 'item_id' or 'id' field. "
                f"Keys present: {list(item.keys())}"
            )
        
        # Clamp formality and warmth to valid range (1-5)
        # Some legacy data may have values outside this range
        raw_formality = semantic.get('formality')
        formality = None
        if raw_formality is not None:
            try:
                formality = max(1, min(5, int(raw_formality)))
            except (ValueError, TypeError):
                formality = None
        
        raw_warmth = semantic.get('warmth')
        warmth = None
        if raw_warmth is not None:
            try:
                warmth = max(1, min(5, int(raw_warmth)))
            except (ValueError, TypeError):
                warmth = None
        
        return cls(
            item_id=item_id,
            category=item.get('category') or semantic.get('category', 'unknown'),
            formality=formality,
            vibe=semantic.get('vibe'),
            color=semantic.get('color') or item.get('color'),
            secondary_color=semantic.get('secondary_color'),
            pattern=semantic.get('pattern'),
            fit=semantic.get('fit'),
            length=semantic.get('length'),
            sleeve_length=semantic.get('sleeve_length'),
            neckline=semantic.get('neckline'),
            material=semantic.get('material'),
            warmth=warmth,
            weather_tags=semantic.get('weather_tags', []) or [],
            style_tags=semantic.get('style_tags', []) or [],
            raw_item=item
        )
