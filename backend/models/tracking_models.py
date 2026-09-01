"""
AI Quality Tracking Data Models

Pydantic models for tracking Mart interactions and outfit generations
to improve personalization and recommendation quality.
"""

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, validator


class MartEventType(str, Enum):
    """Types of Mart interaction events."""

    IMPRESSION = "impression"  # Product shown to user
    CARD_CLICK = "card_click"  # User tapped product card
    MODAL_OPEN = "modal_open"  # User opened product detail modal
    LIKE = "like"  # User liked product
    UNLIKE = "unlike"  # User unliked product
    BUY_CLICK = "buy_click"  # User clicked "Shop" button


class MartEventCreate(BaseModel):
    """Request to log a Mart interaction event."""

    event_type: MartEventType
    product_id: str = Field(..., description="Product identifier from shopping API")
    drop_id: UUID | None = Field(None, description="Active Mart edition UUID")
    gap_id: str | None = Field(None, description="UUID of related closet gap")
    session_id: str | None = Field(None, description="Session ID for funnel tracking")
    metadata: dict[str, Any] | None = Field(
        default_factory=dict, description="Additional context: price, category, position, etc."
    )


class MartEventBatchCreate(BaseModel):
    """Request to log multiple Mart events at once (mobile optimization)."""

    events: list[MartEventCreate] = Field(..., description="List of events to log")

    class Config:
        json_schema_extra = {
            "example": {
                "events": [
                    {
                        "event_type": "impression",
                        "product_id": "prod_001",
                        "session_id": "sess_abc",
                        "metadata": {"position": 1},
                    },
                    {"event_type": "card_click", "product_id": "prod_001", "session_id": "sess_abc"},
                ]
            }
        }


class MartEventBatchResponse(BaseModel):
    """Response after batch logging Mart events."""

    events_logged: int
    event_ids: list[str]


class MartEventResponse(BaseModel):
    """Response after logging Mart event."""

    id: str
    user_id: str
    event_type: MartEventType
    product_id: str
    gap_id: str | None
    session_id: str | None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class OutfitAction(str, Enum):
    """User actions on generated outfits."""

    SAVED = "saved"  # User saved the outfit
    DISMISSED = "dismissed"  # User explicitly rejected
    IGNORED = "ignored"  # Shown but no action taken
    WORN = "worn"  # User marked as worn
    REGENERATED = "regenerated"  # User requested a new outfit
    ITEM_SWAPPED = "item_swapped"  # User swapped an item in the outfit


class OutfitGenerationCreate(BaseModel):
    """Request to log an outfit generation."""

    outfit_items: list[str] = Field(..., description="List of closet item UUIDs")
    generation_context: dict[str, Any] | None = Field(
        default_factory=dict, description="Context: occasion, weather, anchor_item, etc."
    )
    outfit_metadata: dict[str, Any] | None = Field(
        default_factory=dict, description="Computed metrics: formality, color_harmony, style_fit"
    )
    # Optional: record the user action atomically in the same request
    user_action: OutfitAction | None = Field(
        None, description="If known at creation time (e.g. 'saved'), set here to avoid a separate PATCH"
    )
    saved_outfit_id: str | None = Field(None, description="Saved outfit UUID — required when user_action is 'saved'")


class OutfitGenerationUpdate(BaseModel):
    """Update outfit generation with user action."""

    user_action: OutfitAction
    saved_outfit_id: str | None = Field(None, description="UUID if outfit was saved")


class OutfitGenerationResponse(BaseModel):
    """Response after logging outfit generation."""

    id: str
    user_id: str
    outfit_items: list[str] = Field(default_factory=list)
    generation_context: dict[str, Any] = Field(default_factory=dict)
    outfit_metadata: dict[str, Any] = Field(default_factory=dict)
    shown_at: datetime
    user_action: OutfitAction | None
    action_at: datetime | None
    saved_outfit_id: str | None


class MartAnalytics(BaseModel):
    """Analytics summary for Mart interactions."""

    total_impressions: int
    total_clicks: int
    total_likes: int
    total_buy_clicks: int
    click_through_rate: float = Field(..., description="Clicks / Impressions")
    like_rate: float = Field(..., description="Likes / Clicks")
    buy_click_rate: float = Field(..., description="Buy clicks / Clicks")
    top_products: list[dict[str, Any]] = Field(default_factory=list, description="Most engaged products")


class OutfitGenerationAnalytics(BaseModel):
    """Analytics summary for outfit generations."""

    total_generated: int
    total_saved: int
    total_dismissed: int
    total_ignored: int
    save_rate: float = Field(..., description="Saved / Generated")
    dismiss_rate: float = Field(..., description="Dismissed / Generated")
    popular_combinations: list[dict[str, Any]] = Field(
        default_factory=list, description="Item combinations that get saved most"
    )


# ============================================================================
# Style DNA Snapshots (Taste Evolution)
# ============================================================================


class StyleDNATrigger(str, Enum):
    """Events that trigger style DNA snapshots."""

    WEEKLY = "weekly"
    CLOSET_CHANGE = "closet_change"
    MANUAL = "manual"
    ONBOARDING = "onboarding"


class StyleDNASnapshotCreate(BaseModel):
    """Request to create style DNA snapshot."""

    style_dials: dict[str, float] = Field(..., description="Current dial positions")
    color_palette: dict[str, Any] | None = Field(None, description="Color preferences")
    colors_i_like: list[str] | None = Field(None, description="Favorite colors")
    trigger_event: StyleDNATrigger
    items_count: int | None = Field(None, description="Items in closet")
    outfits_created: int | None = Field(None, description="Total outfits")
    notes: str | None = Field(None, description="Context notes")


class StyleDNASnapshotResponse(BaseModel):
    """Response after creating snapshot."""

    id: str
    user_id: str
    style_dials: dict[str, float]
    color_palette: dict[str, Any] | None
    colors_i_like: list[str] | None
    trigger_event: StyleDNATrigger
    items_count: int | None
    outfits_created: int | None
    snapshot_at: datetime
    notes: str | None


class StyleDNAHistory(BaseModel):
    """Historical style evolution data."""

    snapshots: list[StyleDNASnapshotResponse]
    total_count: int
    earliest_snapshot: datetime | None
    latest_snapshot: datetime | None


# ============================================================================
# Gap Resolution Events (Mart ROI)
# ============================================================================


class StyleDNADiff(BaseModel):
    """Response model for Style DNA snapshot comparison."""

    from_snapshot: dict[str, Any] = Field(..., description="Earlier snapshot info")
    to_snapshot: dict[str, Any] = Field(..., description="Later snapshot info")
    time_difference_days: int = Field(..., description="Days between snapshots")
    wardrobe_growth: dict[str, Any] = Field(..., description="Items added and growth %")
    category_changes: dict[str, Any] = Field(..., description="Category distribution changes")
    color_changes: dict[str, Any] = Field(..., description="Color distribution changes")
    brand_changes: dict[str, Any] = Field(..., description="Brand discovery metrics")
    formality_shift: dict[str, Any] = Field(..., description="Formality level changes")


class GapResolutionType(str, Enum):
    """Types of gap resolution."""

    MART_PURCHASE = "mart_purchase"
    MANUAL_ADD = "manual_add"
    GIFT = "gift"


class GapResolutionCreate(BaseModel):
    """Request to log gap resolution."""

    gap_id: str | None = Field(None, description="Gap UUID if tracked")
    gap_category: str = Field(..., description="Type of gap filled")
    gap_context: dict[str, Any] | None = Field(default_factory=dict)
    product_id: str | None = Field(None, description="Product that filled gap")
    resolution_type: GapResolutionType
    mart_event_id: str | None = Field(None, description="Related mart event")
    gap_identified_at: datetime | None = Field(None, description="When gap was found")
    metadata: dict[str, Any] | None = Field(default_factory=dict)

    @validator("gap_identified_at")
    def validate_gap_identified_at(cls, v):
        """Ensure gap_identified_at is not in the future."""
        if v is not None and v > datetime.now():
            raise ValueError("gap_identified_at cannot be in the future")
        return v


class GapResolutionResponse(BaseModel):
    """Response after logging resolution."""

    id: str
    user_id: str
    gap_id: str | None
    gap_category: str
    gap_context: dict[str, Any] = Field(default_factory=dict)
    product_id: str | None
    resolution_type: GapResolutionType
    mart_event_id: str | None
    gap_identified_at: datetime | None
    resolved_at: datetime
    days_to_resolve: int | None
    metadata: dict[str, Any] = Field(default_factory=dict)


class GapResolutionAnalytics(BaseModel):
    """Analytics for gap resolution."""

    total_gaps_resolved: int
    resolution_by_type: dict[str, int]
    avg_days_to_resolve: float
    most_common_gaps: list[dict[str, Any]] = Field(default_factory=list, description="Most frequently filled gap types")
    mart_conversion_rate: float = Field(..., description="Gaps resolved via Mart / Total gaps")
