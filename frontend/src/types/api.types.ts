/**
 * =============================================================================
 * MIRA API TYPE DEFINITIONS
 * =============================================================================
 * 
 * This file contains all TypeScript interfaces and types for the Mira fashion
 * app API. These types define the expected request/response structures for
 * all backend API endpoints.
 * 
 * IMPORTANT FOR BACKEND DEVELOPERS:
 * - All API responses should follow the ApiResponse<T> wrapper structure
 * - Dates should be returned as ISO 8601 strings
 * - IDs should be UUIDs (string format)
 * - Images should be returned as URLs (base URL configured in API config)
 * 
 * =============================================================================
 */

// =============================================================================
// GENERIC API TYPES
// =============================================================================

/**
 * Standard API response wrapper
 * All API endpoints should return data in this format
 */
export interface ApiResponse<T> {
  success: boolean;
  data: T;
  message?: string;
  error?: ApiError;
}

/**
 * Paginated API response for list endpoints
 */
export interface PaginatedResponse<T> {
  success: boolean;
  data: T[];
  pagination: {
    page: number;
    limit: number;
    total: number;
    totalPages: number;
    hasNext: boolean;
    hasPrevious: boolean;
  };
  message?: string;
  error?: ApiError;
}

/**
 * API error structure
 */
export interface ApiError {
  code: string;
  message: string;
  details?: Record<string, string[]>;
}

// =============================================================================
// USER & AUTHENTICATION TYPES
// =============================================================================

/**
 * User profile data
 * GET /api/users/profile
 * PUT /api/users/profile
 */
export interface User {
  id: string;
  email: string;
  name: string;
  avatarUrl?: string;
  createdAt: string;
  updatedAt: string;
  
  // User preferences (from onboarding)
  preferences: UserPreferences;
  
  // Statistics
  stats: UserStats;
}

/**
 * User preferences collected during onboarding
 * POST /api/users/preferences
 * PUT /api/users/preferences
 */
export interface UserPreferences {
  // Basic info
  ageRange?: '18-24' | '25-34' | '35-44' | '45-54' | '55+';
  gender?: 'Woman' | 'Man' | 'Non-binary' | 'Prefer not to say';
  
  // Style preferences
  stylePersonality: StylePersonality[];
  favoriteColors: Color[];
  patterns: Pattern[];
  
  // Fit & lifestyle
  bodyType?: BodyType;
  fitPreference?: FitPreference;
  occasions: Occasion[];
  
  // Values
  budget?: Budget;
  comfortStyleBalance: number; // 0-100, where 0 = comfort first, 100 = style first
  sustainability?: SustainabilityPreference;
  fashionIcons?: string;
  
  // App settings
  voiceActivationEnabled: boolean;
  notificationsEnabled: boolean;
  darkModeEnabled: boolean;
}

export type StylePersonality = 'Minimalist' | 'Bohemian' | 'Classic' | 'Edgy' | 'Romantic' | 'Sporty';
export type Color = 'Black' | 'White' | 'Gray' | 'Brown' | 'Beige' | 'Blue' | 'Red' | 'Pink' | 'Green' | 'Yellow' | 'Purple' | 'Orange' | 'Navy' | 'Cream';
export type Pattern = 'Solid' | 'Stripes' | 'Florals' | 'Geometric' | 'Animal Print' | 'Polka Dots' | 'Plaid' | 'Abstract';
export type BodyType = 'Petite' | 'Tall' | 'Curvy' | 'Athletic' | 'Plus Size';
export type FitPreference = 'Fitted' | 'Relaxed' | 'Oversized' | 'Mix';
export type Occasion = 'Work' | 'Casual' | 'Date Night' | 'Workout' | 'Formal' | 'Travel' | 'Brunch' | 'Wedding';
export type Budget = 'Budget-Friendly' | 'Mid-Range' | 'Premium' | 'Luxury' | 'Mix';
export type SustainabilityPreference = 'Very Important' | 'Somewhat' | 'Not a Priority';

/**
 * User statistics
 */
export interface UserStats {
  totalItems: number;
  totalOutfits: number;
  favoriteItems: number;
  scheduledOutfits: number;
  miraConversations: number;
}

/**
 * Authentication request for login
 * POST /api/auth/login
 */
export interface LoginRequest {
  email: string;
  password: string;
}

/**
 * Authentication request for registration
 * POST /api/auth/register
 */
export interface RegisterRequest {
  email: string;
  password: string;
  name: string;
}

/**
 * Authentication response (login/register)
 */
export interface AuthResponse {
  user: User;
  tokens: {
    accessToken: string;
    refreshToken: string;
    expiresIn: number; // seconds until access token expires
  };
}

/**
 * Token refresh request
 * POST /api/auth/refresh
 */
export interface RefreshTokenRequest {
  refreshToken: string;
}

/**
 * Password reset request
 * POST /api/auth/forgot-password
 */
export interface ForgotPasswordRequest {
  email: string;
}

/**
 * Password reset confirmation
 * POST /api/auth/reset-password
 */
export interface ResetPasswordRequest {
  token: string;
  newPassword: string;
}

// =============================================================================
// CLOSET / CLOTHING ITEM TYPES
// =============================================================================

/**
 * Clothing item in the user's closet
 * GET /api/closet/items
 * GET /api/closet/items/:id
 * POST /api/closet/items
 * PUT /api/closet/items/:id
 * DELETE /api/closet/items/:id
 */
export interface ClothingItem {
  id: string;
  userId: string;
  
  // Basic info
  name: string;
  category: ClothingCategory;
  subcategory?: string;
  
  // Visual attributes
  primaryColor: Color;
  secondaryColors?: Color[];
  pattern?: Pattern;
  
  // Image data
  imageUrl: string;
  thumbnailUrl: string;
  
  // Optional details
  brand?: string;
  size?: string;
  material?: string;
  purchasePrice?: number;
  purchaseDate?: string;
  
  // Categorization
  occasions: Occasion[];
  seasons: Season[];
  tags: string[];
  
  // Layer system
  /** Default layer position stored at ingestion (under/base/mid/outer/bottom/full/feet/accent) */
  layerPosition?: LayerPosition;
  
  // User interaction
  isFavorite: boolean;
  wearCount: number;
  lastWornDate?: string;
  
  // AI-generated attributes (from image analysis)
  aiAttributes?: AIClothingAttributes;
  
  // Metadata
  createdAt: string;
  updatedAt: string;
}

export type ClothingCategory = 
  | 'tops' 
  | 'bottoms' 
  | 'dresses' 
  | 'outerwear' 
  | 'shoes' 
  | 'accessories' 
  | 'bags' 
  | 'jewelry';

export type Season = 'Spring' | 'Summer' | 'Fall' | 'Winter';

/**
 * Layer position — where an item sits in a layered outfit (inner → outer).
 * Mirrors backend clothing_taxonomy LAYER_MAP values.
 */
export type LayerPosition =
  | 'under'    // intimates, thermals, undershirts (closest to skin)
  | 'base'     // tees, shirts, tanks worn as primary visible top
  | 'mid'      // sweaters, hoodies, cardigans worn over base
  | 'outer'    // jackets, coats, blazers worn as outermost top
  | 'bottom'   // pants, jeans, skirts, shorts
  | 'full'     // dresses, jumpsuits, rompers (replace base + bottom)
  | 'feet'     // shoes and boots
  | 'accent';  // accessories, jewellery, bags

/**
 * Layer role — the role an item played in a specific saved outfit.
 * Same as LayerPosition but includes 'bottom_under' for leggings worn under skirts etc.
 */
export type LayerRole = LayerPosition | 'bottom_under';

/** Human-readable label for a layer position (for UI display) */
export const LAYER_POSITION_LABELS: Record<LayerPosition, string> = {
  under:  'Underlayer',
  base:   'Base',
  mid:    'Mid Layer',
  outer:  'Outer Layer',
  bottom: 'Bottom',
  full:   'Full Body',
  feet:   'Footwear',
  accent: 'Accessory',
};

/** Visual order for stacking garment images (innermost first) */
export const LAYER_DISPLAY_ORDER: LayerPosition[] = [
  'under', 'base', 'mid', 'outer',
  'bottom', 'full',
  'feet',
  'accent',
];

/**
 * AI-generated clothing attributes from image analysis
 * These are populated by the backend when processing uploaded images
 */
export interface AIClothingAttributes {
  detectedColor: string;
  detectedPattern: string;
  detectedCategory: string;
  styleScore: number; // 0-100
  versatilityScore: number; // 0-100
  formality: 'Casual' | 'Smart Casual' | 'Business Casual' | 'Formal';
  suggestedOccasions: Occasion[];
  suggestedSeasons: Season[];
  confidence: number; // 0-1
}

/**
 * Request to add a new clothing item
 * POST /api/closet/items
 */
export interface CreateClothingItemRequest {
  name: string;
  category: ClothingCategory;
  primaryColor: Color;
  secondaryColors?: Color[];
  pattern?: Pattern;
  
  // Image as base64 or file upload
  image: string | File;
  
  // Optional fields
  brand?: string;
  size?: string;
  material?: string;
  purchasePrice?: number;
  purchaseDate?: string;
  occasions?: Occasion[];
  seasons?: Season[];
  tags?: string[];
}

/**
 * Request to update a clothing item
 * PUT /api/closet/items/:id
 */
export interface UpdateClothingItemRequest {
  name?: string;
  category?: ClothingCategory;
  primaryColor?: Color;
  secondaryColors?: Color[];
  pattern?: Pattern;
  brand?: string;
  size?: string;
  material?: string;
  purchasePrice?: number;
  purchaseDate?: string;
  occasions?: Occasion[];
  seasons?: Season[];
  tags?: string[];
  isFavorite?: boolean;
}

/**
 * Filter options for closet items
 * GET /api/closet/items?filters=...
 */
export interface ClothingItemFilters {
  categories?: ClothingCategory[];
  colors?: Color[];
  patterns?: Pattern[];
  occasions?: Occasion[];
  seasons?: Season[];
  isFavorite?: boolean;
  tags?: string[];
  search?: string;
  sortBy?: 'recent' | 'name' | 'color' | 'lastWorn' | 'wearCount' | 'recommended';
  sortOrder?: 'asc' | 'desc';
}

/**
 * Closet statistics
 * GET /api/closet/stats
 */
export interface ClosetStats {
  totalItems: number;
  itemsByCategory: Record<ClothingCategory, number>;
  itemsByColor: Record<Color, number>;
  favoriteCount: number;
  mostWornItems: ClothingItem[];
  leastWornItems: ClothingItem[];
  recentlyAdded: ClothingItem[];
}

// =============================================================================
// OUTFIT TYPES
// =============================================================================

/**
 * Outfit combining multiple clothing items
 * GET /api/outfits
 * GET /api/outfits/:id
 * POST /api/outfits
 * PUT /api/outfits/:id
 * DELETE /api/outfits/:id
 */
export interface Outfit {
  id: string;
  userId: string;
  
  // Basic info
  name: string;
  description?: string;
  
  // Items in the outfit
  items: OutfitItem[];
  
  // Categorization
  occasions: Occasion[];
  seasons: Season[];
  tags: string[];
  
  // Scheduling
  scheduledDates: ScheduledOutfit[];
  
  // AI-generated info
  aiSuggestion?: OutfitAISuggestion;
  
  // User interaction
  isFavorite: boolean;
  wearCount: number;
  lastWornDate?: string;
  
  // Metadata
  createdAt: string;
  updatedAt: string;
  createdBy: 'user' | 'ai';
}

/**
 * Item within an outfit with positioning info
 */
export interface OutfitItem {
  clothingItemId: string;
  clothingItem: ClothingItem;
  position?: number; // Order in the outfit
  notes?: string;
  /** The role this item played in the outfit (which layer slot it filled) */
  layerRole?: LayerRole;
}

/**
 * Scheduled outfit for a specific date
 */
export interface ScheduledOutfit {
  id: string;
  outfitId: string;
  date: string; // ISO date string (YYYY-MM-DD)
  timeOfDay?: 'morning' | 'afternoon' | 'evening';
  notes?: string;
  reminder?: boolean;
  createdAt: string;
}

/**
 * AI-generated outfit suggestion metadata
 */
export interface OutfitAISuggestion {
  reason: string; // Why this outfit was suggested
  styleScore: number; // 0-100
  colorHarmony: number; // 0-100
  weatherSuitability?: number; // 0-100
  occasionMatch?: Occasion;
  alternatives?: string[]; // IDs of alternative items
}

/**
 * Request to create a new outfit
 * POST /api/outfits
 */
export interface CreateOutfitRequest {
  name: string;
  description?: string;
  itemIds: string[];
  occasions?: Occasion[];
  seasons?: Season[];
  tags?: string[];
  scheduledDate?: string;
}

/**
 * Request to update an outfit
 * PUT /api/outfits/:id
 */
export interface UpdateOutfitRequest {
  name?: string;
  description?: string;
  itemIds?: string[];
  occasions?: Occasion[];
  seasons?: Season[];
  tags?: string[];
  isFavorite?: boolean;
}

/**
 * Request to schedule an outfit
 * POST /api/outfits/:id/schedule
 */
export interface ScheduleOutfitRequest {
  date: string; // ISO date string
  timeOfDay?: 'morning' | 'afternoon' | 'evening';
  notes?: string;
  reminder?: boolean;
}

/**
 * Request to generate AI outfit
 * POST /api/outfits/generate
 */
export interface GenerateOutfitRequest {
  occasion?: Occasion;
  season?: Season;
  style?: StylePersonality;
  colors?: Color[];
  includeItemIds?: string[]; // Items that must be included
  excludeItemIds?: string[]; // Items to exclude
  randomize?: boolean; // For random outfit generation
}

/**
 * AI outfit generation response
 * POST /api/outfits/generate
 */
export interface GenerateOutfitResponse {
  outfit: Outfit;
  explanation: string;
  confidence: number;
  alternatives: Outfit[];
}

/**
 * Filter options for outfits
 * GET /api/outfits?filters=...
 */
export interface OutfitFilters {
  occasions?: Occasion[];
  seasons?: Season[];
  isFavorite?: boolean;
  createdBy?: 'user' | 'ai' | 'all';
  search?: string;
  sortBy?: 'recent' | 'name' | 'lastWorn' | 'wearCount';
  sortOrder?: 'asc' | 'desc';
}

/**
 * Calendar view of scheduled outfits
 * GET /api/outfits/calendar?month=YYYY-MM
 */
export interface OutfitCalendar {
  month: string; // YYYY-MM
  scheduledOutfits: {
    date: string;
    outfits: Outfit[];
  }[];
}

// =============================================================================
// MIRA AI CONVERSATION TYPES
// =============================================================================

/**
 * Conversation with Mira AI
 * GET /api/conversations
 * GET /api/conversations/:id
 * POST /api/conversations
 */
export interface Conversation {
  id: string;
  userId: string;
  
  // Conversation metadata
  title?: string;
  startedAt: string;
  endedAt?: string;
  
  // Messages in the conversation
  messages: ConversationMessage[];
  
  // Context
  context?: ConversationContext;
  
  // Related entities
  relatedOutfits?: Outfit[];
  relatedItems?: ClothingItem[];
}

/**
 * Individual message in a conversation
 */
export interface ConversationMessage {
  id: string;
  role: 'user' | 'mira';
  content: string;
  timestamp: string;
  
  // For user messages
  audioUrl?: string; // If sent via voice
  
  // For Mira messages
  suggestions?: MiraSuggestion[];
  actions?: MiraAction[];
}

/**
 * Mira's suggestion within a message
 */
export interface MiraSuggestion {
  type: 'outfit' | 'item' | 'tip';
  outfitId?: string;
  itemId?: string;
  text: string;
  imageUrl?: string;
}

/**
 * Action button in Mira's response
 */
export interface MiraAction {
  label: string;
  action: 'view_outfit' | 'save_outfit' | 'schedule_outfit' | 'view_item' | 'add_item';
  payload: Record<string, string>;
}

/**
 * Context for the conversation
 */
export interface ConversationContext {
  currentOutfit?: string; // ID of outfit being discussed
  currentItem?: string; // ID of item being discussed
  weather?: WeatherInfo;
  upcomingEvent?: string;
  mood?: string;
  cameraFrameUrl?: string; // If user shared camera frame
}

/**
 * Weather information for context-aware suggestions
 */
export interface WeatherInfo {
  temperature: number;
  condition: 'sunny' | 'cloudy' | 'rainy' | 'snowy' | 'windy';
  humidity: number;
  location?: string;
}

/**
 * Request to start a new conversation
 * POST /api/conversations
 */
export interface StartConversationRequest {
  initialMessage?: string;
  context?: ConversationContext;
}

/**
 * Request to send a message to Mira
 * POST /api/conversations/:id/messages
 */
export interface SendMessageRequest {
  content: string;
  isVoice?: boolean;
  audioData?: string; // Base64 encoded audio for voice messages
  cameraFrame?: string; // Base64 encoded image from camera
}

/**
 * Mira's response to a message
 * POST /api/conversations/:id/messages
 */
export interface MiraResponse {
  message: ConversationMessage;
  audioUrl?: string; // URL to audio response for TTS
  shouldContinue: boolean; // Whether conversation should continue
}

/**
 * Voice transcription request
 * POST /api/voice/transcribe
 */
export interface TranscribeVoiceRequest {
  audioData: string; // Base64 encoded audio
  format: 'webm' | 'wav' | 'mp3';
}

/**
 * Voice transcription response
 */
export interface TranscribeVoiceResponse {
  text: string;
  confidence: number;
  duration: number; // Audio duration in seconds
}

/**
 * Text-to-speech request
 * POST /api/voice/synthesize
 */
export interface SynthesizeVoiceRequest {
  text: string;
  voice?: 'default' | 'warm' | 'professional';
}

/**
 * Text-to-speech response
 */
export interface SynthesizeVoiceResponse {
  audioUrl: string;
  duration: number;
}

// =============================================================================
// IMAGE PROCESSING TYPES
// =============================================================================

/**
 * Image upload request
 * POST /api/images/upload
 */
export interface ImageUploadRequest {
  image: string | File; // Base64 or File
  type: 'clothing' | 'outfit' | 'avatar';
}

/**
 * Image upload response
 */
export interface ImageUploadResponse {
  imageUrl: string;
  thumbnailUrl: string;
  analysis?: ImageAnalysis;
}

/**
 * AI image analysis result
 */
export interface ImageAnalysis {
  // Detected clothing attributes
  category?: ClothingCategory;
  color?: Color;
  pattern?: Pattern;
  
  // Segmentation mask for background removal
  maskUrl?: string;
  
  // Confidence scores
  confidence: number;
  
  // Additional detected attributes
  attributes: Record<string, string>;
}

/**
 * Background removal request
 * POST /api/images/remove-background
 */
export interface RemoveBackgroundRequest {
  imageUrl: string;
}

/**
 * Background removal response
 */
export interface RemoveBackgroundResponse {
  processedImageUrl: string;
  maskUrl: string;
}

// =============================================================================
// NOTIFICATIONS TYPES
// =============================================================================

/**
 * User notification
 * GET /api/notifications
 */
export interface Notification {
  id: string;
  userId: string;
  type: NotificationType;
  title: string;
  message: string;
  data?: Record<string, unknown>;
  isRead: boolean;
  createdAt: string;
}

export type NotificationType = 
  | 'outfit_reminder'
  | 'style_tip'
  | 'weather_alert'
  | 'new_suggestion'
  | 'item_reminder'
  | 'system';

/**
 * Notification preferences
 * PUT /api/notifications/preferences
 */
export interface NotificationPreferences {
  outfitReminders: boolean;
  styleTips: boolean;
  weatherAlerts: boolean;
  newSuggestions: boolean;
  itemReminders: boolean;
}

// =============================================================================
// ANALYTICS TYPES
// =============================================================================

/**
 * User style analytics
 * GET /api/analytics/style
 */
export interface StyleAnalytics {
  // Most worn categories
  topCategories: {
    category: ClothingCategory;
    count: number;
    percentage: number;
  }[];
  
  // Color preferences from actual wear
  colorPreferences: {
    color: Color;
    count: number;
    percentage: number;
  }[];
  
  // Style evolution over time
  styleEvolution: {
    month: string;
    dominantStyle: StylePersonality;
    newItems: number;
    outfitsCreated: number;
  }[];
  
  // Wardrobe utilization
  wardrobeUtilization: {
    totalItems: number;
    wornItems: number;
    unwornItems: number;
    utilizationPercentage: number;
  };
  
  // Mira interaction stats
  miraStats: {
    totalConversations: number;
    suggestionsAccepted: number;
    averageRating: number;
  };
}

// =============================================================================
// EXPORT ALL TYPES
// =============================================================================

export type {
  // Re-export for convenience
};
