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
  // Harness-native fields (converged feed). `origin`/`rationale`/`category` are the
  // taste-first replacements for the retired gap_* semantics — read these for copy.
  origin?: "gap" | "affinity" | "enhancement";
  rationale?: string;
  category?: string;
  need?: string;
  score?: number | null;
  retailer_url?: string | null;
}

// ============================================
// Look container (converged feed — data.looks[])
// ============================================

/** A single piece INSIDE a look (leaner than MartProduct + role context). */
export interface MartLookItem {
  product_id: string;
  title: string;
  brand: string;
  price: string;
  currency: string;
  image_url: string;
  product_url: string;
  source: string;
  slot?: string;
  category?: string;
  descriptor?: string;
  eura_pov?: string;
  role_score?: number | null;
  on_color?: boolean;
}

/** A whole look Eura assembled — a container of pieces, reacted to as one unit. */
export interface MartLook {
  type: "look";
  look_id: string | null;
  product_id: string; // "look:<look_id>" — keys bookmark/analytics for the whole look
  name: string | null;
  taste_lane?: string | null;
  palette?: string | null;
  silhouette?: string | null;
  eura_pov?: string | null;
  items: MartLookItem[];
  item_count: number;
  role_total?: number | null;
  covered?: number | null;
  complete?: boolean | null;
  set_score?: number | null;
  set_coherence?: number | null;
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
  looks?: MartLook[];
  message: string;
  page: number;
  has_more: boolean;
  /**
   * True while Eura is building this user's first drop in the background (~50s: need-gen +
   * SerpAPI sweep + judge — past our 60s HTTP timeout, so it can't block the request).
   * `items`/`looks` are empty; show a loading state and re-fetch until it flips false.
   */
  building?: boolean;
  feed_meta?: {
    size?: number | null;
    ratio?: string | null;
    origins?: Record<string, number>;
    thin?: boolean | null;
  };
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
