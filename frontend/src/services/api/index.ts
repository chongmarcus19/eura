/**
 * API Services Index
 * Export all API services and types
 */

// Config
export { API_BASE_URL, API_TIMEOUT, STORAGE_KEYS } from "./config";

// HTTP Client
export {
  http,
  ApiError,
  isAuthenticated,
  getAccessToken,
  clearTokens,
  setTokens,
  initializeTokens,
} from "./client";

// Types
export * from "./types";

// Services
export { authService, default as auth } from "./auth.service";
export { closetService, default as closet } from "./closet.service";
export { outfitService, default as outfit } from "./outfit.service";
export * as pinterestService from "./pinterest.service";
export { onboardingService } from "./onboarding.service";
export { martService, default as mart } from "./mart.service";
export { martAnalyticsService } from "./mart-analytics.service";
export { outfitTrackingService, trackOutfitSaved, trackOutfitWear } from "./tracking.service";
export { photoGradingService } from "./photoGrading.service";
export { conversationService } from "./conversation.service";

// Mart Types
export * from "./mart.types";

// Convenience object for all services
export const api = {
  auth: require("./auth.service").authService,
  closet: require("./closet.service").closetService,
  outfit: require("./outfit.service").outfitService,
  pinterest: require("./pinterest.service"),
  mart: require("./mart.service").martService,
};

export default api;
