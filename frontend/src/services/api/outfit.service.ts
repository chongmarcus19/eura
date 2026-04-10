/**
 * Outfit Service
 * Handles all outfit operations including AI generation
 */

import { http } from "./client";
import {
  Outfit,
  CreateOutfitRequest,
  UpdateOutfitRequest,
  OutfitFilters,
  GenerateOutfitRequest,
  GenerateOutfitResponse,
  ScheduledOutfit,
  PaginatedResponse,
} from "./types";

/**
 * Get paginated list of outfits
 */
export async function getOutfits(filters?: OutfitFilters): Promise<{
  outfits: Outfit[];
  pagination: PaginatedResponse<Outfit>["pagination"];
}> {
  const response = await http.get<PaginatedResponse<Outfit>>("/outfits", filters);

  // Handle both wrapped and unwrapped responses
  if (Array.isArray(response)) {
    return {
      outfits: response as unknown as Outfit[],
      pagination: {
        page: 1,
        limit: 20,
        total: (response as unknown as Outfit[]).length,
        totalPages: 1,
        hasMore: false,
      },
    };
  }

  return {
    outfits: response.data || [],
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
 * Get a single outfit by ID
 */
export async function getOutfit(id: string): Promise<Outfit> {
  return http.get<Outfit>(`/outfits/${id}`);
}

/**
 * Create a new outfit manually
 */
export async function createOutfit(data: CreateOutfitRequest): Promise<Outfit> {
  return http.post<Outfit>("/outfits", data);
}

/**
 * Update an existing outfit
 */
export async function updateOutfit(id: string, data: UpdateOutfitRequest): Promise<Outfit> {
  return http.put<Outfit>(`/outfits/${id}`, data);
}

/**
 * Delete an outfit
 */
export async function deleteOutfit(id: string): Promise<void> {
  await http.delete(`/outfits/${id}`);
}

/**
 * Toggle favorite status for an outfit
 */
export async function toggleFavorite(id: string): Promise<Outfit> {
  return http.post<Outfit>(`/outfits/${id}/favorite`);
}

/**
 * Rate an outfit
 */
export async function rateOutfit(id: string, rating: number): Promise<Outfit> {
  return http.post<Outfit>(`/outfits/${id}/rate`, { rating });
}

/**
 * AI-Powered Outfit Generation
 */
export async function generateOutfit(
  request: GenerateOutfitRequest,
): Promise<GenerateOutfitResponse> {
  return http.post<GenerateOutfitResponse>("/outfits/generate", request);
}

/**
 * Get a random outfit suggestion
 */
export async function randomizeOutfit(constraints?: {
  occasion?: string;
  season?: string;
  excludeRecentlyWorn?: boolean;
  recentDays?: number;
}): Promise<Outfit> {
  return http.post<Outfit>("/outfits/randomize", { constraints });
}

/**
 * Get outfits scheduled for a date range
 */
export async function getScheduledOutfits(
  startDate: string,
  endDate: string,
): Promise<ScheduledOutfit[]> {
  return http.get<ScheduledOutfit[]>("/outfits/scheduled", { startDate, endDate });
}

/**
 * Schedule an outfit for a specific date
 */
export async function scheduleOutfit(
  outfitId: string,
  date: string,
  occasion?: string,
  notes?: string,
): Promise<ScheduledOutfit> {
  return http.post<ScheduledOutfit>("/outfits/schedule", {
    outfitId,
    date,
    occasion,
    notes,
  });
}

/**
 * Remove a scheduled outfit
 */
export async function removeScheduledOutfit(scheduleId: string): Promise<void> {
  await http.delete(`/outfits/schedule/${scheduleId}`);
}

/**
 * Visualize an outfit on a mannequin using item IDs
 */
export async function visualizeOutfit(data: {
  itemIds: string[];
  mannequinGender?: string;
  mannequinBodyType?: string;
}): Promise<{ success: boolean; image?: string; error?: string }> {
  return http.post("/outfits/visualize-items", {
    item_ids: data.itemIds,
    mannequin_gender: data.mannequinGender || "male",
    mannequin_body_type: data.mannequinBodyType,
  });
}

/**
 * Record outfit outcome (wore/saved/rejected/tweaked)
 */
export async function recordOutcome(
  outfitId: string,
  outcome: "wore" | "saved" | "rejected" | "tweaked",
  notes?: string,
): Promise<{ outfit_id: string; outcome: string; duplicate?: boolean }> {
  return http.post(`/outfits/${outfitId}/outcome`, { outcome, notes });
}

export const outfitService = {
  getOutfits,
  getOutfit,
  createOutfit,
  updateOutfit,
  deleteOutfit,
  toggleFavorite,
  rateOutfit,
  generateOutfit,
  randomizeOutfit,
  getScheduledOutfits,
  scheduleOutfit,
  removeScheduledOutfit,
  visualizeOutfit,
  recordOutcome,
};

export default outfitService;
