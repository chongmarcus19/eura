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
  // Public backend URL reachable from Expo Go devices
  const productionUrl = 'http://203.0.113.10:8000';
  console.warn('[API] Using production URL (override via EXPO_PUBLIC_API_URL):', productionUrl);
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
  'ngrok-skip-browser-warning': 'true', // Skip ngrok browser warning
};

// Storage keys for persisting auth tokens
export const STORAGE_KEYS = {
  ACCESS_TOKEN: 'mira_access_token',
  REFRESH_TOKEN: 'mira_refresh_token',
  USER: 'mira_user',
} as const;

// Example configuration for LiveKit
export const LIVEKIT_SERVER_URL = 'wss://your-livekit-server-url'; // Replace with your LiveKit server URL
export const LIVEKIT_ACCESS_TOKEN = 'your-access-token'; // Replace with a valid access token
