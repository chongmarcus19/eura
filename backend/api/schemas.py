"""
Pydantic schemas for Mira API request/response validation.
Defines all data models used by the API endpoints.
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from enum import Enum
from pydantic import BaseModel, EmailStr, Field, field_validator
import uuid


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
    data: Optional[Any] = None
    message: Optional[str] = None
    error: Optional[str] = None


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
    data: List[Any]
    pagination: PaginationInfo


# ============================================
# AUTHENTICATION SCHEMAS
# ============================================

class StyleProfile(BaseModel):
    """User style preferences"""
    favorite_colors: List[str] = Field(default_factory=list, alias="favoriteColors")
    preferred_styles: List[str] = Field(default_factory=list, alias="preferredStyles")
    avoid_colors: List[str] = Field(default_factory=list, alias="avoidColors")
    body_type: Optional[str] = Field(None, alias="bodyType")
    lifestyle: Optional[str] = None
    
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
    style_profile: Optional[StyleProfile] = Field(None, alias="styleProfile")
    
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
    avatar: Optional[str] = None
    style_profile: Optional[StyleProfile] = Field(None, alias="styleProfile")
    preferences: UserPreferences
    stats: Optional[UserStats] = None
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


# ============================================
# USER MANAGEMENT SCHEMAS
# ============================================

class UpdateProfileRequest(BaseModel):
    """Update user profile request"""
    name: Optional[str] = Field(None, max_length=255)
    avatar: Optional[str] = None
    style_profile: Optional[StyleProfile] = Field(None, alias="styleProfile")
    preferences: Optional[UserPreferences] = None
    
    class Config:
        populate_by_name = True


class UpdateStyleProfileRequest(BaseModel):
    """Update style profile request"""
    favorite_colors: List[str] = Field(..., alias="favoriteColors")
    preferred_styles: List[str] = Field(..., alias="preferredStyles")
    avoid_colors: List[str] = Field(..., alias="avoidColors")
    body_type: Optional[str] = Field(None, alias="bodyType")
    lifestyle: Optional[str] = None
    
    class Config:
        populate_by_name = True


# ============================================
# CLOSET ITEM SCHEMAS
# ============================================

class ClothingItemBase(BaseModel):
    """Base clothing item model"""
    name: Optional[str] = None
    category: str
    subcategory: Optional[str] = None
    color: Optional[str] = None
    secondary_color: Optional[str] = Field(None, alias="secondaryColor")
    pattern: Optional[str] = None
    brand: Optional[str] = None
    size: Optional[str] = None
    material: Optional[str] = None
    occasions: List[str] = Field(default_factory=list)
    seasons: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)
    notes: Optional[str] = None
    purchase_date: Optional[str] = Field(None, alias="purchaseDate")
    purchase_price: Optional[float] = Field(None, alias="purchasePrice")
    
    class Config:
        populate_by_name = True


class CreateClothingItemRequest(ClothingItemBase):
    """Request to create a new clothing item"""
    image: Optional[str] = None  # Base64 encoded image


class UpdateClothingItemRequest(BaseModel):
    """Request to update a clothing item"""
    name: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    color: Optional[str] = None
    secondary_color: Optional[str] = Field(None, alias="secondaryColor")
    pattern: Optional[str] = None
    brand: Optional[str] = None
    size: Optional[str] = None
    material: Optional[str] = None
    occasions: Optional[List[str]] = None
    seasons: Optional[List[str]] = None
    tags: Optional[List[str]] = None
    notes: Optional[str] = None
    purchase_date: Optional[str] = Field(None, alias="purchaseDate")
    purchase_price: Optional[float] = Field(None, alias="purchasePrice")
    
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
    subcategory: Optional[str] = None
    color: str
    secondary_color: Optional[str] = Field(None, alias="secondaryColor")
    pattern: Optional[str] = None
    brand: Optional[str] = None
    size: Optional[str] = None
    material: Optional[str] = None
    occasions: List[str] = Field(default_factory=list)
    seasons: List[str] = Field(default_factory=list)
    image_url: str = Field(alias="imageUrl")
    thumbnail_url: Optional[str] = Field(None, alias="thumbnailUrl")
    purchase_date: Optional[str] = Field(None, alias="purchaseDate")
    purchase_price: Optional[float] = Field(None, alias="purchasePrice")
    notes: Optional[str] = None
    wear_count: int = Field(0, alias="wearCount")
    last_worn_date: Optional[str] = Field(None, alias="lastWornDate")
    is_favorite: bool = Field(False, alias="isFavorite")
    tags: List[str] = Field(default_factory=list)
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    
    # Lifecycle fields
    lifecycle_state: str = Field(default="In rotation", alias="lifecycleState")
    state_updated_at: Optional[datetime] = Field(None, alias="stateUpdatedAt")
    removed_at: Optional[datetime] = Field(None, alias="removedAt")
    available_transitions: List[LifecycleTransition] = Field(default_factory=list, alias="availableTransitions")
    
    class Config:
        populate_by_name = True


class WearItemRequest(BaseModel):
    """Request to record wearing an item"""
    date: Optional[str] = None


class CategorySummary(BaseModel):
    """Category summary response"""
    category: str
    count: int
    subcategories: List[str]


class ImageAnalysisResponse(BaseModel):
    """AI image analysis response"""
    suggested_category: str = Field(alias="suggestedCategory")
    suggested_subcategory: str = Field(alias="suggestedSubcategory")
    suggested_color: str = Field(alias="suggestedColor")
    suggested_secondary_color: Optional[str] = Field(None, alias="suggestedSecondaryColor")
    suggested_pattern: str = Field(alias="suggestedPattern")
    suggested_brand: Optional[str] = Field(None, alias="suggestedBrand")
    suggested_material: Optional[str] = Field(None, alias="suggestedMaterial")
    suggested_occasions: List[str] = Field(alias="suggestedOccasions")
    suggested_seasons: List[str] = Field(alias="suggestedSeasons")
    confidence: float
    
    class Config:
        populate_by_name = True


# ============================================
# OUTFIT SCHEMAS
# ============================================

class OutfitBase(BaseModel):
    """Base outfit model"""
    name: str
    item_ids: List[str] = Field(..., alias="itemIds")
    occasion: Optional[str] = None
    season: Optional[str] = None
    weather: Optional[str] = None
    notes: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    
    class Config:
        populate_by_name = True


class CreateOutfitRequest(OutfitBase):
    """Request to create a new outfit"""
    pass


class UpdateOutfitRequest(BaseModel):
    """Request to update an outfit"""
    name: Optional[str] = None
    item_ids: Optional[List[str]] = Field(None, alias="itemIds")
    occasion: Optional[str] = None
    season: Optional[str] = None
    weather: Optional[str] = None
    notes: Optional[str] = None
    tags: Optional[List[str]] = None
    
    class Config:
        populate_by_name = True


class OutfitResponse(BaseModel):
    """Outfit response"""
    id: str
    user_id: str = Field(alias="userId")
    name: str
    items: List[ClothingItemResponse]
    item_ids: List[str] = Field(alias="itemIds")
    occasion: Optional[str] = None
    season: Optional[str] = None
    weather: Optional[str] = None
    notes: Optional[str] = None
    rating: Optional[float] = None
    wear_count: int = Field(0, alias="wearCount")
    last_worn_date: Optional[str] = Field(None, alias="lastWornDate")
    is_favorite: bool = Field(False, alias="isFavorite")
    is_generated: bool = Field(False, alias="isGenerated")
    tags: List[str] = Field(default_factory=list)
    preview_image_url: Optional[str] = Field(None, alias="previewImageUrl")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    
    class Config:
        populate_by_name = True


class RateOutfitRequest(BaseModel):
    """Request to rate an outfit"""
    rating: int = Field(..., ge=1, le=5)


class OutfitGenerationPreferences(BaseModel):
    """Preferences for outfit generation"""
    style: Optional[str] = None
    color_palette: Optional[List[str]] = Field(None, alias="colorPalette")
    exclude_item_ids: Optional[List[str]] = Field(None, alias="excludeItemIds")
    include_item_ids: Optional[List[str]] = Field(None, alias="includeItemIds")
    mood: Optional[str] = None
    
    class Config:
        populate_by_name = True


class GenerateOutfitRequest(BaseModel):
    """Request to generate an outfit"""
    occasion: str
    weather: Optional[str] = None
    temperature: Optional[float] = None
    preferences: Optional[OutfitGenerationPreferences] = None
    count: int = Field(3, ge=1, le=10)
    anchor: Optional[Dict] = None  # {"type": "item"|"category", "item_id"|"category": str}


class GeneratedOutfitSuggestion(BaseModel):
    """A single generated outfit suggestion"""
    outfit: OutfitResponse
    match_score: float = Field(alias="matchScore")
    reasoning: Optional[str] = None
    style_notes: Optional[str] = Field(None, alias="styleNotes")
    alternatives: Dict[str, List[ClothingItemResponse]] = Field(default_factory=dict)
    
    class Config:
        populate_by_name = True


class OutfitGenerationResponse(BaseModel):
    """Response for outfit generation"""
    suggestions: List[GeneratedOutfitSuggestion]
    style_advice: Optional[str] = Field(None, alias="styleAdvice")
    
    class Config:
        populate_by_name = True


class RandomizeOutfitRequest(BaseModel):
    """Request for random outfit"""
    constraints: Optional[Dict[str, Any]] = None


class ScheduledOutfitResponse(BaseModel):
    """Scheduled outfit response"""
    id: str
    outfit_id: str = Field(alias="outfitId")
    date: str
    outfit: OutfitResponse
    occasion: Optional[str] = None
    notes: Optional[str] = None
    
    class Config:
        populate_by_name = True


class ScheduleOutfitRequest(BaseModel):
    """Request to schedule an outfit"""
    outfit_id: str = Field(alias="outfitId")
    date: str
    occasion: Optional[str] = None
    notes: Optional[str] = None
    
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
    current_outfit: Optional[List[str]] = Field(None, alias="currentOutfit")
    occasion: Optional[str] = None
    location: Optional[str] = None
    weather: Optional[WeatherContext] = None
    
    class Config:
        populate_by_name = True


class StartConversationRequest(BaseModel):
    """Request to start a conversation"""
    context: Optional[ConversationContext] = None
    initial_message: Optional[str] = Field(None, alias="initialMessage")
    
    class Config:
        populate_by_name = True


class MessageAttachment(BaseModel):
    """Attachment for a message"""
    type: str  # 'image', 'outfit', 'item'
    data: str  # Base64 image or ID


class SendMessageRequest(BaseModel):
    """Request to send a message"""
    content: str
    attachments: Optional[List[MessageAttachment]] = None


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
    attachments: Optional[List[MessageAttachment]] = None
    suggestions: Optional[List[MessageSuggestion]] = None
    actions: Optional[List[MessageAction]] = None


class ConversationResponse(BaseModel):
    """A conversation"""
    id: str
    user_id: str = Field(alias="userId")
    started_at: datetime = Field(alias="startedAt")
    ended_at: Optional[datetime] = Field(None, alias="endedAt")
    context: Optional[ConversationContext] = None
    messages: List[MessageResponse]
    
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
    audio_response: Optional[Dict[str, Any]] = Field(None, alias="audioResponse")
    
    class Config:
        populate_by_name = True


class ConversationSummary(BaseModel):
    """Summary of a conversation for history"""
    id: str
    started_at: datetime = Field(alias="startedAt")
    ended_at: Optional[datetime] = Field(None, alias="endedAt")
    message_count: int = Field(alias="messageCount")
    last_message: Dict[str, Any] = Field(alias="lastMessage")
    context: Optional[ConversationContext] = None
    
    class Config:
        populate_by_name = True


class StyleAdviceRequest(BaseModel):
    """Request for style advice"""
    question: str
    context: Optional[Dict[str, Any]] = None


class StyleAdviceResponse(BaseModel):
    """Response for style advice"""
    advice: str
    suggestions: Optional[List[Dict[str, Any]]] = None


# ============================================
# VISUALIZATION SCHEMAS
# ============================================

class VisualizationGarment(BaseModel):
    """A garment to include in visualization"""
    image: str = Field(..., description="Base64-encoded image of the garment")
    category: str = Field(..., description="Category of the garment (top, pants, etc.)")


class VisualizeOutfitByItemsRequest(BaseModel):
    """Request to visualize an outfit using item IDs"""
    item_ids: List[str] = Field(..., description="List of closet item IDs to visualize", min_items=1, max_items=10)
    mannequin_gender: str = Field(default="male", description="Gender of mannequin (male/female)")
    mannequin_body_type: Optional[str] = Field(None, description="Body type (athletic, average, etc.)")


class VisualizeOutfitRequest(BaseModel):
    """Request to visualize an outfit on a mannequin"""
    garments: List[VisualizationGarment] = Field(..., description="List of garments to visualize")
    mannequin_gender: str = Field(default="male", description="Gender of mannequin (male/female)")
    mannequin_body_type: Optional[str] = Field(None, description="Body type (athletic, average, etc.)")


class VisualizeOutfitResponse(BaseModel):
    """Response with visualization result"""
    success: bool
    image: Optional[str] = Field(None, description="Base64-encoded generated image")
    error: Optional[str] = Field(None, description="Error message if failed")
