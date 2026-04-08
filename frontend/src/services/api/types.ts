/**
 * Type definitions for Mira API
 * These match the backend API specification
 */

// ============================================
// Common Types
// ============================================

export interface ApiResponse<T> {
  success: boolean;
  data: T;
  message?: string;
  error?: string;
}

export interface PaginatedResponse<T> {
  success: boolean;
  data: T[];
  pagination: {
    page: number;
    limit: number;
    total: number;
    totalPages: number;
    hasMore: boolean;
  };
}

// ============================================
// User Types
// ============================================

export interface StyleProfile {
  favoriteColors: string[];
  preferredStyles: string[];
  avoidColors: string[];
  bodyType?: string;
  lifestyle?: string;
}

export interface UserPreferences {
  notifications: boolean;
  darkMode: boolean;
  language: string;
  measurementUnit: "metric" | "imperial";
}

export interface UserStats {
  totalItems: number;
  totalOutfits: number;
  favoriteItems: number;
}

export interface User {
  id: string;
  email: string;
  name: string;
  avatar?: string;
  styleProfile?: StyleProfile;
  preferences: UserPreferences;
  stats?: UserStats;
  createdAt: string;
  updatedAt: string;
}

// ============================================
// Authentication Types
// ============================================

export interface AuthTokens {
  accessToken: string;
  refreshToken: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  name: string;
  styleProfile?: StyleProfile;
}

export interface AuthResponse {
  user: User;
  accessToken: string;
  refreshToken: string;
}

export interface SocialAuthResponse {
  user: User;
  accessToken: string;
  refreshToken: string;
  isNewUser: boolean;
}

// ============================================
// Layer Types
// ============================================

export type LayerPosition =
  | "under"
  | "base"
  | "mid"
  | "outer"
  | "bottom"
  | "full"
  | "feet"
  | "accent";
export type LayerRole = LayerPosition | "bottom_under";

export const LAYER_POSITION_LABELS: Record<LayerPosition, string> = {
  under: "Underlayer",
  base: "Base Layer",
  mid: "Mid Layer",
  outer: "Outer Layer",
  bottom: "Bottom",
  full: "Full Body",
  feet: "Footwear",
  accent: "Accessory",
};

export const LAYER_DISPLAY_ORDER: LayerPosition[] = [
  "under",
  "base",
  "mid",
  "outer",
  "bottom",
  "full",
  "feet",
  "accent",
];

// ============================================
// Clothing Item Types
// ============================================

export interface ClothingItem {
  id: string;
  userId: string;
  name: string;
  category: string;
  subcategory: string;
  color: string;
  secondaryColor?: string;
  pattern?: string;
  brand?: string;
  size?: string;
  material?: string;
  occasions: string[];
  seasons: string[];
  imageUrl: string;
  thumbnailUrl?: string;
  purchaseDate?: string;
  purchasePrice?: number;
  notes?: string;
  wearCount: number;
  lastWornDate?: string;
  isFavorite: boolean;
  tags: string[];
  layerPosition?: LayerPosition;
  layerRole?: LayerRole;
  createdAt: string;
  updatedAt: string;
}

export interface CreateClothingItemRequest {
  name: string;
  category: string;
  subcategory: string;
  color: string;
  secondaryColor?: string;
  pattern?: string;
  brand?: string;
  size?: string;
  material?: string;
  occasions?: string[];
  seasons?: string[];
  image?: string; // Base64 or file
  purchaseDate?: string;
  purchasePrice?: number;
  notes?: string;
  tags?: string[];
}

export interface UpdateClothingItemRequest {
  name?: string;
  category?: string;
  subcategory?: string;
  color?: string;
  secondaryColor?: string;
  pattern?: string;
  brand?: string;
  size?: string;
  material?: string;
  occasions?: string[];
  seasons?: string[];
  imageUrl?: string;
  purchaseDate?: string;
  purchasePrice?: number;
  notes?: string;
  tags?: string[];
  isFavorite?: boolean;
}

export interface ClosetFilters {
  page?: number;
  limit?: number;
  category?: string;
  subcategory?: string;
  color?: string;
  brand?: string;
  occasion?: string;
  season?: string;
  isFavorite?: boolean;
  search?: string;
  sortBy?: string;
  sortOrder?: "asc" | "desc";
}

export interface CategorySummary {
  category: string;
  count: number;
  subcategories: string[];
}

// ============================================
// Outfit Types
// ============================================

export interface Outfit {
  id: string;
  userId: string;
  name: string;
  items: ClothingItem[];
  itemIds: string[];
  occasion?: string;
  season?: string;
  weather?: string;
  notes?: string;
  rating?: number;
  wearCount: number;
  lastWornDate?: string;
  isFavorite: boolean;
  isGenerated: boolean;
  tags: string[];
  previewImageUrl?: string;
  detailImageUrl?: string;
  createdAt: string;
  updatedAt: string;
}

export interface CreateOutfitRequest {
  name: string;
  itemIds: string[];
  occasion?: string;
  season?: string;
  weather?: string;
  notes?: string;
  tags?: string[];
}

export interface UpdateOutfitRequest {
  name?: string;
  itemIds?: string[];
  occasion?: string;
  season?: string;
  weather?: string;
  notes?: string;
  tags?: string[];
}

export interface OutfitFilters {
  page?: number;
  limit?: number;
  occasion?: string;
  season?: string;
  isFavorite?: boolean;
  tags?: string;
  sortBy?: string;
  sortOrder?: "asc" | "desc";
}

export interface GenerateOutfitRequest {
  occasion: string;
  weather?: string;
  temperature?: number;
  preferences?: {
    style?: string;
    colorPalette?: string[];
    excludeItemIds?: string[];
    includeItemIds?: string[];
    mood?: string;
  };
  count?: number;
}

export interface GapSignal {
  slot: string;
  label: string;
  examples: string;
  mart_query: string;
  weather: string;
  message: string;
}

export interface OutfitSuggestion {
  outfit: Outfit & {
    reasoning: string;
    styleNotes: string;
  };
  matchScore: number;
  alternatives: {
    [slotType: string]: ClothingItem[];
  };
  gapsDetected?: GapSignal[];
  gapMessage?: string | null;
}

export interface GenerateOutfitResponse {
  suggestions: OutfitSuggestion[];
  styleAdvice: string;
}

export interface ScheduledOutfit {
  id: string;
  outfitId: string;
  date: string;
  outfit: Outfit;
  occasion?: string;
  notes?: string;
}

// ============================================
// Conversation Types
// ============================================

export interface ConversationContext {
  currentOutfit?: string[];
  occasion?: string;
  location?: string;
  weather?: {
    condition: string;
    temperature: number;
  };
}

export interface MessageAttachment {
  type: "image" | "outfit" | "item";
  data: string;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  attachments?: MessageAttachment[];
  suggestions?: {
    type: "outfit" | "item" | "action";
    data: any;
    label: string;
  }[];
  actions?: {
    type: string;
    label: string;
    payload: any;
  }[];
}

export interface Conversation {
  id: string;
  userId: string;
  startedAt: string;
  endedAt?: string;
  context?: ConversationContext;
  messages: Message[];
  messageCount?: number;
  lastMessage?: {
    content: string;
    timestamp: string;
  };
}

export interface StartConversationRequest {
  context?: ConversationContext;
  initialMessage?: string;
}

export interface StartConversationResponse {
  conversation: Conversation;
  greeting: string;
}

export interface SendMessageRequest {
  content: string;
  attachments?: MessageAttachment[];
}

export interface SendMessageResponse {
  userMessage: Message;
  assistantMessage: Message;
  extraMessages?: Message[];
}

// ============================================
// Onboarding Types
// ============================================

export interface OnboardingStepStatus {
  completed: boolean;
  completed_at: string | null;
}

export interface OnboardingStatus {
  onboarding_completed: boolean;
  onboarding_completed_at: string | null;
  steps: {
    color_palette: OnboardingStepStatus;
    pinterest: OnboardingStepStatus;
    fit_preference: { completed: boolean };
  };
}

export interface ColorPaletteAnalysis {
  season: string;
  undertone: string;
  depth: string;
  chroma: string;
  best_colors: string[];
  avoid_colors: string[];
  confidence: number;
  quality_note: string;
  reasoning: string;
  analyzed_at: string;
}

/** Rejection info returned on RED tier. */
export interface ColorAnalysisRejection {
  title: string;
  message: string;
  action: string;
}

/**
 * Full tiered response from POST /color-analysis/analyze.
 * RED tier: status="rejected", only confidence + rejection populated.
 * YELLOW/GREEN tier: status="success", full analysis fields populated.
 */
export interface ColorAnalysisResponse {
  status: "success" | "rejected";
  tier: "red" | "yellow" | "green";
  confidence: number;
  // RED tier
  rejection?: ColorAnalysisRejection;
  // YELLOW/GREEN tier
  season?: string;
  undertone?: string;
  depth?: string;
  chroma?: string;
  best_colors?: string[];
  avoid_colors?: string[];
  reasoning?: string;
  quality_note?: string;
  warnings?: string[];
  show_dual_palette?: boolean;
  alternative_season?: string | null;
  alternative_best_colors?: string[];
  analyzed_at?: string;
  retake_nudge?: string;
}

/** Pre-capture guidance tip. */
export interface CaptureGuidanceTip {
  icon: string;
  text: string;
  detail: string;
}

/** Response from GET /color-analysis/capture-guidance. */
export interface CaptureGuidance {
  title: string;
  tips: CaptureGuidanceTip[];
}
