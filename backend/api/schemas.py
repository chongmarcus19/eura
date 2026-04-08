"""
Pydantic schemas for Mira API request/response validation.
Defines all data models used by the API endpoints.
"""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, EmailStr, Field, field_validator

# ============================================
# ENUMS
# ============================================


class MeasurementUnit(str, Enum):
    METRIC = "metric"
    IMPERIAL = "imperial"


class ClothingCategory(str, Enum):
    TOPS = "Tops"
    BOTTOMS = "Bottoms"
    DRESSES = "Dresses"
    OUTERWEAR = "Outerwear"
    SHOES = "Shoes"
    ACCESSORIES = "Accessories"


class LifecycleState(str, Enum):
    """Lifecycle states for clothing items"""

    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"
    OFFBOARDING = "OFFBOARDING"
    REMOVED = "REMOVED"


class Season(str, Enum):
    SPRING = "Spring"
    SUMMER = "Summer"
    FALL = "Fall"
    WINTER = "Winter"


class Weather(str, Enum):
    SUNNY = "Sunny"
    RAINY = "Rainy"
    COLD = "Cold"
    HOT = "Hot"


class ConversationMessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


# ============================================
# BASE RESPONSE MODELS
# ============================================


class ApiResponse(BaseModel):
    """Standard API response wrapper"""

    success: bool
    data: Any | None = None
    message: str | None = None
    error: str | None = None


class PaginationInfo(BaseModel):
    """Pagination metadata"""

    page: int
    limit: int
    total: int
    total_pages: int = Field(alias="totalPages")
    has_more: bool = Field(alias="hasMore")

    class Config:
        populate_by_name = True


class PaginatedResponse(BaseModel):
    """Paginated API response wrapper"""

    success: bool
    data: list[Any]
    pagination: PaginationInfo


# ============================================
# AUTHENTICATION SCHEMAS
# ============================================


class StyleProfile(BaseModel):
    """User style preferences"""

    favorite_colors: list[str] = Field(default_factory=list, alias="favoriteColors")
    preferred_styles: list[str] = Field(default_factory=list, alias="preferredStyles")
    avoid_colors: list[str] = Field(default_factory=list, alias="avoidColors")
    body_type: str | None = Field(None, alias="bodyType")
    lifestyle: str | None = None

    class Config:
        populate_by_name = True


class UserPreferences(BaseModel):
    """User app preferences"""

    notifications: bool = True
    dark_mode: bool = Field(False, alias="darkMode")
    language: str = "en"
    measurement_unit: MeasurementUnit = Field(MeasurementUnit.METRIC, alias="measurementUnit")

    class Config:
        populate_by_name = True


class UserStats(BaseModel):
    """User statistics"""

    total_items: int = Field(0, alias="totalItems")
    total_outfits: int = Field(0, alias="totalOutfits")
    favorite_items: int = Field(0, alias="favoriteItems")

    class Config:
        populate_by_name = True


class RegisterRequest(BaseModel):
    """User registration request"""

    email: EmailStr
    password: str = Field(..., min_length=8)
    name: str = Field(..., min_length=1, max_length=255)
    style_profile: StyleProfile | None = Field(None, alias="styleProfile")

    class Config:
        populate_by_name = True


class LoginRequest(BaseModel):
    """User login request"""

    email: EmailStr
    password: str


class RefreshTokenRequest(BaseModel):
    """Token refresh request"""

    refresh_token: str = Field(..., alias="refreshToken")

    class Config:
        populate_by_name = True


class ForgotPasswordRequest(BaseModel):
    """Forgot password request"""

    email: EmailStr


class ResetPasswordRequest(BaseModel):
    """Password reset request"""

    token: str
    new_password: str = Field(..., min_length=8, alias="newPassword")

    class Config:
        populate_by_name = True


class UserResponse(BaseModel):
    """User response model"""

    id: str
    email: str
    name: str
    avatar: str | None = None
    style_profile: StyleProfile | None = Field(None, alias="styleProfile")
    preferences: UserPreferences
    stats: UserStats | None = None
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")

    class Config:
        populate_by_name = True


class AuthResponse(BaseModel):
    """Authentication response with tokens"""

    user: UserResponse
    access_token: str = Field(alias="accessToken")
    refresh_token: str = Field(alias="refreshToken")

    class Config:
        populate_by_name = True


class GoogleAuthRequest(BaseModel):
    """Google Sign-In request"""

    id_token: str = Field(..., alias="idToken")

    class Config:
        populate_by_name = True


class AppleAuthRequest(BaseModel):
    """Apple Sign-In request"""

    identity_token: str = Field(..., alias="identityToken")
    full_name: str | None = Field(None, alias="fullName")

    class Config:
        populate_by_name = True


class SocialAuthResponse(BaseModel):
    """Social authentication response with tokens and new-user flag"""

    user: UserResponse
    access_token: str = Field(alias="accessToken")
    refresh_token: str = Field(alias="refreshToken")
    is_new_user: bool = Field(alias="isNewUser")

    class Config:
        populate_by_name = True


# ============================================
# USER MANAGEMENT SCHEMAS
# ============================================


class UpdateProfileRequest(BaseModel):
    """Update user profile request"""

    name: str | None = Field(None, max_length=255)
    avatar: str | None = None
    style_profile: StyleProfile | None = Field(None, alias="styleProfile")
    preferences: UserPreferences | None = None

    class Config:
        populate_by_name = True


class UpdateStyleProfileRequest(BaseModel):
    """Update style profile request"""

    favorite_colors: list[str] = Field(..., alias="favoriteColors")
    preferred_styles: list[str] = Field(..., alias="preferredStyles")
    avoid_colors: list[str] = Field(..., alias="avoidColors")
    body_type: str | None = Field(None, alias="bodyType")
    lifestyle: str | None = None

    class Config:
        populate_by_name = True


# ============================================
# CLOSET ITEM SCHEMAS
# ============================================


class ClothingItemBase(BaseModel):
    """Base clothing item model"""

    name: str | None = None
    category: str
    subcategory: str | None = None
    color: str | None = None
    secondary_color: str | None = Field(None, alias="secondaryColor")
    pattern: str | None = None
    brand: str | None = None
    size: str | None = None
    material: str | None = None
    occasions: list[str] = Field(default_factory=list)
    seasons: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    notes: str | None = None
    purchase_date: str | None = Field(None, alias="purchaseDate")
    purchase_price: float | None = Field(None, alias="purchasePrice")

    class Config:
        populate_by_name = True


class CreateClothingItemRequest(ClothingItemBase):
    """Request to create a new clothing item"""

    image: str | None = None  # Base64 encoded image


class UpdateClothingItemRequest(BaseModel):
    """Request to update a clothing item"""

    name: str | None = None
    category: str | None = None
    subcategory: str | None = None
    color: str | None = None
    secondary_color: str | None = Field(None, alias="secondaryColor")
    pattern: str | None = None
    brand: str | None = None
    size: str | None = None
    material: str | None = None
    occasions: list[str] | None = None
    seasons: list[str] | None = None
    tags: list[str] | None = None
    notes: str | None = None
    purchase_date: str | None = Field(None, alias="purchaseDate")
    purchase_price: float | None = Field(None, alias="purchasePrice")

    class Config:
        populate_by_name = True


class LifecycleTransition(BaseModel):
    """Available lifecycle state transition"""

    state: str
    label: str
    description: str


class UpdateLifecycleStateRequest(BaseModel):
    """Request to update item lifecycle state"""

    state: LifecycleState

    class Config:
        use_enum_values = True


class ClothingItemResponse(BaseModel):
    """Clothing item response"""

    id: str
    user_id: str = Field(alias="userId")
    name: str
    category: str
    subcategory: str | None = None
    color: str
    secondary_color: str | None = Field(None, alias="secondaryColor")
    pattern: str | None = None
    brand: str | None = None
    size: str | None = None
    material: str | None = None
    occasions: list[str] = Field(default_factory=list)
    seasons: list[str] = Field(default_factory=list)
    image_url: str = Field(alias="imageUrl")
    thumbnail_url: str | None = Field(None, alias="thumbnailUrl")
    purchase_date: str | None = Field(None, alias="purchaseDate")
    purchase_price: float | None = Field(None, alias="purchasePrice")
    notes: str | None = None
    wear_count: int = Field(0, alias="wearCount")
    last_worn_date: str | None = Field(None, alias="lastWornDate")
    is_favorite: bool = Field(False, alias="isFavorite")
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")

    # Lifecycle fields
    lifecycle_state: str = Field(default="In rotation", alias="lifecycleState")
    state_updated_at: datetime | None = Field(None, alias="stateUpdatedAt")
    removed_at: datetime | None = Field(None, alias="removedAt")
    available_transitions: list[LifecycleTransition] = Field(default_factory=list, alias="availableTransitions")

    class Config:
        populate_by_name = True


class WearItemRequest(BaseModel):
    """Request to record wearing an item"""

    date: str | None = None


class CategorySummary(BaseModel):
    """Category summary response"""

    category: str
    count: int
    subcategories: list[str]


class ImageAnalysisResponse(BaseModel):
    """AI image analysis response"""

    suggested_category: str = Field(alias="suggestedCategory")
    suggested_subcategory: str = Field(alias="suggestedSubcategory")
    suggested_color: str = Field(alias="suggestedColor")
    suggested_secondary_color: str | None = Field(None, alias="suggestedSecondaryColor")
    suggested_pattern: str = Field(alias="suggestedPattern")
    suggested_brand: str | None = Field(None, alias="suggestedBrand")
    suggested_material: str | None = Field(None, alias="suggestedMaterial")
    suggested_occasions: list[str] = Field(alias="suggestedOccasions")
    suggested_seasons: list[str] = Field(alias="suggestedSeasons")
    confidence: float

    class Config:
        populate_by_name = True


# ============================================
# OUTFIT SCHEMAS
# ============================================


class OutfitBase(BaseModel):
    """Base outfit model"""

    name: str
    item_ids: list[str] = Field(..., alias="itemIds")
    occasion: str | None = None
    season: str | None = None
    weather: str | None = None
    notes: str | None = None
    tags: list[str] = Field(default_factory=list)

    class Config:
        populate_by_name = True


class CreateOutfitRequest(OutfitBase):
    """Request to create a new outfit"""

    pass


class UpdateOutfitRequest(BaseModel):
    """Request to update an outfit"""

    name: str | None = None
    item_ids: list[str] | None = Field(None, alias="itemIds")
    occasion: str | None = None
    season: str | None = None
    weather: str | None = None
    notes: str | None = None
    tags: list[str] | None = None

    class Config:
        populate_by_name = True


class OutfitResponse(BaseModel):
    """Outfit response"""

    id: str
    user_id: str = Field(alias="userId")
    name: str
    items: list[ClothingItemResponse]
    item_ids: list[str] = Field(alias="itemIds")
    occasion: str | None = None
    season: str | None = None
    weather: str | None = None
    notes: str | None = None
    rating: float | None = None
    wear_count: int = Field(0, alias="wearCount")
    last_worn_date: str | None = Field(None, alias="lastWornDate")
    is_favorite: bool = Field(False, alias="isFavorite")
    is_generated: bool = Field(False, alias="isGenerated")
    tags: list[str] = Field(default_factory=list)
    preview_image_url: str | None = Field(None, alias="previewImageUrl")
    detail_image_url: str | None = Field(None, alias="detailImageUrl")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")

    class Config:
        populate_by_name = True


class RateOutfitRequest(BaseModel):
    """Request to rate an outfit"""

    rating: int = Field(..., ge=1, le=5)


class OutfitGenerationPreferences(BaseModel):
    """Preferences for outfit generation"""

    style: str | None = None
    color_palette: list[str] | None = Field(None, alias="colorPalette")
    exclude_item_ids: list[str] | None = Field(None, alias="excludeItemIds")
    include_item_ids: list[str] | None = Field(None, alias="includeItemIds")
    mood: str | None = None

    class Config:
        populate_by_name = True


class GenerateOutfitRequest(BaseModel):
    """Request to generate an outfit"""

    occasion: str
    weather: str | None = None
    temperature: float | None = None
    preferences: OutfitGenerationPreferences | None = None
    count: int = Field(3, ge=1, le=10)
    anchor: dict | None = None  # {"type": "item"|"category", "item_id"|"category": str}


class GeneratedOutfitSuggestion(BaseModel):
    """A single generated outfit suggestion"""

    outfit: OutfitResponse
    match_score: float = Field(alias="matchScore")
    reasoning: str | None = None
    style_notes: str | None = Field(None, alias="styleNotes")
    alternatives: dict[str, list[ClothingItemResponse]] = Field(default_factory=dict)

    class Config:
        populate_by_name = True


class OutfitGenerationResponse(BaseModel):
    """Response for outfit generation"""

    suggestions: list[GeneratedOutfitSuggestion]
    style_advice: str | None = Field(None, alias="styleAdvice")

    class Config:
        populate_by_name = True


class RandomizeOutfitRequest(BaseModel):
    """Request for random outfit"""

    constraints: dict[str, Any] | None = None


class ScheduledOutfitResponse(BaseModel):
    """Scheduled outfit response"""

    id: str
    outfit_id: str = Field(alias="outfitId")
    date: str
    outfit: OutfitResponse
    occasion: str | None = None
    notes: str | None = None

    class Config:
        populate_by_name = True


class ScheduleOutfitRequest(BaseModel):
    """Request to schedule an outfit"""

    outfit_id: str = Field(alias="outfitId")
    date: str
    occasion: str | None = None
    notes: str | None = None

    class Config:
        populate_by_name = True


# ============================================
# CONVERSATION/AI SCHEMAS
# ============================================


class WeatherContext(BaseModel):
    """Weather context for conversation"""

    condition: str
    temperature: float


class ConversationContext(BaseModel):
    """Context for conversation"""

    current_outfit: list[str] | None = Field(None, alias="currentOutfit")
    occasion: str | None = None
    location: str | None = None
    weather: WeatherContext | None = None

    class Config:
        populate_by_name = True


class StartConversationRequest(BaseModel):
    """Request to start a conversation"""

    context: ConversationContext | None = None
    initial_message: str | None = Field(None, alias="initialMessage")

    class Config:
        populate_by_name = True


class MessageAttachment(BaseModel):
    """Attachment for a message"""

    type: str  # 'image', 'outfit', 'item'
    data: str  # Base64 image or ID


class SendMessageRequest(BaseModel):
    """Request to send a message"""

    content: str
    attachments: list[MessageAttachment] | None = None


class MessageSuggestion(BaseModel):
    """Suggestion in a message response"""

    type: str  # 'outfit', 'item', 'action'
    data: Any
    label: str


class MessageAction(BaseModel):
    """Action in a message response"""

    type: str
    label: str
    payload: Any


class MessageResponse(BaseModel):
    """A conversation message"""

    id: str
    role: ConversationMessageRole
    content: str
    timestamp: datetime
    attachments: list[MessageAttachment] | None = None
    suggestions: list[MessageSuggestion] | None = None
    actions: list[MessageAction] | None = None


class ConversationResponse(BaseModel):
    """A conversation"""

    id: str
    user_id: str = Field(alias="userId")
    started_at: datetime = Field(alias="startedAt")
    ended_at: datetime | None = Field(None, alias="endedAt")
    context: ConversationContext | None = None
    messages: list[MessageResponse]

    class Config:
        populate_by_name = True


class StartConversationResponse(BaseModel):
    """Response for starting a conversation"""

    conversation: ConversationResponse
    greeting: str


class SendMessageResponse(BaseModel):
    """Response for sending a message"""

    user_message: MessageResponse = Field(alias="userMessage")
    assistant_message: MessageResponse = Field(alias="assistantMessage")

    class Config:
        populate_by_name = True


class VoiceMessageResponse(BaseModel):
    """Response for voice message"""

    transcription: str
    user_message: MessageResponse = Field(alias="userMessage")
    assistant_message: MessageResponse = Field(alias="assistantMessage")
    audio_response: dict[str, Any] | None = Field(None, alias="audioResponse")

    class Config:
        populate_by_name = True


class ConversationSummary(BaseModel):
    """Summary of a conversation for history"""

    id: str
    started_at: datetime = Field(alias="startedAt")
    ended_at: datetime | None = Field(None, alias="endedAt")
    message_count: int = Field(alias="messageCount")
    last_message: dict[str, Any] = Field(alias="lastMessage")
    context: ConversationContext | None = None

    class Config:
        populate_by_name = True


class StyleAdviceRequest(BaseModel):
    """Request for style advice"""

    question: str
    context: dict[str, Any] | None = None


class StyleAdviceResponse(BaseModel):
    """Response for style advice"""

    advice: str
    suggestions: list[dict[str, Any]] | None = None


class OutcomeRequest(BaseModel):
    """Request to record an outfit outcome (wore/saved/rejected/tweaked)."""

    outcome: str
    notes: str | None = None

    @field_validator("outcome")
    @classmethod
    def validate_outcome(cls, v: str) -> str:
        allowed = {"wore", "saved", "rejected", "tweaked"}
        if v not in allowed:
            raise ValueError(f"outcome must be one of: {allowed}")
        return v


# ============================================
# VISUALIZATION SCHEMAS
# ============================================


class VisualizationGarment(BaseModel):
    """A garment to include in visualization"""

    image: str = Field(..., description="Base64-encoded image of the garment")
    category: str = Field(..., description="Category of the garment (top, pants, etc.)")


class VisualizeOutfitByItemsRequest(BaseModel):
    """Request to visualize an outfit using item IDs"""

    item_ids: list[str] = Field(..., description="List of closet item IDs to visualize", min_items=1, max_items=10)
    mannequin_gender: str = Field(default="male", description="Gender of mannequin (male/female)")
    mannequin_body_type: str | None = Field(None, description="Body type (athletic, average, etc.)")


class VisualizeOutfitRequest(BaseModel):
    """Request to visualize an outfit on a mannequin"""

    garments: list[VisualizationGarment] = Field(..., description="List of garments to visualize")
    mannequin_gender: str = Field(default="male", description="Gender of mannequin (male/female)")
    mannequin_body_type: str | None = Field(None, description="Body type (athletic, average, etc.)")


class VisualizeOutfitResponse(BaseModel):
    """Response with visualization result"""

    success: bool
    image: str | None = Field(None, description="Base64-encoded generated image")
    error: str | None = Field(None, description="Error message if failed")


# ============================================
# STRUCTURED REASONING SCHEMAS
# ============================================


class ReasonFactor(str, Enum):
    """Canonical factor taxonomy for outfit reasoning — prevents LLM drift."""

    COLOR_HARMONY = "color_harmony"
    FORMALITY_ALIGNMENT = "formality_alignment"
    FOOTWEAR_FORMALITY = "footwear_formality"
    SILHOUETTE_BALANCE = "silhouette_balance"
    SEASONAL_FIT = "seasonal_fit"
    FIT_PROPORTION = "fit_proportion"
    PATTERN_BALANCE = "pattern_balance"
    COHESION = "cohesion"
    OCCASION_MATCH = "occasion_match"
    WEATHER_MATCH = "weather_match"
    VERSATILITY = "versatility"


# Map non-canonical LLM factor names to canonical enum values
FACTOR_ALIASES: dict[str, str] = {
    "color": "color_harmony",
    "colors": "color_harmony",
    "color_palette": "color_harmony",
    "colour_harmony": "color_harmony",
    "formality": "formality_alignment",
    "formality_mismatch": "formality_alignment",
    "formality_match": "formality_alignment",
    "shoe_formality": "footwear_formality",
    "shoes": "footwear_formality",
    "footwear": "footwear_formality",
    "footwear_mismatch": "footwear_formality",
    "silhouette": "silhouette_balance",
    "proportions": "silhouette_balance",
    "proportion": "fit_proportion",
    "fit": "fit_proportion",
    "seasonal": "seasonal_fit",
    "season": "seasonal_fit",
    "material_clash": "seasonal_fit",
    "material": "seasonal_fit",
    "pattern": "pattern_balance",
    "pattern_clash": "pattern_balance",
    "patterns": "pattern_balance",
    "style_coherence": "cohesion",
    "style": "cohesion",
    "overall_cohesion": "cohesion",
    "occasion": "occasion_match",
    "occasion_fit": "occasion_match",
    "weather": "weather_match",
    "weather_mismatch": "weather_match",
    "layering": "weather_match",
    "versatile": "versatility",
}


class OutfitReason(BaseModel):
    """A single reason that influenced the outfit score."""

    factor: ReasonFactor
    direction: str = Field(description="'positive' or 'negative'")
    detail: str = Field(description="1-2 sentences referencing specific items or elements")
    items_referenced: list[str] = Field(default_factory=list)

    @field_validator("direction")
    @classmethod
    def validate_direction(cls, v: str) -> str:
        v = v.lower().strip()
        if v not in ("positive", "negative"):
            return "positive" if v in ("good", "pro", "strength", "plus") else "negative"
        return v


class TeachingMoment(BaseModel):
    """A reusable fashion principle derived from this outfit."""

    principle: str = Field(description="Short memorable rule")
    category: str = Field(description="color, formality, silhouette, seasonal, occasion, material, proportion")


class ActionableFix(BaseModel):
    """One concrete change to improve the outfit."""

    action: str = Field(description="swap, add, remove, or adjust")
    target_item: str | None = Field(default=None, description="The item to change")
    suggestion: str = Field(description="Natural language suggestion")
    closet_alternatives: list[str] = Field(default_factory=list, description="Item IDs from user's closet")

    @field_validator("action")
    @classmethod
    def validate_action(cls, v: str) -> str:
        v = v.lower().strip()
        if v not in ("swap", "add", "remove", "adjust"):
            return "adjust"
        return v


class OutfitReasoning(BaseModel):
    """Complete structured reasoning for an outfit score."""

    score: float = Field(ge=1.0, le=10.0)
    verdict: str = Field(description="1 sentence summary")
    reasons: list[OutfitReason] = Field(min_length=2, max_length=2, description="Exactly 2 reasons")
    teaching_moment: TeachingMoment
    fix: ActionableFix


def canonicalize_factor(raw_factor: str) -> str:
    """Map a raw factor string to a canonical ReasonFactor value."""
    cleaned = raw_factor.lower().strip().replace(" ", "_").replace("-", "_")
    # Direct enum match
    try:
        ReasonFactor(cleaned)
        return cleaned
    except ValueError:
        pass
    # Alias lookup
    if cleaned in FACTOR_ALIASES:
        return FACTOR_ALIASES[cleaned]
    # Fuzzy fallback: check if any enum value is a substring
    for member in ReasonFactor:
        if member.value in cleaned or cleaned in member.value:
            return member.value
    return ReasonFactor.COHESION.value


_FACTOR_TEACHING_MAP: dict[str, tuple] = {
    "color_harmony": (
        "color",
        "Stick to 2-3 colors max — too many hues compete for attention and dilute the outfit.",
    ),
    "formality_alignment": (
        "formality",
        "Every piece has a dress level — when they clash, the outfit reads as confused rather than intentional.",
    ),
    "footwear_formality": (
        "formality",
        "Shoes anchor an outfit's dress level — match their formality to your most structured piece.",
    ),
    "silhouette_balance": (
        "silhouette",
        "Balance volume top and bottom — if one half is loose, keep the other fitted.",
    ),
    "seasonal_fit": (
        "seasonal",
        "Fabrics signal the season — linen in winter or wool in summer feels off before anyone checks the label.",
    ),
    "fit_proportion": (
        "proportion",
        "Fit is the foundation — even great pieces fall flat when they're too tight or too loose.",
    ),
    "pattern_balance": (
        "color",
        "One pattern anchors, two patterns need a shared color — three patterns is a costume.",
    ),
    "cohesion": (
        "formality",
        "A cohesive outfit tells one story — if you can't describe the vibe in two words, simplify.",
    ),
    "occasion_match": (
        "occasion",
        "Dress for where you're going, not where you've been — context is the invisible accessory.",
    ),
    "weather_match": (
        "seasonal",
        "Comfort is non-negotiable — if you're fighting the weather, the outfit isn't working.",
    ),
    "versatility": (
        "formality",
        "The most useful pieces work across settings — versatility is a sign of good wardrobe building.",
    ),
}


def _factor_to_teaching(factor: str) -> tuple:
    """Return (category, principle) for a given factor, with a sensible fallback."""
    if factor in _FACTOR_TEACHING_MAP:
        return _FACTOR_TEACHING_MAP[factor]
    return ("formality", "A cohesive outfit tells one story — if you can't describe the vibe in two words, simplify.")


def _reframe_improvement_as_observation(improvement: str) -> str:
    """
    Reframe an action-oriented improvement into an observation-oriented reason.

    "Swap athletic shoes for leather sneakers" → "The athletic shoes feel out of step with the rest of the look."

    This prevents the same sentence appearing as both a reason and a fix.
    """
    text = improvement.strip()
    lowered = text.lower()

    # If it already reads as an observation (starts with "the", "this", "those", etc.), keep it
    observation_starters = ("the ", "this ", "these ", "those ", "there ", "it ", "your ")
    if any(lowered.startswith(s) for s in observation_starters):
        return text

    # Strip leading action verbs to extract the subject
    action_prefixes = (
        "try ",
        "swap ",
        "replace ",
        "add ",
        "remove ",
        "consider ",
        "switch ",
        "upgrade ",
        "change ",
        "use ",
        "go for ",
        "opt for ",
        "pick ",
        "choose ",
        "get ",
        "grab ",
        "wear ",
    )
    subject = text
    for prefix in action_prefixes:
        if lowered.startswith(prefix):
            subject = text[len(prefix) :]
            break

    # If we couldn't extract a meaningful subject, wrap generically
    if subject == text or len(subject) < 5:
        return f"This area of the outfit could use some attention — {text.lower()}."

    return f"The {subject.lstrip().lower().rstrip('.')} feels like it could work harder here."


def normalize_outfit_reasoning(raw_dict: dict[str, Any], pipeline_score: float | None = None) -> dict[str, Any]:
    """
    Normalize raw LLM output into a shape that passes OutfitReasoning validation.

    Handles: missing fields, wrong reason count, non-canonical factors, missing score.
    Returns a dict ready for OutfitReasoning.model_validate().
    """
    result = dict(raw_dict)

    # Score: prefer explicit, then pipeline, then default
    if "score" not in result or result["score"] is None:
        result["score"] = pipeline_score if pipeline_score is not None else 5.0
    result["score"] = max(1.0, min(10.0, float(result["score"])))

    # Verdict: derive from reasoning if missing
    if not result.get("verdict"):
        reasoning = result.get("reasoning", "")
        if reasoning:
            first_sentence = reasoning.split(".")[0].strip()
            result["verdict"] = first_sentence + "." if first_sentence else "Here's my take on this outfit."
        else:
            result["verdict"] = "Here's my take on this outfit."

    # Reasons: normalize to exactly 2
    reasons = result.get("reasons", [])
    if not isinstance(reasons, list):
        reasons = []

    # Canonicalize factors and normalize directions on existing reasons
    for r in reasons:
        if isinstance(r, dict) and "factor" in r:
            r["factor"] = canonicalize_factor(r["factor"])
        if isinstance(r, dict):
            direction = r.get("direction", "").lower().strip() if r.get("direction") else ""
            if direction in ("positive", "good", "pro", "strength", "plus"):
                r["direction"] = "positive"
            elif direction in ("negative", "bad", "con", "weakness", "minus"):
                r["direction"] = "negative"
            elif not direction:
                r["direction"] = "positive"
            else:
                # Unknown direction value — default to negative (safer: flags issues)
                r["direction"] = "negative"

    if len(reasons) > 2:
        # Prefer one positive + one negative
        positives = [r for r in reasons if isinstance(r, dict) and r.get("direction") == "positive"]
        negatives = [r for r in reasons if isinstance(r, dict) and r.get("direction") == "negative"]
        if positives and negatives:
            reasons = [positives[0], negatives[0]]
        else:
            reasons = reasons[:2]
    elif len(reasons) == 1:
        # Synthesize a second from strengths/improvements
        strengths = result.get("strengths", [])
        improvements = result.get("improvements", [])
        existing_direction = reasons[0].get("direction", "positive") if isinstance(reasons[0], dict) else "positive"
        if existing_direction == "positive" and improvements:
            imp_text = improvements[0] if isinstance(improvements[0], str) else str(improvements[0])
            reasons.append(
                {
                    "factor": canonicalize_factor("cohesion"),
                    "direction": "negative",
                    "detail": _reframe_improvement_as_observation(imp_text),
                }
            )
        elif strengths:
            reasons.append(
                {
                    "factor": canonicalize_factor("versatility"),
                    "direction": "positive",
                    "detail": strengths[0] if isinstance(strengths[0], str) else str(strengths[0]),
                }
            )
        else:
            score = result.get("score", 5.0)
            if existing_direction == "positive" and score < 7.0:
                reasons.append(
                    {
                        "factor": ReasonFactor.COHESION.value,
                        "direction": "negative",
                        "detail": "The overall balance between pieces could be tighter.",
                    }
                )
            else:
                reasons.append(
                    {
                        "factor": ReasonFactor.VERSATILITY.value,
                        "direction": "positive",
                        "detail": "This combination works across several settings.",
                    }
                )
    elif len(reasons) == 0:
        # Build both from strengths/improvements.
        # Use the score to decide direction when we have to invent reasons:
        # score < 7 should include a negative reason so feedback feels honest.
        score = result.get("score", 5.0)
        strengths = result.get("strengths", [])
        improvements = result.get("improvements", [])
        if strengths:
            reasons.append(
                {
                    "factor": canonicalize_factor("color_harmony"),
                    "direction": "positive",
                    "detail": strengths[0] if isinstance(strengths[0], str) else str(strengths[0]),
                }
            )
        else:
            reasons.append(
                {
                    "factor": ReasonFactor.COLOR_HARMONY.value,
                    "direction": "positive",
                    "detail": "The color palette holds together.",
                }
            )
        if improvements:
            imp_text = improvements[0] if isinstance(improvements[0], str) else str(improvements[0])
            reasons.append(
                {
                    "factor": canonicalize_factor("cohesion"),
                    "direction": "negative",
                    "detail": _reframe_improvement_as_observation(imp_text),
                }
            )
        elif score < 7.0:
            # No improvements provided but score is mediocre/low — be honest
            reasons.append(
                {
                    "factor": ReasonFactor.COHESION.value,
                    "direction": "negative",
                    "detail": "The overall balance between pieces could be tighter.",
                }
            )
        else:
            reasons.append(
                {
                    "factor": ReasonFactor.VERSATILITY.value,
                    "direction": "positive",
                    "detail": "This combination works across several settings.",
                }
            )

    result["reasons"] = reasons

    # Teaching moment: derive from negative reason if missing
    if not result.get("teaching_moment") or not isinstance(result["teaching_moment"], dict):
        negative = next((r for r in reasons if isinstance(r, dict) and r.get("direction") == "negative"), None)
        if negative:
            factor = negative.get("factor", "cohesion")
            category, principle = _factor_to_teaching(factor)
            result["teaching_moment"] = {
                "principle": principle,
                "category": category,
            }
        else:
            result["teaching_moment"] = {
                "principle": "When in doubt, anchor with neutrals and add one statement piece — it keeps any outfit grounded.",
                "category": "color",
            }

    # Fix: derive from first improvement if missing
    if not result.get("fix") or not isinstance(result["fix"], dict):
        improvements = result.get("improvements", [])
        if improvements:
            result["fix"] = {
                "action": "adjust",
                "suggestion": improvements[0] if isinstance(improvements[0], str) else str(improvements[0]),
            }
        else:
            result["fix"] = {
                "action": "adjust",
                "suggestion": "Consider the overall formality balance across all pieces.",
            }

    return result


# ============================================
# WARDROBE INTEGRATION SCHEMAS
# ============================================


class HypotheticalItem(BaseModel):
    """Hypothetical clothing item for integration scoring"""

    category: str
    color: str
    formality: int | None = None
    vibes: list[str] | None = Field(default_factory=list)
    tone: str | None = None
    pattern: str | None = None
    material: str | None = None
    base_type: str | None = Field(None, alias="baseType")

    class Config:
        populate_by_name = True


class IntegrationScoreRequest(BaseModel):
    """Request for item integration scoring"""

    item_id: str | None = Field(None, alias="itemId")
    hypothetical_item: HypotheticalItem | None = Field(None, alias="hypotheticalItem")
    target_outfit_count: int = Field(5, alias="targetOutfitCount")

    class Config:
        populate_by_name = True


class ConflictAnalysis(BaseModel):
    """Conflict analysis for low-scoring items"""

    type: str  # "tone_mismatch", "formality_gap", "color_isolation"
    severity: str  # "high", "medium", "low"
    description: str
    alternatives: list[str] = Field(default_factory=list)

    class Config:
        populate_by_name = True


class PreviewOutfit(BaseModel):
    """Preview outfit with item IDs"""

    items: list[str]
    composite_score: float = Field(alias="compositeScore")
    coherence_score: float = Field(alias="coherenceScore")

    class Config:
        populate_by_name = True


class IntegrationScoreResponse(BaseModel):
    """Response for item integration scoring"""

    integration_score: float = Field(alias="integrationScore")
    viable_outfit_count: int = Field(alias="viableOutfitCount")
    target_outfit_count: int = Field(alias="targetOutfitCount")
    confidence: str  # "low", "medium", "high"
    verdict: str  # "strong_integration", "moderate_integration", "weak_integration", "orphan_risk"
    conflicts: list[ConflictAnalysis] = Field(default_factory=list)
    preview_outfits: list[PreviewOutfit] = Field(default_factory=list, alias="previewOutfits")
    error: str | None = None

    class Config:
        populate_by_name = True


class OrphanItem(BaseModel):
    """Orphan item with rescue suggestions"""

    item_id: str = Field(alias="itemId")
    outfit_count: int = Field(alias="outfitCount")
    rescue_outfits: list[PreviewOutfit] = Field(default_factory=list, alias="rescueOutfits")
    integration_score: float = Field(alias="integrationScore")

    class Config:
        populate_by_name = True


class OrphanDetectionResponse(BaseModel):
    """Response for orphan detection"""

    orphan_count: int = Field(alias="orphanCount")
    total_items: int = Field(alias="totalItems")
    orphan_percentage: float = Field(alias="orphanPercentage")
    health_verdict: str = Field(alias="healthVerdict")  # "healthy", "attention_needed", "critical"
    orphans: list[OrphanItem] = Field(default_factory=list)
    confidence: str  # "low", "medium", "high"

    class Config:
        populate_by_name = True


class GapOutfitProjection(BaseModel):
    """Outfit unlock projection for gap enrichment"""

    prototype_id: str = Field(alias="prototypeId")
    prototype_description: str = Field(alias="prototypeDescription")
    outfit_unlock_count: int = Field(alias="outfitUnlockCount")
    preview_outfits: list[PreviewOutfit] = Field(default_factory=list, alias="previewOutfits")

    class Config:
        populate_by_name = True


class EnrichedGap(BaseModel):
    """Enriched gap with outfit projections"""

    category: str
    subcategory: str | None = None
    formality: str | None = None
    color: str | None = None
    priority: str  # "high", "medium", "low"
    reason: str
    projections: list[GapOutfitProjection] = Field(default_factory=list)
    max_outfit_unlock: int = Field(alias="maxOutfitUnlock")

    class Config:
        populate_by_name = True


class EnrichedGapResponse(BaseModel):
    """Response for enriched gap analysis"""

    gaps: list[EnrichedGap] = Field(default_factory=list)
    total_gaps: int = Field(alias="totalGaps")
    confidence: str  # "low", "medium", "high"

    class Config:
        populate_by_name = True


# ============================================
# USER MEMORY
# ============================================


class AddMemoryRequest(BaseModel):
    """Request to add a memory"""

    memory_type: str = Field(..., description="One of: preference, event, feedback, fact")
    content: str = Field(..., min_length=1, max_length=500)
    source: str = Field(
        default="explicit", description="One of: conversation, fit_prompt, rejection_pattern, explicit, onboarding"
    )
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    metadata: dict[str, Any] | None = None

    @field_validator("memory_type")
    @classmethod
    def validate_memory_type(cls, v: str) -> str:
        valid = ("preference", "event", "feedback", "fact")
        if v not in valid:
            raise ValueError(f"memory_type must be one of {valid}")
        return v

    @field_validator("source")
    @classmethod
    def validate_source(cls, v: str) -> str:
        valid = ("conversation", "fit_prompt", "rejection_pattern", "explicit", "onboarding")
        if v not in valid:
            raise ValueError(f"source must be one of {valid}")
        return v


class UpdateMemoryRequest(BaseModel):
    """Request to update a memory"""

    content: str | None = Field(None, min_length=1, max_length=500)
    confidence: float | None = Field(None, ge=0.0, le=1.0)
    metadata: dict[str, Any] | None = None
