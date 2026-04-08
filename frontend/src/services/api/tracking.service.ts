/**
 * Outfit Tracking Service
 *
 * Fire-and-forget tracking for outfit generation and wear events.
 * Feeds ML training data to improve AI outfit recommendations.
 * All errors are silently swallowed — never throws.
 */

import { http } from "./client";

// ---- Types ----

export type OutfitTrigger = "random" | "manual" | "ai";

// ---- Public API ----

/**
 * Track an outfit the user saved.
 * Logs the generation record and immediately marks it as 'saved'.
 *
 * @param itemIds       Closet item UUIDs in the outfit.
 * @param savedOutfitId The outfit ID returned by the create-outfit endpoint.
 * @param trigger       How the outfit was created ('random' | 'manual' | 'ai').
 * @param context       Optional extra context (occasion, anchor_item, etc.).
 */
export function trackOutfitSaved(
  itemIds: string[],
  savedOutfitId: string,
  trigger: OutfitTrigger = "manual",
  context?: Record<string, unknown>,
): void {
  // Single atomic POST — user_action + saved_outfit_id are written in the
  // same INSERT on the backend, so there's no orphaned generation record if
  // the request is lost after creation.
  http
    .post("/tracking/outfits/generations", {
      outfit_items: itemIds,
      generation_context: { trigger, ...context },
      outfit_metadata: {},
      user_action: "saved",
      saved_outfit_id: savedOutfitId,
    })
    .catch(() => {});
}

/**
 * Track when a user marks a saved outfit as worn.
 * POSTs to /tracking/outfits/{id}/wear.
 *
 * @param outfitId The saved outfit's UUID.
 */
export function trackOutfitWear(outfitId: string): void {
  http.post(`/tracking/outfits/${outfitId}/wear`).catch(() => {});
}

/**
 * Track when a user dismisses an outfit without saving or rejecting.
 * Swipe-away / navigate-away = implicit weak rejection signal (~0.3 confidence).
 *
 * @param itemIds  Closet item UUIDs that were in the dismissed outfit.
 * @param trigger  How the outfit was created.
 * @param context  Optional extra context.
 */
export function trackOutfitDismissed(
  itemIds: string[],
  trigger: OutfitTrigger = "ai",
  context?: Record<string, unknown>,
): void {
  if (itemIds.length === 0) return;
  http
    .post("/tracking/outfits/generations", {
      outfit_items: itemIds,
      generation_context: { trigger, ...context },
      outfit_metadata: {},
      user_action: "dismissed",
    })
    .catch(() => {});
}

/**
 * Track when a user requests a regeneration (implicit "reject all" signal).
 *
 * @param itemIds  Closet item UUIDs from the outfit being replaced.
 * @param trigger  How the original outfit was created.
 * @param context  Optional extra context.
 */
export function trackOutfitRegenerated(
  itemIds: string[],
  trigger: OutfitTrigger = "ai",
  context?: Record<string, unknown>,
): void {
  if (itemIds.length === 0) return;
  http
    .post("/tracking/outfits/generations", {
      outfit_items: itemIds,
      generation_context: { trigger, ...context },
      outfit_metadata: {},
      user_action: "regenerated",
    })
    .catch(() => {});
}

/**
 * Track an item swap during outfit editing.
 *
 * @param outfitItemIds  Current outfit item UUIDs.
 * @param swappedOutId   The item UUID that was swapped out.
 * @param swappedInId    The item UUID that was swapped in (if known).
 */
export function trackItemSwap(
  outfitItemIds: string[],
  swappedOutId: string,
  swappedInId?: string,
): void {
  if (outfitItemIds.length === 0) return;
  http
    .post("/tracking/outfits/generations", {
      outfit_items: outfitItemIds,
      generation_context: {
        trigger: "ai",
        interaction: "item_swap",
        swapped_out: swappedOutId,
        swapped_in: swappedInId,
      },
      outfit_metadata: {},
      user_action: "item_swapped",
    })
    .catch(() => {});
}

export const outfitTrackingService = {
  trackOutfitSaved,
  trackOutfitWear,
  trackOutfitDismissed,
  trackOutfitRegenerated,
  trackItemSwap,
};

export default outfitTrackingService;
