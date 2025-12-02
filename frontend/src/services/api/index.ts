/**
 * =============================================================================
 * MIRA API SERVICES - INDEX
 * =============================================================================
 * 
 * Central export for all API services
 * 
 * Usage:
 * import { AuthService, ClosetService, OutfitService, ConversationService } from '@/services/api';
 * 
 * OR
 * 
 * import { apiClient, isAuthenticated, logout } from '@/services/api';
 * 
 * =============================================================================
 */

// API Configuration and Client
export {
  apiClient,
  API_CONFIG,
  TokenStorage,
  isAuthenticated,
  logout,
  setAuthTokens,
  createFormData,
  buildQueryString,
} from './config';

// Authentication Service
export { AuthService } from './auth.service';
export {
  register,
  login,
  logout as logoutUser,
  forgotPassword,
  resetPassword,
  getProfile,
  updateProfile,
  updatePreferences,
  getPreferences,
  completeOnboarding,
  deleteAccount,
  checkEmailAvailability,
} from './auth.service';

// Closet Service
export { ClosetService } from './closet.service';
export {
  getItems,
  getItemById,
  createItem,
  updateItem,
  deleteItem,
  toggleFavorite,
  recordWear,
  batchToggleFavorite,
  batchDeleteItems,
  getClosetStats,
  getCategories,
  getRecentItems,
  getFavoriteItems,
  uploadImage,
  analyzeImage,
  getAISuggestions,
} from './closet.service';

// Outfit Service
export { OutfitService } from './outfit.service';
export {
  getOutfits,
  getOutfitById,
  createOutfit,
  updateOutfit,
  deleteOutfit,
  generateOutfit,
  generateRandomOutfit,
  getOutfitSuggestions,
  scheduleOutfit,
  removeSchedule,
  updateSchedule,
  getOutfitCalendar,
  getOutfitsForDate,
  toggleOutfitFavorite,
  recordOutfitWear,
  getFavoriteOutfits,
  saveGeneratedOutfit,
} from './outfit.service';

// Conversation Service
export { ConversationService } from './conversation.service';
export {
  startConversation,
  getConversation,
  sendMessage,
  endConversation,
  getConversations,
  deleteConversation,
  transcribeAudio,
  synthesizeVoice,
  analyzeCameraFrame,
  getQuickAdvice,
  getWeatherRecommendation,
  getDailySuggestion,
} from './conversation.service';
