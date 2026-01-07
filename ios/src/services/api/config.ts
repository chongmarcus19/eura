/**
 * API Configuration for Mira Backend
 */

import { Platform } from 'react-native';

// Determine the API base URL based on environment
const getApiBaseUrl = (): string => {
  // Check for environment variable (from .env or EAS build)
  const envUrl = process.env.EXPO_PUBLIC_API_URL;
  if (envUrl) {
    console.log('[API] Using configured API URL:', envUrl);
    return envUrl;
  }

  // Development defaults
  if (__DEV__) {
    if (Platform.OS === 'android') {
      // Android emulator uses 10.0.2.2 to connect to host machine's localhost
      return 'http://10.0.2.2:8000';
    }
    // iOS Simulator can use localhost directly
    return 'http://localhost:8000';
  }

  // Production URL - IMPORTANT: Set EXPO_PUBLIC_API_URL environment variable or update this
  // This should be your backend's public API domain
  const productionUrl = 'https://api.mira.app';
  console.warn('[API] Using production URL (update in config.ts or set EXPO_PUBLIC_API_URL):', productionUrl);
  return productionUrl;
};

// Backend API base URL
export const API_BASE_URL = getApiBaseUrl();

// API request timeout in milliseconds
export const API_TIMEOUT = 30000;

// Default headers for API requests
export const DEFAULT_HEADERS = {
  'Content-Type': 'application/json',
  'Accept': 'application/json',
};

// Storage keys for persisting auth tokens
export const STORAGE_KEYS = {
  ACCESS_TOKEN: 'mira_access_token',
  REFRESH_TOKEN: 'mira_refresh_token',
  USER: 'mira_user',
} as const;
