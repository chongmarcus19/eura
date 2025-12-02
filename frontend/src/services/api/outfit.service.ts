/**
 * =============================================================================
 * MIRA OUTFIT API SERVICE
 * =============================================================================
 * 
 * Handles all outfit-related API calls including:
 * - CRUD operations for outfits
 * - AI outfit generation
 * - Outfit scheduling
 * - Calendar management
 * - Saved outfits management
 * 
 * BACKEND ENDPOINTS REQUIRED:
 * - GET /api/outfits - List all outfits (with pagination & filters)
 * - GET /api/outfits/:id - Get single outfit details
 * - POST /api/outfits - Create new outfit
 * - PUT /api/outfits/:id - Update outfit
 * - DELETE /api/outfits/:id - Delete outfit
 * - POST /api/outfits/generate - AI generate outfit
 * - POST /api/outfits/random - Generate random outfit
 * - POST /api/outfits/:id/schedule - Schedule outfit
 * - DELETE /api/outfits/:id/schedule/:scheduleId - Remove schedule
 * - GET /api/outfits/calendar - Get calendar view
 * - PUT /api/outfits/:id/wear - Record outfit wear
 * 
 * =============================================================================
 */

import { apiClient, buildQueryString } from './config';
import type {
  ApiResponse,
  PaginatedResponse,
  Outfit,
  OutfitFilters,
  CreateOutfitRequest,
  UpdateOutfitRequest,
  ScheduleOutfitRequest,
  GenerateOutfitRequest,
  GenerateOutfitResponse,
  OutfitCalendar,
  ScheduledOutfit,
  ClothingItem,
} from '../../types/api.types';

// =============================================================================
// OUTFIT CRUD ENDPOINTS
// =============================================================================

/**
 * Get all outfits with optional filters and pagination
 * 
 * GET /api/outfits
 * 
 * Query Parameters:
 * - page: number (default: 1)
 * - limit: number (default: 20)
 * - occasions[]: Occasion[]
 * - seasons[]: Season[]
 * - isFavorite: boolean
 * - createdBy: 'user' | 'ai' | 'all'
 * - search: string (searches name, description, tags)
 * - sortBy: 'recent' | 'name' | 'lastWorn' | 'wearCount'
 * - sortOrder: 'asc' | 'desc'
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": [
 *     {
 *       "id": "uuid",
 *       "userId": "uuid",
 *       "name": "Office Chic",
 *       "description": "Professional yet stylish",
 *       "items": [
 *         {
 *           "clothingItemId": "uuid",
 *           "clothingItem": { ...ClothingItem },
 *           "position": 1
 *         }
 *       ],
 *       "occasions": ["Work"],
 *       "seasons": ["Fall", "Winter"],
 *       "tags": ["professional", "stylish"],
 *       "scheduledDates": [],
 *       "isFavorite": true,
 *       "wearCount": 8,
 *       "lastWornDate": "2024-11-10",
 *       "createdBy": "user",
 *       "createdAt": "2024-10-01T10:30:00Z"
 *     }
 *   ],
 *   "pagination": { ... }
 * }
 */
export const getOutfits = async (
  filters?: OutfitFilters,
  page: number = 1,
  limit: number = 20
): Promise<PaginatedResponse<Outfit>> => {
  const queryParams = buildQueryString({
    ...filters,
    page,
    limit,
  });
  
  const response = await apiClient.get<PaginatedResponse<Outfit>>(
    `/outfits${queryParams}`
  );
  return response.data;
};

/**
 * Get a single outfit by ID
 * 
 * GET /api/outfits/:id
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "uuid",
 *     "userId": "uuid",
 *     "name": "Office Chic",
 *     "description": "Professional yet stylish work outfit",
 *     "items": [
 *       {
 *         "clothingItemId": "uuid",
 *         "clothingItem": {
 *           "id": "uuid",
 *           "name": "White Button-Up",
 *           "category": "tops",
 *           "imageUrl": "https://...",
 *           "thumbnailUrl": "https://..."
 *         },
 *         "position": 1,
 *         "notes": "Tuck into pants"
 *       },
 *       {
 *         "clothingItemId": "uuid",
 *         "clothingItem": {
 *           "id": "uuid",
 *           "name": "Navy Trousers",
 *           "category": "bottoms",
 *           ...
 *         },
 *         "position": 2
 *       },
 *       {
 *         "clothingItemId": "uuid",
 *         "clothingItem": {
 *           "id": "uuid",
 *           "name": "Black Blazer",
 *           "category": "outerwear",
 *           ...
 *         },
 *         "position": 3
 *       }
 *     ],
 *     "occasions": ["Work", "Formal"],
 *     "seasons": ["Fall", "Winter", "Spring"],
 *     "tags": ["professional", "versatile"],
 *     "scheduledDates": [
 *       {
 *         "id": "uuid",
 *         "outfitId": "uuid",
 *         "date": "2024-11-20",
 *         "timeOfDay": "morning",
 *         "notes": "Important meeting",
 *         "reminder": true,
 *         "createdAt": "2024-11-15T10:00:00Z"
 *       }
 *     ],
 *     "aiSuggestion": {
 *       "reason": "This combination creates a polished professional look",
 *       "styleScore": 88,
 *       "colorHarmony": 92,
 *       "occasionMatch": "Work"
 *     },
 *     "isFavorite": true,
 *     "wearCount": 8,
 *     "lastWornDate": "2024-11-10",
 *     "createdBy": "user",
 *     "createdAt": "2024-10-01T10:30:00Z",
 *     "updatedAt": "2024-11-15T14:22:00Z"
 *   }
 * }
 */
export const getOutfitById = async (id: string): Promise<Outfit> => {
  const response = await apiClient.get<ApiResponse<Outfit>>(`/outfits/${id}`);
  return response.data.data;
};

/**
 * Create a new outfit
 * 
 * POST /api/outfits
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "name": "Weekend Brunch",
 *   "description": "Casual and comfortable",
 *   "itemIds": ["uuid1", "uuid2", "uuid3"],
 *   "occasions": ["Casual", "Brunch"],
 *   "seasons": ["Spring", "Summer"],
 *   "tags": ["casual", "weekend"],
 *   "scheduledDate": "2024-11-16" // Optional: immediately schedule
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...Outfit },
 *   "message": "Outfit created successfully"
 * }
 */
export const createOutfit = async (data: CreateOutfitRequest): Promise<Outfit> => {
  const response = await apiClient.post<ApiResponse<Outfit>>('/outfits', data);
  return response.data.data;
};

/**
 * Update an existing outfit
 * 
 * PUT /api/outfits/:id
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body (partial update supported):
 * {
 *   "name": "Updated Weekend Brunch",
 *   "itemIds": ["uuid1", "uuid2", "uuid3", "uuid4"],
 *   "isFavorite": true
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...Outfit }
 * }
 */
export const updateOutfit = async (
  id: string,
  data: UpdateOutfitRequest
): Promise<Outfit> => {
  const response = await apiClient.put<ApiResponse<Outfit>>(`/outfits/${id}`, data);
  return response.data.data;
};

/**
 * Delete an outfit
 * 
 * DELETE /api/outfits/:id
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Outfit deleted successfully"
 * }
 */
export const deleteOutfit = async (id: string): Promise<void> => {
  await apiClient.delete(`/outfits/${id}`);
};

// =============================================================================
// AI OUTFIT GENERATION
// =============================================================================

/**
 * Generate outfit using AI
 * 
 * POST /api/outfits/generate
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "occasion": "Work",           // Optional
 *   "season": "Fall",             // Optional
 *   "style": "Minimalist",        // Optional
 *   "colors": ["Black", "White"], // Optional: preferred colors
 *   "includeItemIds": ["uuid1"],  // Optional: items that must be included
 *   "excludeItemIds": ["uuid2"],  // Optional: items to exclude
 *   "randomize": false            // Optional: for random generation
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "outfit": {
 *       "id": "temp-uuid", // Temporary ID until saved
 *       "name": "AI Generated - Work Outfit",
 *       "items": [ ...OutfitItem[] ],
 *       "occasions": ["Work"],
 *       "seasons": ["Fall"],
 *       "aiSuggestion": {
 *         "reason": "This outfit combines your professional blazer with comfortable yet polished pieces, perfect for the office.",
 *         "styleScore": 91,
 *         "colorHarmony": 88,
 *         "weatherSuitability": 85,
 *         "occasionMatch": "Work",
 *         "alternatives": ["alt-item-uuid-1", "alt-item-uuid-2"]
 *       },
 *       "createdBy": "ai"
 *     },
 *     "explanation": "I selected this combination because...",
 *     "confidence": 0.89,
 *     "alternatives": [ ...Outfit[] ] // Up to 3 alternative outfits
 *   }
 * }
 * 
 * Backend AI Logic Should Consider:
 * 1. User's style preferences from profile
 * 2. Color harmony and compatibility
 * 3. Occasion appropriateness
 * 4. Season/weather suitability
 * 5. Items not worn recently (variety)
 * 6. User's favorite items
 */
export const generateOutfit = async (
  request: GenerateOutfitRequest
): Promise<GenerateOutfitResponse> => {
  const response = await apiClient.post<ApiResponse<GenerateOutfitResponse>>(
    '/outfits/generate',
    request
  );
  return response.data.data;
};

/**
 * Generate random outfit
 * 
 * POST /api/outfits/random
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body (optional):
 * {
 *   "excludeItemIds": ["uuid1"],  // Items to exclude
 *   "includeCategories": ["tops", "bottoms", "outerwear"] // Categories to include
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "outfit": { ...Outfit },
 *     "explanation": "Here's a random combination from your closet!",
 *     "confidence": 0.75,
 *     "alternatives": []
 *   }
 * }
 */
export const generateRandomOutfit = async (
  excludeItemIds?: string[],
  includeCategories?: string[]
): Promise<GenerateOutfitResponse> => {
  const response = await apiClient.post<ApiResponse<GenerateOutfitResponse>>(
    '/outfits/random',
    { excludeItemIds, includeCategories }
  );
  return response.data.data;
};

/**
 * Get AI suggestions for improving an outfit
 * 
 * POST /api/outfits/:id/suggestions
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "suggestions": [
 *       {
 *         "type": "add",
 *         "message": "Consider adding a statement necklace",
 *         "suggestedItem": { ...ClothingItem }
 *       },
 *       {
 *         "type": "replace",
 *         "message": "Try swapping the sneakers for loafers",
 *         "currentItemId": "uuid",
 *         "suggestedItem": { ...ClothingItem }
 *       }
 *     ]
 *   }
 * }
 */
export const getOutfitSuggestions = async (
  outfitId: string
): Promise<{
  suggestions: Array<{
    type: 'add' | 'replace' | 'remove';
    message: string;
    currentItemId?: string;
    suggestedItem?: ClothingItem;
  }>;
}> => {
  const response = await apiClient.post<ApiResponse<{
    suggestions: Array<{
      type: 'add' | 'replace' | 'remove';
      message: string;
      currentItemId?: string;
      suggestedItem?: ClothingItem;
    }>;
  }>>(`/outfits/${outfitId}/suggestions`);
  return response.data.data;
};

// =============================================================================
// SCHEDULING
// =============================================================================

/**
 * Schedule an outfit for a specific date
 * 
 * POST /api/outfits/:id/schedule
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "date": "2024-11-20",           // ISO date string
 *   "timeOfDay": "morning",         // Optional
 *   "notes": "Important meeting",   // Optional
 *   "reminder": true                // Optional: send reminder notification
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "schedule-uuid",
 *     "outfitId": "outfit-uuid",
 *     "date": "2024-11-20",
 *     "timeOfDay": "morning",
 *     "notes": "Important meeting",
 *     "reminder": true,
 *     "createdAt": "2024-11-15T10:00:00Z"
 *   },
 *   "message": "Outfit scheduled for November 20, 2024"
 * }
 */
export const scheduleOutfit = async (
  outfitId: string,
  schedule: ScheduleOutfitRequest
): Promise<ScheduledOutfit> => {
  const response = await apiClient.post<ApiResponse<ScheduledOutfit>>(
    `/outfits/${outfitId}/schedule`,
    schedule
  );
  return response.data.data;
};

/**
 * Remove a scheduled outfit
 * 
 * DELETE /api/outfits/:outfitId/schedule/:scheduleId
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Schedule removed"
 * }
 */
export const removeSchedule = async (
  outfitId: string,
  scheduleId: string
): Promise<void> => {
  await apiClient.delete(`/outfits/${outfitId}/schedule/${scheduleId}`);
};

/**
 * Update a scheduled outfit
 * 
 * PUT /api/outfits/:outfitId/schedule/:scheduleId
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body (partial update):
 * {
 *   "date": "2024-11-21",
 *   "notes": "Changed to Tuesday meeting"
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...ScheduledOutfit }
 * }
 */
export const updateSchedule = async (
  outfitId: string,
  scheduleId: string,
  data: Partial<ScheduleOutfitRequest>
): Promise<ScheduledOutfit> => {
  const response = await apiClient.put<ApiResponse<ScheduledOutfit>>(
    `/outfits/${outfitId}/schedule/${scheduleId}`,
    data
  );
  return response.data.data;
};

// =============================================================================
// CALENDAR
// =============================================================================

/**
 * Get calendar view of scheduled outfits
 * 
 * GET /api/outfits/calendar
 * 
 * Query Parameters:
 * - month: string (YYYY-MM format)
 * - startDate: string (ISO date, for range queries)
 * - endDate: string (ISO date, for range queries)
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "month": "2024-11",
 *     "scheduledOutfits": [
 *       {
 *         "date": "2024-11-15",
 *         "outfits": [
 *           {
 *             "id": "uuid",
 *             "name": "Office Chic",
 *             "items": [ ...OutfitItem[] ],
 *             "scheduledDates": [ ...ScheduledOutfit[] ]
 *           }
 *         ]
 *       },
 *       {
 *         "date": "2024-11-16",
 *         "outfits": [ ... ]
 *       }
 *     ]
 *   }
 * }
 */
export const getOutfitCalendar = async (month: string): Promise<OutfitCalendar> => {
  const response = await apiClient.get<ApiResponse<OutfitCalendar>>(
    `/outfits/calendar?month=${month}`
  );
  return response.data.data;
};

/**
 * Get outfits scheduled for a specific date
 * 
 * GET /api/outfits/calendar/:date
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": [
 *     {
 *       "outfit": { ...Outfit },
 *       "schedule": { ...ScheduledOutfit }
 *     }
 *   ]
 * }
 */
export const getOutfitsForDate = async (
  date: string
): Promise<Array<{ outfit: Outfit; schedule: ScheduledOutfit }>> => {
  const response = await apiClient.get<
    ApiResponse<Array<{ outfit: Outfit; schedule: ScheduledOutfit }>>
  >(`/outfits/calendar/${date}`);
  return response.data.data;
};

// =============================================================================
// OUTFIT ACTIONS
// =============================================================================

/**
 * Toggle favorite status of an outfit
 * 
 * PUT /api/outfits/:id/favorite
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "isFavorite": true
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "uuid",
 *     "isFavorite": true
 *   }
 * }
 */
export const toggleOutfitFavorite = async (
  id: string,
  isFavorite: boolean
): Promise<{ id: string; isFavorite: boolean }> => {
  const response = await apiClient.put<ApiResponse<{ id: string; isFavorite: boolean }>>(
    `/outfits/${id}/favorite`,
    { isFavorite }
  );
  return response.data.data;
};

/**
 * Record that an outfit was worn
 * 
 * PUT /api/outfits/:id/wear
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body (optional):
 * {
 *   "date": "2024-11-15" // ISO date, defaults to today
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "uuid",
 *     "wearCount": 9,
 *     "lastWornDate": "2024-11-15"
 *   }
 * }
 * 
 * Note: Backend should also update wearCount for each item in the outfit
 */
export const recordOutfitWear = async (
  id: string,
  date?: string
): Promise<{ id: string; wearCount: number; lastWornDate: string }> => {
  const response = await apiClient.put<
    ApiResponse<{ id: string; wearCount: number; lastWornDate: string }>
  >(`/outfits/${id}/wear`, { date });
  return response.data.data;
};

/**
 * Get saved/favorite outfits
 * 
 * GET /api/outfits/favorites
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": [ ...Outfit[] ],
 *   "pagination": { ... }
 * }
 */
export const getFavoriteOutfits = async (
  page: number = 1,
  limit: number = 20
): Promise<PaginatedResponse<Outfit>> => {
  const response = await apiClient.get<PaginatedResponse<Outfit>>(
    `/outfits/favorites?page=${page}&limit=${limit}`
  );
  return response.data;
};

/**
 * Save AI-generated outfit to user's collection
 * 
 * POST /api/outfits/save-generated
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "outfit": { ...Outfit }, // Generated outfit object
 *   "name": "My Custom Name" // Optional: override the name
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...Outfit }, // Saved outfit with permanent ID
 *   "message": "Outfit saved to your collection"
 * }
 */
export const saveGeneratedOutfit = async (
  outfit: Outfit,
  name?: string
): Promise<Outfit> => {
  const response = await apiClient.post<ApiResponse<Outfit>>(
    '/outfits/save-generated',
    { outfit, name }
  );
  return response.data.data;
};

// =============================================================================
// OUTFIT SERVICE OBJECT
// =============================================================================

export const OutfitService = {
  // CRUD
  getOutfits,
  getOutfitById,
  createOutfit,
  updateOutfit,
  deleteOutfit,
  
  // AI Generation
  generateOutfit,
  generateRandomOutfit,
  getOutfitSuggestions,
  
  // Scheduling
  scheduleOutfit,
  removeSchedule,
  updateSchedule,
  
  // Calendar
  getOutfitCalendar,
  getOutfitsForDate,
  
  // Actions
  toggleOutfitFavorite,
  recordOutfitWear,
  getFavoriteOutfits,
  saveGeneratedOutfit,
};

export default OutfitService;
