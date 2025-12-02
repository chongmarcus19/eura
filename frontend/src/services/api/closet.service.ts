/**
 * =============================================================================
 * MIRA CLOSET API SERVICE
 * =============================================================================
 * 
 * Handles all closet/wardrobe-related API calls including:
 * - CRUD operations for clothing items
 * - Image upload and processing
 * - Filtering and searching items
 * - Favorites management
 * - Closet statistics
 * 
 * BACKEND ENDPOINTS REQUIRED:
 * - GET /api/closet/items - List all items (with pagination & filters)
 * - GET /api/closet/items/:id - Get single item details
 * - POST /api/closet/items - Add new item (with image upload)
 * - PUT /api/closet/items/:id - Update item details
 * - DELETE /api/closet/items/:id - Remove item from closet
 * - PUT /api/closet/items/:id/favorite - Toggle favorite status
 * - PUT /api/closet/items/:id/wear - Record item wear
 * - GET /api/closet/stats - Get closet statistics
 * - GET /api/closet/categories - Get available categories
 * - POST /api/images/upload - Upload and process image
 * - POST /api/images/analyze - AI analyze clothing image
 * 
 * =============================================================================
 */

import { apiClient, buildQueryString, createFormData } from './config';
import type {
  ApiResponse,
  PaginatedResponse,
  ClothingItem,
  ClothingItemFilters,
  CreateClothingItemRequest,
  UpdateClothingItemRequest,
  ClosetStats,
  AIClothingAttributes,
  ImageUploadResponse,
  ImageAnalysis,
  ClothingCategory,
} from '../../types/api.types';

// =============================================================================
// CLOTHING ITEM CRUD ENDPOINTS
// =============================================================================

/**
 * Get all clothing items with optional filters and pagination
 * 
 * GET /api/closet/items
 * 
 * Query Parameters:
 * - page: number (default: 1)
 * - limit: number (default: 20, max: 100)
 * - categories[]: ClothingCategory[] (e.g., categories[]=tops&categories[]=bottoms)
 * - colors[]: Color[]
 * - patterns[]: Pattern[]
 * - occasions[]: Occasion[]
 * - seasons[]: Season[]
 * - isFavorite: boolean
 * - tags[]: string[]
 * - search: string (searches name, brand, tags)
 * - sortBy: 'recent' | 'name' | 'color' | 'lastWorn' | 'wearCount' | 'recommended'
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
 *       "name": "Black Blazer",
 *       "category": "outerwear",
 *       "primaryColor": "Black",
 *       "imageUrl": "https://cdn.mira.app/items/...",
 *       "thumbnailUrl": "https://cdn.mira.app/items/.../thumb",
 *       "isFavorite": false,
 *       "wearCount": 12,
 *       "lastWornDate": "2024-11-10",
 *       "occasions": ["Work", "Formal"],
 *       "seasons": ["Fall", "Winter"],
 *       "createdAt": "2024-01-15T10:30:00Z"
 *     }
 *   ],
 *   "pagination": {
 *     "page": 1,
 *     "limit": 20,
 *     "total": 48,
 *     "totalPages": 3,
 *     "hasNext": true,
 *     "hasPrevious": false
 *   }
 * }
 */
export const getItems = async (
  filters?: ClothingItemFilters,
  page: number = 1,
  limit: number = 20
): Promise<PaginatedResponse<ClothingItem>> => {
  const queryParams = buildQueryString({
    ...filters,
    page,
    limit,
  });
  
  const response = await apiClient.get<PaginatedResponse<ClothingItem>>(
    `/closet/items${queryParams}`
  );
  return response.data;
};

/**
 * Get a single clothing item by ID
 * 
 * GET /api/closet/items/:id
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
 *     "name": "Black Blazer",
 *     "category": "outerwear",
 *     "subcategory": "blazers",
 *     "primaryColor": "Black",
 *     "secondaryColors": ["Gray"],
 *     "pattern": "Solid",
 *     "imageUrl": "https://cdn.mira.app/items/...",
 *     "thumbnailUrl": "https://cdn.mira.app/items/.../thumb",
 *     "brand": "Zara",
 *     "size": "M",
 *     "material": "Wool blend",
 *     "purchasePrice": 89.99,
 *     "purchaseDate": "2024-01-10",
 *     "occasions": ["Work", "Formal", "Date Night"],
 *     "seasons": ["Fall", "Winter", "Spring"],
 *     "tags": ["workwear", "essential", "versatile"],
 *     "isFavorite": true,
 *     "wearCount": 15,
 *     "lastWornDate": "2024-11-10",
 *     "aiAttributes": {
 *       "detectedColor": "Black",
 *       "detectedPattern": "Solid",
 *       "detectedCategory": "blazer",
 *       "styleScore": 85,
 *       "versatilityScore": 92,
 *       "formality": "Business Casual",
 *       "suggestedOccasions": ["Work", "Formal"],
 *       "suggestedSeasons": ["Fall", "Winter"],
 *       "confidence": 0.94
 *     },
 *     "createdAt": "2024-01-15T10:30:00Z",
 *     "updatedAt": "2024-11-10T18:45:00Z"
 *   }
 * }
 * 
 * Error Responses:
 * - 404: Item not found
 */
export const getItemById = async (id: string): Promise<ClothingItem> => {
  const response = await apiClient.get<ApiResponse<ClothingItem>>(`/closet/items/${id}`);
  return response.data.data;
};

/**
 * Add a new clothing item to closet
 * 
 * POST /api/closet/items
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * - Content-Type: multipart/form-data
 * 
 * Request Body (multipart/form-data):
 * - image: File (required) - The clothing item image
 * - name: string (required) - Item name
 * - category: ClothingCategory (required)
 * - primaryColor: Color (required)
 * - secondaryColors[]: Color[] (optional)
 * - pattern: Pattern (optional)
 * - brand: string (optional)
 * - size: string (optional)
 * - material: string (optional)
 * - purchasePrice: number (optional)
 * - purchaseDate: string (optional) - ISO date
 * - occasions[]: Occasion[] (optional)
 * - seasons[]: Season[] (optional)
 * - tags[]: string[] (optional)
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...ClothingItem },
 *   "message": "Item successfully added to closet"
 * }
 * 
 * Note: Backend should automatically:
 * 1. Process and optimize the image
 * 2. Generate thumbnail
 * 3. Remove background (optional)
 * 4. Run AI analysis to suggest attributes
 */
export const createItem = async (
  data: CreateClothingItemRequest
): Promise<ClothingItem> => {
  const { image, ...itemData } = data;
  
  let formData: FormData;
  
  if (image instanceof File) {
    formData = createFormData(itemData, 'image', image);
  } else {
    // Base64 image
    formData = createFormData({ ...itemData, imageBase64: image });
  }
  
  const response = await apiClient.post<ApiResponse<ClothingItem>>(
    '/closet/items',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
    }
  );
  
  return response.data.data;
};

/**
 * Update an existing clothing item
 * 
 * PUT /api/closet/items/:id
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body (JSON, partial update supported):
 * {
 *   "name": "Updated Black Blazer",
 *   "primaryColor": "Navy",
 *   "occasions": ["Work", "Formal", "Casual"],
 *   "isFavorite": true
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...ClothingItem }
 * }
 */
export const updateItem = async (
  id: string,
  data: UpdateClothingItemRequest
): Promise<ClothingItem> => {
  const response = await apiClient.put<ApiResponse<ClothingItem>>(
    `/closet/items/${id}`,
    data
  );
  return response.data.data;
};

/**
 * Delete a clothing item from closet
 * 
 * DELETE /api/closet/items/:id
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Item successfully removed from closet"
 * }
 * 
 * Note: Backend should also remove the item from any outfits
 */
export const deleteItem = async (id: string): Promise<void> => {
  await apiClient.delete(`/closet/items/${id}`);
};

// =============================================================================
// ITEM ACTIONS
// =============================================================================

/**
 * Toggle favorite status of an item
 * 
 * PUT /api/closet/items/:id/favorite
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
export const toggleFavorite = async (
  id: string,
  isFavorite: boolean
): Promise<{ id: string; isFavorite: boolean }> => {
  const response = await apiClient.put<ApiResponse<{ id: string; isFavorite: boolean }>>(
    `/closet/items/${id}/favorite`,
    { isFavorite }
  );
  return response.data.data;
};

/**
 * Record that an item was worn
 * 
 * PUT /api/closet/items/:id/wear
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
 *     "wearCount": 16,
 *     "lastWornDate": "2024-11-15"
 *   }
 * }
 */
export const recordWear = async (
  id: string,
  date?: string
): Promise<{ id: string; wearCount: number; lastWornDate: string }> => {
  const response = await apiClient.put<
    ApiResponse<{ id: string; wearCount: number; lastWornDate: string }>
  >(`/closet/items/${id}/wear`, { date });
  return response.data.data;
};

/**
 * Batch toggle favorites for multiple items
 * 
 * PUT /api/closet/items/batch/favorite
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "itemIds": ["uuid1", "uuid2", "uuid3"],
 *   "isFavorite": true
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "updated": 3
 *   }
 * }
 */
export const batchToggleFavorite = async (
  itemIds: string[],
  isFavorite: boolean
): Promise<{ updated: number }> => {
  const response = await apiClient.put<ApiResponse<{ updated: number }>>(
    '/closet/items/batch/favorite',
    { itemIds, isFavorite }
  );
  return response.data.data;
};

/**
 * Batch delete multiple items
 * 
 * DELETE /api/closet/items/batch
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "itemIds": ["uuid1", "uuid2", "uuid3"]
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "deleted": 3
 *   }
 * }
 */
export const batchDeleteItems = async (itemIds: string[]): Promise<{ deleted: number }> => {
  const response = await apiClient.delete<ApiResponse<{ deleted: number }>>(
    '/closet/items/batch',
    { data: { itemIds } }
  );
  return response.data.data;
};

// =============================================================================
// STATISTICS & METADATA
// =============================================================================

/**
 * Get closet statistics
 * 
 * GET /api/closet/stats
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "totalItems": 48,
 *     "itemsByCategory": {
 *       "tops": 15,
 *       "bottoms": 10,
 *       "dresses": 8,
 *       "outerwear": 5,
 *       "shoes": 6,
 *       "accessories": 4
 *     },
 *     "itemsByColor": {
 *       "Black": 12,
 *       "White": 8,
 *       "Blue": 7,
 *       ...
 *     },
 *     "favoriteCount": 12,
 *     "mostWornItems": [ ...ClothingItem[] ],
 *     "leastWornItems": [ ...ClothingItem[] ],
 *     "recentlyAdded": [ ...ClothingItem[] ]
 *   }
 * }
 */
export const getClosetStats = async (): Promise<ClosetStats> => {
  const response = await apiClient.get<ApiResponse<ClosetStats>>('/closet/stats');
  return response.data.data;
};

/**
 * Get available categories with item counts
 * 
 * GET /api/closet/categories
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": [
 *     { "category": "tops", "count": 15 },
 *     { "category": "bottoms", "count": 10 },
 *     { "category": "dresses", "count": 8 },
 *     { "category": "outerwear", "count": 5 },
 *     { "category": "shoes", "count": 6 },
 *     { "category": "accessories", "count": 4 }
 *   ]
 * }
 */
export const getCategories = async (): Promise<
  Array<{ category: ClothingCategory; count: number }>
> => {
  const response = await apiClient.get<
    ApiResponse<Array<{ category: ClothingCategory; count: number }>>
  >('/closet/categories');
  return response.data.data;
};

/**
 * Get recent items (for quick add in outfit builder)
 * 
 * GET /api/closet/items/recent
 * 
 * Query Parameters:
 * - limit: number (default: 8)
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": [ ...ClothingItem[] ]
 * }
 */
export const getRecentItems = async (limit: number = 8): Promise<ClothingItem[]> => {
  const response = await apiClient.get<ApiResponse<ClothingItem[]>>(
    `/closet/items/recent?limit=${limit}`
  );
  return response.data.data;
};

/**
 * Get favorite items
 * 
 * GET /api/closet/items/favorites
 * 
 * Query Parameters:
 * - page: number
 * - limit: number
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": [ ...ClothingItem[] ],
 *   "pagination": { ... }
 * }
 */
export const getFavoriteItems = async (
  page: number = 1,
  limit: number = 20
): Promise<PaginatedResponse<ClothingItem>> => {
  const response = await apiClient.get<PaginatedResponse<ClothingItem>>(
    `/closet/items/favorites?page=${page}&limit=${limit}`
  );
  return response.data;
};

// =============================================================================
// IMAGE PROCESSING
// =============================================================================

/**
 * Upload and process clothing image
 * 
 * POST /api/images/upload
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * - Content-Type: multipart/form-data
 * 
 * Request Body (multipart/form-data):
 * - image: File
 * - type: 'clothing' | 'outfit' | 'avatar'
 * - removeBackground: boolean (optional, default: true for clothing)
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "imageUrl": "https://cdn.mira.app/images/...",
 *     "thumbnailUrl": "https://cdn.mira.app/images/.../thumb",
 *     "analysis": {
 *       "category": "tops",
 *       "color": "Blue",
 *       "pattern": "Solid",
 *       "confidence": 0.92,
 *       "attributes": {
 *         "neckline": "crew",
 *         "sleeve": "short"
 *       }
 *     }
 *   }
 * }
 * 
 * Backend Processing:
 * 1. Validate image (format, size)
 * 2. Optimize/compress image
 * 3. Generate thumbnail
 * 4. Remove background (if enabled)
 * 5. Run AI analysis (optional, for clothing type)
 * 6. Upload to CDN
 */
export const uploadImage = async (
  file: File,
  type: 'clothing' | 'outfit' | 'avatar' = 'clothing',
  removeBackground: boolean = true
): Promise<ImageUploadResponse> => {
  const formData = new FormData();
  formData.append('image', file);
  formData.append('type', type);
  formData.append('removeBackground', String(removeBackground));
  
  const response = await apiClient.post<ApiResponse<ImageUploadResponse>>(
    '/images/upload',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
    }
  );
  
  return response.data.data;
};

/**
 * Analyze clothing image with AI
 * 
 * POST /api/images/analyze
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "imageUrl": "https://cdn.mira.app/images/..."
 * }
 * 
 * OR
 * 
 * Request Body (multipart/form-data):
 * - image: File
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "category": "tops",
 *     "color": "Blue",
 *     "pattern": "Stripes",
 *     "confidence": 0.89,
 *     "attributes": {
 *       "neckline": "v-neck",
 *       "sleeve": "long",
 *       "fit": "relaxed",
 *       "material_guess": "cotton"
 *     }
 *   }
 * }
 */
export const analyzeImage = async (
  imageOrUrl: File | string
): Promise<ImageAnalysis> => {
  let response;
  
  if (imageOrUrl instanceof File) {
    const formData = new FormData();
    formData.append('image', imageOrUrl);
    response = await apiClient.post<ApiResponse<ImageAnalysis>>(
      '/images/analyze',
      formData,
      {
        headers: { 'Content-Type': 'multipart/form-data' },
      }
    );
  } else {
    response = await apiClient.post<ApiResponse<ImageAnalysis>>(
      '/images/analyze',
      { imageUrl: imageOrUrl }
    );
  }
  
  return response.data.data;
};

/**
 * Get AI-suggested attributes for an item
 * 
 * GET /api/closet/items/:id/ai-suggestions
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "detectedColor": "Navy Blue",
 *     "detectedPattern": "Solid",
 *     "detectedCategory": "blazer",
 *     "styleScore": 85,
 *     "versatilityScore": 90,
 *     "formality": "Business Casual",
 *     "suggestedOccasions": ["Work", "Formal", "Date Night"],
 *     "suggestedSeasons": ["Fall", "Winter", "Spring"],
 *     "confidence": 0.91
 *   }
 * }
 */
export const getAISuggestions = async (itemId: string): Promise<AIClothingAttributes> => {
  const response = await apiClient.get<ApiResponse<AIClothingAttributes>>(
    `/closet/items/${itemId}/ai-suggestions`
  );
  return response.data.data;
};

// =============================================================================
// CLOSET SERVICE OBJECT
// =============================================================================

export const ClosetService = {
  // CRUD
  getItems,
  getItemById,
  createItem,
  updateItem,
  deleteItem,
  
  // Actions
  toggleFavorite,
  recordWear,
  batchToggleFavorite,
  batchDeleteItems,
  
  // Statistics & Metadata
  getClosetStats,
  getCategories,
  getRecentItems,
  getFavoriteItems,
  
  // Image Processing
  uploadImage,
  analyzeImage,
  getAISuggestions,
};

export default ClosetService;
