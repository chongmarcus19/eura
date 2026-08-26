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
  /** What gets sent to the weather API — coordinates from the picker. */
  location: string | null;
  /** What the user sees, e.g. "Brooklyn, New York, United States". */
  label: string | null;
}

export interface CitySearchResult {
  label: string;
  /** "lat,lon" — stored verbatim, so the choice can never be re-interpreted. */
  query: string;
  country_code: string;
}

/** The user's stored location. Both fields are null when they have not set one. */
export async function getWeatherLocation(): Promise<WeatherLocation> {
  return http.get<WeatherLocation>("/profile/weather-location");
}

/**
 * Cities matching `q`, best first. The user picks one rather than typing a place
 * name, because a typed name stays ambiguous forever — roughly thirty US towns
 * are called Springfield — while a picked one resolves to coordinates once.
 */
export async function searchWeatherLocations(q: string): Promise<CitySearchResult[]> {
  const result = await http.get<{ results: CitySearchResult[] }>(
    "/profile/weather-location/search",
    { q },
  );
  return result?.results ?? [];
}

/**
 * Store a picked city, or clear it by passing nulls. Persists until edited.
 */
export async function updateWeatherLocation(
  location: string | null,
  label?: string | null,
): Promise<WeatherLocation> {
  return http.put<WeatherLocation>("/profile/weather-location", { location, label });
}
