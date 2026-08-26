import { http } from "./client";

export interface StyleSummary {
  pinterestPins: number;
  pinterestConfidence: number;
  savedOutfits: number;
  closetItems: number;
  likedOutfits: number;
  stylePreferences: string[];
  colorPreferences: string[];
  summary: string;
}

export interface UserStats {
  totalItems: number;
  totalOutfits: number;
  favoriteItems: number;
}

/**
 * Get comprehensive style summary combining all data sources
 */
export const getStyleSummary = async (): Promise<StyleSummary> => {
  return await http.get<StyleSummary>("/user/style-summary");
};

/**
 * Get user statistics (items, outfits, favorites)
 */
export const getUserStats = async (): Promise<UserStats> => {
  return await http.get<UserStats>("/user/stats");
};

// --- weather location -------------------------------------------------------
//
// The city or zip Eura uses to resolve weather. Replaces GPS: expo-location was
// removed in audit F2 because it injected two boilerplate "Always" purpose
// strings for a permission the app never actually requested. A typed place needs
// no permission prompt, never goes stale, and Tomorrow.io accepts a city name or
// postal code directly — so the backend passes it straight through.

export interface WeatherLocation {
  location: string | null;
}

/** The user's stored city or zip. `location` is null when they have not set one. */
export async function getWeatherLocation(): Promise<WeatherLocation> {
  return http.get<WeatherLocation>("/profile/weather-location");
}

/**
 * Set the user's weather location, or clear it by passing null or an empty
 * string. Persists until they edit it again.
 */
export async function updateWeatherLocation(location: string | null): Promise<WeatherLocation> {
  return http.put<WeatherLocation>("/profile/weather-location", { location });
}
