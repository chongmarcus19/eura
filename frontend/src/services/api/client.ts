/**
 * HTTP Client for Mira API
 * Handles all HTTP requests with authentication and error handling
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import axios from 'axios';
import { API_BASE_URL, API_TIMEOUT, DEFAULT_HEADERS, STORAGE_KEYS } from './config';

// Create axios instance
const axiosClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: API_TIMEOUT,
  headers: DEFAULT_HEADERS,
});

// Token storage for current session
let accessToken: string | null = null;
let refreshToken: string | null = null;

// Mutex for token refresh — prevents concurrent 401s from racing
let isRefreshing = false;
let refreshSubscribers: Array<(token: string) => void> = [];

function onTokenRefreshed(newToken: string) {
  refreshSubscribers.forEach(cb => cb(newToken));
  refreshSubscribers = [];
}

function waitForRefresh(): Promise<string> {
  return new Promise(resolve => {
    refreshSubscribers.push(resolve);
  });
}

/**
 * Initialize tokens from storage
 */
export async function initializeTokens(): Promise<void> {
  try {
    accessToken = await AsyncStorage.getItem(STORAGE_KEYS.ACCESS_TOKEN);
    refreshToken = await AsyncStorage.getItem(STORAGE_KEYS.REFRESH_TOKEN);
  } catch (error) {
    console.error('Error loading tokens:', error);
  }
}

/**
 * Set authentication tokens
 */
export async function setTokens(access: string, refresh: string): Promise<void> {
  accessToken = access;
  refreshToken = refresh;
  try {
    await AsyncStorage.setItem(STORAGE_KEYS.ACCESS_TOKEN, access);
    await AsyncStorage.setItem(STORAGE_KEYS.REFRESH_TOKEN, refresh);
  } catch (error) {
    console.error('Error saving tokens:', error);
  }
}

/**
 * Clear authentication tokens
 */
export async function clearTokens(): Promise<void> {
  accessToken = null;
  refreshToken = null;
  try {
    await AsyncStorage.removeItem(STORAGE_KEYS.ACCESS_TOKEN);
    await AsyncStorage.removeItem(STORAGE_KEYS.REFRESH_TOKEN);
    await AsyncStorage.removeItem(STORAGE_KEYS.USER);
  } catch (error) {
    console.error('Error clearing tokens:', error);
  }
}

/**
 * Get current access token
 */
export function getAccessToken(): string | null {
  return accessToken;
}

/**
 * Check if user is authenticated
 */
export function isAuthenticated(): boolean {
  return !!accessToken;
}

/**
 * API Error class
 */
export class ApiError extends Error {
  constructor(
    message: string,
    public statusCode: number,
    public code?: string,
    public details?: any
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/**
 * Build query string from params object
 */
function buildQueryString(params: Record<string, any>): string {
  const searchParams = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      searchParams.append(key, String(value));
    }
  });
  const queryString = searchParams.toString();
  return queryString ? `?${queryString}` : '';
}

/**
 * Make an HTTP request to the API
 */
async function request<T>(
  method: string,
  endpoint: string,
  options: {
    body?: any;
    params?: Record<string, any>;
    headers?: Record<string, string>;
    requireAuth?: boolean;
  } = {}
): Promise<T> {
  const { body, params, headers = {}, requireAuth = true } = options;

  const url = `${endpoint}${params ? buildQueryString(params) : ''}`;

  const requestHeaders: Record<string, string> = {
    ...headers,
  };

  // Add authorization header if required and token exists
  if (requireAuth && accessToken) {
    requestHeaders['Authorization'] = `Bearer ${accessToken}`;
  }

  try {
    console.log(`[API] ${method} ${API_BASE_URL}${endpoint}`);

    const response = await axiosClient.request({
      method,
      url,
      data: body,
      headers: requestHeaders,
    });

    const data = response.data;

    // Return the data directly (backend wraps in success/data structure)
    if (data && typeof data === 'object' && 'data' in data) {
      return data.data as T;
    }
    return data as T;

  } catch (error: any) {
    console.error(`[API] Request error:`, error?.message);

    // Handle axios error responses (4xx, 5xx)
    if (error.response) {
      const data = error.response.data;
      const errorMessage = data?.detail || data?.error || data?.message || `HTTP ${error.response.status}`;
      const errorCode = data?.code;

      // Handle 401 Unauthorized - token might be expired
      if (error.response.status === 401 && requireAuth) {
        // If another request is already refreshing, wait for it
        if (isRefreshing) {
          const newToken = await waitForRefresh();
          const retryResponse = await axiosClient.request({
            method,
            url,
            data: body,
            headers: { ...requestHeaders, 'Authorization': `Bearer ${newToken}` },
          });
          const retryData = retryResponse.data;
          if (retryData && typeof retryData === 'object' && 'data' in retryData) {
            return retryData.data as T;
          }
          return retryData as T;
        }

        isRefreshing = true;
        try {
          const refreshTokenValue = await AsyncStorage.getItem(STORAGE_KEYS.REFRESH_TOKEN);
          if (!refreshTokenValue) {
            await clearTokens();
            throw new ApiError('Authentication required', 401, 'AUTH_REQUIRED');
          }

          const refreshResponse = await axiosClient.post('/auth/refresh', {
            refreshToken: refreshTokenValue,
          });

          const tokens = refreshResponse.data?.data || refreshResponse.data;

          if (!tokens.accessToken || !tokens.refreshToken) {
            await clearTokens();
            throw new ApiError('Token refresh failed', 401, 'AUTH_REFRESH_FAILED');
          }

          await setTokens(tokens.accessToken, tokens.refreshToken);

          // Notify all waiting requests
          onTokenRefreshed(tokens.accessToken);

          // Retry the original request with new token
          const retryResponse = await axiosClient.request({
            method,
            url,
            data: body,
            headers: { ...requestHeaders, 'Authorization': `Bearer ${tokens.accessToken}` },
          });

          const retryData = retryResponse.data;
          if (retryData && typeof retryData === 'object' && 'data' in retryData) {
            return retryData.data as T;
          }
          return retryData as T;
        } catch (refreshError) {
          refreshSubscribers = [];
          await clearTokens();
          throw new ApiError('Session expired. Please log in again.', 401, 'AUTH_SESSION_EXPIRED');
        } finally {
          isRefreshing = false;
        }
      }

      throw new ApiError(errorMessage, error.response.status, errorCode, data?.details);
    }

    // Network error (no response received)
    if (error instanceof ApiError) {
      throw error;
    }

    throw new ApiError(
      error.message || 'Network request failed',
      0,
      'NETWORK_ERROR'
    );
  }
}

/**
 * HTTP Methods
 */
export const http = {
  get: <T>(endpoint: string, params?: Record<string, any>, requireAuth = true) =>
    request<T>('GET', endpoint, { params, requireAuth }),

  post: <T>(endpoint: string, body?: any, requireAuth = true) =>
    request<T>('POST', endpoint, { body, requireAuth }),

  /** POST with multipart/form-data (for file uploads). */
  postForm: <T>(endpoint: string, formData: FormData, requireAuth = true) =>
    request<T>('POST', endpoint, {
      body: formData,
      headers: { 'Content-Type': 'multipart/form-data' },
      requireAuth,
    }),

  put: <T>(endpoint: string, body?: any, requireAuth = true) =>
    request<T>('PUT', endpoint, { body, requireAuth }),

  patch: <T>(endpoint: string, body?: any, requireAuth = true) =>
    request<T>('PATCH', endpoint, { body, requireAuth }),

  delete: <T>(endpoint: string, requireAuth = true) =>
    request<T>('DELETE', endpoint, { requireAuth }),
};

export default http;
