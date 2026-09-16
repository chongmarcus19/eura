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

/**
 * One product pick, as the backend sends it. The wire contract is
 * `backend/services/mart/card_contract.py` (SHOP_CARD_FIELDS) and BOTH doors send exactly this:
 * the sidecar pushes it as a `shop_products` message on a voice turn, and the text door attaches
 * it to the assistant message as a `products` attachment. Defined here rather than in
 * `useEuraSidecar` because it is no longer the sidecar's private shape — that hook re-exports it
 * for its existing importers.
 */
export interface ShopProduct {
  title: string;
  brand: string;
  price: string;
  source: string;
  /** "resale" for secondhand (Grailed, StockX, …); "" otherwise. */
  source_type: string;
  image_url: string;
  product_url: string;
}

/**
 * A visual reference card — the piece Eura NAMED mid-coaching, not a shop pick.
 *
 * Deliberately a different type from `ShopProduct` rather than a partial of it: there is no
 * price, no source and no source_type, and the omission is the contract (backend mirror:
 * `REFERENCE_CARD_FIELDS` in services/mart/reference_card.py). The job is comprehension —
 * "this is what I mean" — so the card shows a picture and a name and nothing that reads as a
 * storefront.
 */
export interface ReferenceCardsAttachment {
  cards: ReferenceCard[];
}

export interface ReferenceCard {
  item_name: string;
  image_url: string;
}

export type LookBoardSlotName = "outerwear" | "top" | "bottom" | "full" | "feet" | "accessory";

export interface LookBoardSlot {
  slot: LookBoardSlotName;
  item_name: string;
  image_url: string;
  display_image_url: string;
  source: "reference" | "owned";
}

export interface LookBoard {
  version: 1;
  board_id: string;
  title: string;
  slots: LookBoardSlot[];
}

/** The parsed `products` attachment payload — what the text door JSON-encodes into `data`. */
export interface ShopProductsAttachment {
  query: string;
  products: ShopProduct[];
}

export interface MessageAttachment {
  type: "image" | "outfit" | "item" | "products" | "reference_card" | "look_board";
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
