/**
 * API Configuration for Mira Backend
 */

import { Platform } from "react-native";

// Determine the API base URL based on environment
const getApiBaseUrl = (): string => {
  // Check for environment variable (from .env or EAS build)
  const envUrl = process.env.EXPO_PUBLIC_API_URL;
  if (envUrl) {
    return envUrl;
  }

  // Default to Railway production backend
  const defaultUrl = "https://api.eura.style";
  return defaultUrl;
};

// Backend API base URL
export const API_BASE_URL = getApiBaseUrl();

// API request timeout in milliseconds.
//
// 120s, not 60s (board #488). A text turn with a photo now WAITS for the reasoning fork — the user
// gets one complete answer instead of a placeholder they have to prompt past — and that fork costs
// ~42s mean / ~50s max wall-clock today (measured, board #474/#490), with no head-start to hide it
// behind the way the voice path has. At 60s the slow tail landed on the ceiling and the user got a
// network error after a minute of waiting, which is strictly worse than a slow answer. Raise this
// back down as reasoner latency comes down (the Kimi-for-B probe is aimed at exactly that).
export const API_TIMEOUT = 120000;

// Default headers for API requests
export const DEFAULT_HEADERS = {
  "Content-Type": "application/json",
  Accept: "application/json",
  "ngrok-skip-browser-warning": "true", // Skip ngrok browser warning
};

// Storage keys for persisting auth tokens
export const STORAGE_KEYS = {
  ACCESS_TOKEN: "mira_access_token",
  REFRESH_TOKEN: "mira_refresh_token",
  USER: "mira_user",
} as const;
