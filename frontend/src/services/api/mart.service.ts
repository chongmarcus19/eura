/**
 * Mart Service
 * Handles all Mira Mart shopping feed operations
 */

import { Image } from 'expo-image';
import { http } from './client';
import {
  MartProduct,
  MartFeedResponse,
  Brand,
} from './mart.types';

/**
 * Get the product feed (auto-detects starter vs gap mode)
 */
export async function getFeed(maxPerGap?: number, page?: number): Promise<MartFeedResponse> {
  const params: Record<string, any> = {};
  if (maxPerGap) params.max_per_gap = maxPerGap;
  if (page) params.page = page;
  return http.get<MartFeedResponse>('/mart/feed', params);
}

/**
 * Get full integration scoring for a feed item.
 * Passes gap info so the backend can score without re-searching SerpAPI.
 */
export async function getItemDetail(
  productId: string,
  gapType?: string,
  gapCategory?: string,
): Promise<Partial<MartProduct>> {
  const params: Record<string, any> = {};
  if (gapType) params.gap_type = gapType;
  if (gapCategory) params.gap_category = gapCategory;
  // http client already unwraps { success, data } → returns data
  return http.get<Partial<MartProduct>>(`/mart/feed/item/${productId}`, params);
}

/**
 * Add a product to bookmarks
 */
export async function addBookmark(product: MartProduct): Promise<void> {
  await http.post('/mart/bookmarks', {
    product_id: product.product_id,
    product_data: product,
  });
}

/**
 * Remove a product from bookmarks
 */
export async function removeBookmark(productId: string): Promise<void> {
  await http.delete(`/mart/bookmarks/${productId}`);
}

/**
 * Get bookmarked product IDs (lightweight, for UI state)
 */
export async function getBookmarkIds(): Promise<string[]> {
  return http.get<string[]>('/mart/bookmarks/ids');
}

/**
 * Get full bookmarked products (for Saved view)
 */
export async function getBookmarks(): Promise<MartProduct[]> {
  const res = await http.get<{ bookmarks: MartProduct[]; count: number }>('/mart/bookmarks');
  return res.bookmarks;
}

/**
 * Search the shared brand catalog
 */
export async function searchBrands(query: string): Promise<Brand[]> {
  return http.get<Brand[]>('/mart/brands', { q: query });
}

/**
 * Get user's favorite brands
 */
export async function getFavoriteBrands(): Promise<Brand[]> {
  return http.get<Brand[]>('/mart/brands/favorites');
}

/**
 * Add a brand to favorites
 */
export async function addFavoriteBrand(brandId: string): Promise<void> {
  await http.post('/mart/brands/favorites', { brand_id: brandId });
}

/**
 * Remove a brand from favorites
 */
export async function removeFavoriteBrand(brandId: string): Promise<void> {
  await http.delete(`/mart/brands/favorites/${brandId}`);
}

/**
 * Background prefetch: fetch page-1 feed and cache product images.
 * Call once after auth so images are ready before the user opens Mart.
 */
let _prefetched = false;
export function resetPrefetch(): void {
  _prefetched = false;
}
export async function prefetchFeed(): Promise<void> {
  if (_prefetched) return;
  _prefetched = true;
  try {
    const response = await getFeed(3, 1);
    const urls = response.items.map(i => i.image_url).filter(Boolean);
    if (urls.length > 0) {
      Image.prefetch(urls);
    }
  } catch (e) {
    console.warn('[Mart] prefetchFeed failed:', e);
    _prefetched = false; // allow retry on next app foreground
  }
}

export const martService = {
  getFeed,
  getItemDetail,
  addBookmark,
  removeBookmark,
  getBookmarkIds,
  getBookmarks,
  searchBrands,
  getFavoriteBrands,
  addFavoriteBrand,
  removeFavoriteBrand,
  prefetchFeed,
  resetPrefetch,
};

export default martService;
