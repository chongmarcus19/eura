/**
 * Mira Mart Type Definitions
 * Types matching the Mart Flask API (port 5001) response shapes
 */

// ============================================
// Product Types
// ============================================

export interface MartPairingItem {
  id?: string;
  category: string;
  color?: string;
  name?: string;
  imageUrl?: string;
  formality?: number;
}

export interface MartOutfitPairing {
  score: number;
  coherence?: number;
  items: MartPairingItem[];
}

export interface MartProduct {
  product_id: string;
  title: string;
  brand: string;
  price: string;
  currency: string;
  image_url: string;
  product_url: string;
  source: string;
  rating: number | null;
  reviews: number | null;
  gap_id: string;
  gap_title: string;
  gap_category?: string;
  gap_severity?: string;
  mode: "starter" | "gap";
  integration_score: number | null;
  viable_outfits?: number;
  verdict?: string;
  confidence?: string;
  outfit_unlock_count: number | null;
  best_pairings: MartOutfitPairing[];
  is_favorite_brand?: boolean;
}

// ============================================
// Feed Response
// ============================================

export interface MartFeedResponse {
  mode: "starter" | "gap";
  item_count: number;
  closet_size: number;
  gap_count?: number;
  overall_score?: number;
  items: MartProduct[];
  message: string;
  page: number;
  has_more: boolean;
}

// ============================================
// Gap Types
// ============================================

export interface MartGap {
  type: string;
  description: string;
  category: string;
  recommendations: string[];
  severity: string;
  outfitUnlockCount: number;
}

export interface MartGapsResponse {
  gaps: MartGap[];
  stats: {
    totalItems: number;
    gender: string;
  };
  overallScore: number;
}

// ============================================
// Filter State
// ============================================

export interface MartFilters {
  categories: string[];
  brands: string[];
}

// ============================================
// Closet Count
// ============================================

export interface MartClosetCountResponse {
  count: number;
}

// ============================================
// Brand Types
// ============================================

export interface Brand {
  brand_id: string;
  name: string;
  category: string | null;
  is_favorite?: boolean;
}
