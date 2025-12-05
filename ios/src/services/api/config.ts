/**
 * API Configuration for Mira Backend
 */

import { Platform } from 'react-native';

// Determine the API base URL based on environment
// For iOS Simulator, localhost works. For Android emulator, use 10.0.2.2
// For physical devices, use your machine's local IP address
const getApiBaseUrl = (): string => {
  // Check for environment variable (if using react-native-config)
  // const envUrl = process.env.API_BASE_URL;
  // if (envUrl) return envUrl;

  // Development defaults
  if (__DEV__) {
    if (Platform.OS === 'android') {
      // Android emulator uses 10.0.2.2 to connect to host machine's localhost
      return 'http://10.0.2.2:8888';
    }
    // iOS Simulator can use localhost directly
    return 'http://localhost:8888';
  }

  // Production URL - update this when deploying
  return 'https://api.mira.app';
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
