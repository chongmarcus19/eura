/**
 * Mira Mart Type Definitions
 * Types matching the Mart Flask API (port 5001) response shapes
 */

// ============================================
// Product Types
// ============================================

export interface MartProduct {
  product_id: string;
  title: string;
  brand: string;
  price: string;
  currency: string;
  image_url: string;
  image_urls?: string[];
  product_url: string;
  source: string;
  rating: number | null;
  reviews: number | null;
  gap_category?: string;
  mode: "starter" | "gap";
  // Harness-native fields (converged feed). `origin`/`rationale`/`category` are the
  // taste-first replacements for the retired gap_* semantics — read these for copy.
  // `origin` is required + non-null: it replaced `gap_id` as the keyExtractor / analytics key.
  origin: "gap" | "affinity" | "enhancement";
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
  image_urls?: string[];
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
  /** Immutable edition identity used for view and commerce attribution. */
  drop_id?: string | null;
  drop_date?: string | null;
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
  /** The background build failed. Stop polling and offer an explicit retry. */
  build_failed?: boolean;
  feed_meta?: {
    size?: number | null;
    ratio?: string | null;
    origins?: Record<string, number>;
    thin?: boolean | null;
  };
  /**
   * Which cards this user has ALREADY reacted to, keyed by the same `product_id` each card
   * carries (and the same one we post back to /mart/signal) — so this is a direct lookup, never
   * a normalized match.
   *
   * It exists because our card lock used to live only in React state: an app restart re-opened
   * every card, and a second tap wrote a SECOND weight into the taste ledger. The server is the
   * only place that knows, so it tells us.
   *
   * A disliked LOOK is not reported — the engine records nothing that identifies the look on
   * that path. Looks that were LIKED are, under their `look:<id>` id.
   */
  reactions?: Record<string, "positive" | "negative">;
  /**
   * One casual line from Eura about THIS drop — "grabbed you some fall layers and a couple
   * boots, keeping it under $150". Written by need-gen in the same call that plans the needs,
   * so it costs no extra model call.
   *
   * It is what makes the feedback box usable: the user cannot correct a drop whose reasoning
   * they cannot see. Empty string (never absent) on a legacy drop — render nothing.
   */
  drop_summary?: string;
}

export interface MartActivationResponse {
  promoted: boolean;
  active_drop_id: string | null;
  active_drop_date?: string | null;
  candidate_stale: boolean;
  candidate_expired: boolean;
  should_prefetch_mart: boolean;
}

// ============================================
// Feed shaping responses
// ============================================

export interface MartSignalResponse {
  reply: string;
  unresolved: boolean;
  ambiguous: boolean;
  saved: boolean;
  turn: number;
  /** Which reaction an `undo` reversed, so we clear the right control. Absent on other signals. */
  undid?: "positive" | "negative";
}

export interface MartFeedbackResponse {
  reply: string;
  unresolved: boolean;
  /** True only when the message produced a direction or sentiment the Mart can apply. */
  accepted: boolean;
  turn: number;
  /** The next scheduled feed refresh can fold this feedback into the drop. */
  dirty: boolean;
}

// ============================================
// Filter State
// ============================================

export interface MartFilters {
  categories: string[];
  brands: string[];
}
