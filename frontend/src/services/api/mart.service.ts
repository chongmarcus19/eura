/**
 * Mart Service
 * Handles all Mira Mart shopping feed operations
 */

import { Image } from "react-native";
import { http } from "./client";
import {
  MartProduct,
  MartFeedResponse,
  MartSignalResponse,
  MartFeedbackResponse,
  MartActivationResponse,
} from "./mart.types";
import { setActiveMartDropId } from "./mart-analytics.service";

/**
 * Get the product feed (auto-detects starter vs gap mode)
 */
export async function getFeed(
  maxPerGap?: number,
  page?: number,
  retryBuild = false,
): Promise<MartFeedResponse> {
  const params: Record<string, any> = {};
  if (maxPerGap) params.max_per_gap = maxPerGap;
  if (page) params.page = page;
  if (retryBuild) params.retry = true;
  if ((page ?? 1) === 1 && !retryBuild) {
    if (_pageOneInFlight) return _pageOneInFlight;
    _pageOneInFlight = http.get<MartFeedResponse>("/mart/feed", params);
    try {
      const response = await _pageOneInFlight;
      setActiveMartDropId(response.drop_id);
      _activeDropId = response.drop_id || null;
      return response;
    } finally {
      _pageOneInFlight = null;
    }
  }
  return http.get<MartFeedResponse>("/mart/feed", params);
}

let _pageOneInFlight: Promise<MartFeedResponse> | null = null;
let _activeDropId: string | null = null;

/**
 * Add a product to bookmarks
 */
export async function addBookmark(
  product: MartProduct,
  sourceDropId?: string | null,
): Promise<void> {
  await http.post("/mart/bookmarks", {
    product_id: product.product_id,
    product_data: product,
    source_drop_id: sourceDropId || _activeDropId,
  });
}

/**
 * Remove a product from bookmarks
 */
export async function removeBookmark(productId: string): Promise<void> {
  // Product IDs are opaque and commonly contain slashes (`gid://shopify/...`).
  // Sending one as a path segment cannot match the backend's legacy route even
  // when percent-encoded, because the ASGI server decodes the slash before
  // route matching. Keep it in a query parameter instead.
  await http.delete(`/mart/bookmarks?product_id=${encodeURIComponent(productId)}`);
}

/**
 * Get bookmarked product IDs (lightweight, for UI state)
 */
export async function getBookmarkIds(): Promise<string[]> {
  return http.get<string[]>("/mart/bookmarks/ids");
}

export type MartSignal = "positive" | "negative" | "interest";

/**
 * Take back a reaction on a card.
 *
 * We do NOT say which reaction to reverse — the server reverses whichever the item currently
 * carries. Our view of that can be stale (another device, an older drop), and guessing wrong
 * would ask it to undo something that never happened.
 */
export async function undoSignal(productId: string): Promise<MartSignalResponse> {
  return http.post<MartSignalResponse>("/mart/signal", { product_id: productId, signal: "undo" });
}

/**
 * Record a taste signal on a card — the shaping loop's entry point.
 *
 * FIRE AND FORGET, DELIBERATELY. The route is dark behind a backend flag and answers 404 while
 * it is off, and a taste signal is never worth failing a bookmark (or a tap) over. Errors are
 * swallowed here rather than at each call site so no caller has to remember to.
 *
 * `product_id` IS THE ONLY IDENTIFIER THE BACKEND WILL ACCEPT, and that is not an arbitrary
 * choice: the backend resolves it against the drop it stored, and the *title* we render has been
 * cleaned for display, so it no longer matches the record the server holds. Sending a title
 * would fail to resolve every time — and would still answer 200.
 */
export async function sendSignal(productId: string, signal: MartSignal): Promise<void> {
  try {
    await recordSignal(productId, signal);
  } catch {
    // Dark flag, offline, stale drop — none of these should surface to the user.
  }
}

/** Expand the search thumbnail with images embedded by the retailer product page. */
export async function getProductGallery(productId: string): Promise<string[]> {
  const response = await http.get<{ image_urls: string[] }>(
    `/mart/product-gallery?product_id=${encodeURIComponent(productId)}`,
  );
  return response.image_urls;
}

export type ProductImageFit = "editorial" | "studio" | "unknown";

/** Classify a cached retailer image so editorial photos can render full-bleed. */
export async function getProductImageFit(url: string): Promise<ProductImageFit> {
  const response = await http.get<{ fit: ProductImageFit }>(
    `/mart/image-fit?url=${encodeURIComponent(url)}`,
  );
  return response.fit;
}

/**
 * Record an explicit card reaction and return the server's acknowledgement.
 *
 * Unlike `sendSignal`, callers use this for a visible UI state and therefore need to know when a
 * stale drop or a disabled surface prevented the signal from landing.
 */
export async function recordSignal(
  productId: string,
  signal: MartSignal,
): Promise<MartSignalResponse> {
  return http.post<MartSignalResponse>("/mart/signal", { product_id: productId, signal });
}

/** Apply broad written direction to the current Mart drop. */
export async function sendFeedback(message: string): Promise<MartFeedbackResponse> {
  return http.post<MartFeedbackResponse>("/mart/feedback", { message });
}

/**
 * Get full bookmarked products (for Saved view)
 */
export async function getBookmarks(): Promise<MartProduct[]> {
  const res = await http.get<{ bookmarks: MartProduct[]; count: number }>("/mart/bookmarks");
  return res.bookmarks;
}

/**
 * Background prefetch: fetch page-1 feed and cache product images.
 * Call once after auth so images are ready before the user opens Mart.
 */
let _prefetched = false;
let _prefetchPromise: Promise<void> | null = null;
let _prefetchEpoch = 0;
let _activationPromise: Promise<MartActivationResponse> | null = null;
let _activationEpoch = 0;
export function resetPrefetch(): void {
  _prefetchEpoch += 1;
  _activationEpoch += 1;
  _prefetched = false;
  _prefetchPromise = null;
  _activationPromise = null;
  _pageOneInFlight = null;
  _activeDropId = null;
  setActiveMartDropId(null);
}

/** Cheap foreground activation. This endpoint never generates a feed. */
export async function activateDailyMart(): Promise<MartActivationResponse> {
  if (_activationPromise) return _activationPromise;
  const activationEpoch = _activationEpoch;
  const request = http.post<MartActivationResponse>("/mart/foreground", {});
  _activationPromise = request;
  try {
    const result = await request;
    if (activationEpoch !== _activationEpoch) return result;
    if (result.promoted) resetPrefetch();
    if (result.active_drop_id) {
      _activeDropId = result.active_drop_id;
      setActiveMartDropId(result.active_drop_id);
    }
    return result;
  } finally {
    if (_activationPromise === request) _activationPromise = null;
  }
}

/** Record a real Mart focus; lazy mount and startup prefetch do not call this. */
export async function recordMartView(): Promise<void> {
  const result = await http.post<{ active_drop_id: string | null }>("/mart/view", {});
  if (result.active_drop_id) {
    _activeDropId = result.active_drop_id;
    setActiveMartDropId(result.active_drop_id);
  }
}
export async function prefetchFeed(): Promise<void> {
  if (_prefetched) return;
  if (_prefetchPromise) return _prefetchPromise;

  const prefetchEpoch = _prefetchEpoch;
  const request = (async () => {
    try {
      const response = await getFeed(3, 1);
      const urls = [
        ...response.items.map((item) => item.image_url),
        ...(response.looks ?? []).flatMap((look) => look.items.map((item) => item.image_url)),
      ]
        .filter(Boolean)
        .filter((url, index, all) => all.indexOf(url) === index)
        .slice(0, 12);

      // The feed request warms the backend/drop cache; these requests warm the
      // device image cache so Mart cards do not arrive as empty rectangles.
      await Promise.allSettled(urls.map((url) => Image.prefetch(url)));
      if (prefetchEpoch === _prefetchEpoch) _prefetched = true;
    } catch (e) {
      console.warn("[Mart] prefetchFeed failed:", e);
      if (prefetchEpoch === _prefetchEpoch) {
        _prefetched = false; // allow retry on next app foreground
      }
    }
  })();

  _prefetchPromise = request;
  const clearRequest = () => {
    if (_prefetchPromise === request) _prefetchPromise = null;
  };
  request.then(clearRequest, clearRequest);
  return request;
}

export const martService = {
  getFeed,
  addBookmark,
  removeBookmark,
  getBookmarkIds,
  getBookmarks,
  sendSignal,
  getProductGallery,
  getProductImageFit,
  recordSignal,
  sendFeedback,
  undoSignal,
  prefetchFeed,
  resetPrefetch,
  activateDailyMart,
  recordMartView,
};

export default martService;
