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
// The city Eura uses to resolve weather. Replaces GPS: expo-location was removed
// in audit F2 because it injected two boilerplate "Always" purpose strings for a
// permission the app never actually requested. A chosen city needs no permission
// prompt and never goes stale.
//
// The user PICKS from a searchable list rather than typing, so what is stored is
// the chosen city's coordinates — a typed name stays ambiguous forever, and
// roughly thirty US towns are called Springfield. Postal codes are not supported:
// the city index carries no postal data.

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

// --- weather glance ---------------------------------------------------------
//
// The ONLY place weather reaches the app. Everywhere else Eura resolves it
// server-side and coaches with it silently (backend/controller/ambient_context.py);
// this endpoint exists purely so the live screen can show a glyph saying she
// already knows.
//
// The route never fails loudly: it answers 200 with nulls when the user has no
// location, when Tomorrow.io is unavailable, or when the key is unset. `season`
// is the one field that is always populated — it is a pure month + hemisphere
// function with nothing upstream of it — which is what makes the chip degrade to
// a seasonal glyph instead of disappearing.

export interface WeatherGlance {
  /** False when the user never picked a city. Weather fields are null then. */
  hasLocation: boolean;
  /** The city label, e.g. "Brooklyn, New York, United States". */
  label: string | null;
  /** Tomorrow.io weather code — see components/live/weatherIcon.ts. */
  weatherCode: number | null;
  description: string | null;
  temperatureF: number | null;
  /** What Eura coaches on. The chip shows temperatureF; see weatherIcon.ts. */
  feelsLikeF: number | null;
  /** "late_summer", "winter", … Always present. */
  season: string | null;
}

/** Current conditions for the user's stored city, plus the calendar season. */
export async function getWeatherGlance(): Promise<WeatherGlance> {
  return http.get<WeatherGlance>("/profile/weather");
}
