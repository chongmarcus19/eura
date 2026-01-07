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
  measurementUnit: 'metric' | 'imperial';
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
  sortOrder?: 'asc' | 'desc';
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
  sortOrder?: 'asc' | 'desc';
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

export interface OutfitSuggestion {
  outfit: Outfit & {
    reasoning: string;
    styleNotes: string;
  };
  matchScore: number;
  alternatives: {
    [slotType: string]: ClothingItem[];
  };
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
  type: 'image' | 'outfit' | 'item';
  data: string;
}

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  attachments?: MessageAttachment[];
  suggestions?: {
    type: 'outfit' | 'item' | 'action';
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
