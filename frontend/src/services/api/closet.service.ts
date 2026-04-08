/**
 * Closet Service
 * Handles all closet/clothing item operations
 */

import { http } from "./client";
import {
  ClothingItem,
  CreateClothingItemRequest,
  UpdateClothingItemRequest,
  ClosetFilters,
  CategorySummary,
  PaginatedResponse,
} from "./types";

/**
 * Get paginated list of closet items
 */
export async function getItems(filters?: ClosetFilters): Promise<{
  items: ClothingItem[];
  pagination: PaginatedResponse<ClothingItem>["pagination"];
}> {
  const response = await http.get<PaginatedResponse<ClothingItem>>("/closet/items", filters);

  // Handle both wrapped and unwrapped responses
  if (Array.isArray(response)) {
    return {
      items: response as unknown as ClothingItem[],
      pagination: {
        page: 1,
        limit: 20,
        total: (response as unknown as ClothingItem[]).length,
        totalPages: 1,
        hasMore: false,
      },
    };
  }

  return {
    items: response.data || [],
    pagination: response.pagination || {
      page: filters?.page || 1,
      limit: filters?.limit || 20,
      total: (response.data || []).length,
      totalPages: 1,
      hasMore: false,
    },
  };
}

/**
 * Get a single closet item by ID
 */
export async function getItem(id: string): Promise<ClothingItem> {
  return http.get<ClothingItem>(`/closet/items/${id}`);
}

/**
 * Create a new closet item
 */
export async function createItem(data: CreateClothingItemRequest): Promise<ClothingItem> {
  return http.post<ClothingItem>("/closet/items", data);
}

/**
 * Update an existing closet item
 */
export async function updateItem(
  id: string,
  data: UpdateClothingItemRequest,
): Promise<ClothingItem> {
  return http.put<ClothingItem>(`/closet/items/${id}`, data);
}

/**
 * Delete a closet item. Returns the number of outfits affected by CASCADE removal.
 */
export async function deleteItem(id: string): Promise<{ affected_outfits?: number }> {
  const res = await http.delete<{ affected_outfits?: number }>(`/closet/items/${id}`);
  return res ?? {};
}

/**
 * Toggle favorite status for an item
 */
export async function toggleFavorite(id: string): Promise<ClothingItem> {
  return http.post<ClothingItem>(`/closet/items/${id}/favorite`);
}

/**
 * Record that an item was worn
 */
export async function recordWear(id: string, date?: string): Promise<ClothingItem> {
  return http.post<ClothingItem>(`/closet/items/${id}/wear`, { date });
}

/**
 * Get category summary with counts
 */
export async function getCategories(): Promise<CategorySummary[]> {
  return http.get<CategorySummary[]>("/closet/categories");
}

/**
 * AI-powered image analysis to auto-detect item attributes
 */
export async function analyzeImage(imageBase64: string): Promise<{
  suggestedCategory: string;
  suggestedSubcategory: string;
  suggestedColor: string;
  suggestedSecondaryColor?: string;
  suggestedPattern: string;
  suggestedBrand?: string;
  suggestedMaterial?: string;
  suggestedOccasions: string[];
  suggestedSeasons: string[];
  confidence: number;
}> {
  return http.post("/closet/analyze-image", { image: imageBase64 });
}

/**
 * Analyze image using full AI pipeline and automatically add detected items to closet.
 * Accepts either a base64 string (legacy) or a file URI for multipart upload.
 */
export async function analyzeAndAddItems(imageBase64OrUri: string): Promise<{
  items: ClothingItem[];
  count: number;
  message: string;
}> {
  // If it looks like a file URI, send as multipart/form-data
  if (imageBase64OrUri.startsWith("file://") || imageBase64OrUri.startsWith("content://")) {
    const formData = new FormData();
    formData.append("image_file", {
      uri: imageBase64OrUri,
      name: "photo.jpg",
      type: "image/jpeg",
    } as any);
    return http.postForm<{
      items: ClothingItem[];
      count: number;
      message: string;
    }>("/closet/items/analyze", formData);
  }

  // Legacy base64 path
  const response = await http.post<{
    items: ClothingItem[];
    count: number;
    message: string;
  }>("/closet/items/analyze", { image: imageBase64OrUri });
  return response;
}

/**
 * Get total closet item count (lightweight — fetches 1 item to read pagination.total).
 * Used for return-visit detection in post-onboarding bridge.
 */
export async function getClosetCount(): Promise<number> {
  const response = await http.get<{ items: any[]; pagination: { total: number } }>(
    "/closet/items",
    { page: 1, limit: 1 },
  );
  return response.pagination?.total ?? 0;
}

/**
 * Directly add a pre-processed auto-mode item to closet (skip re-segmentation)
 */
export async function directAddItem(
  imageBase64: string,
  category: string,
  embedding: number[],
): Promise<{ items: ClothingItem[]; count: number; message: string }> {
  const response = await http.post<{
    items: ClothingItem[];
    count: number;
    message: string;
  }>("/closet/items/direct-add", { image: imageBase64, category, embedding });
  return response;
}

export const closetService = {
  getItems,
  getItem,
  createItem,
  updateItem,
  deleteItem,
  toggleFavorite,
  recordWear,
  getCategories,
  analyzeImage,
  analyzeAndAddItems,
  getClosetCount,
};

export default closetService;
