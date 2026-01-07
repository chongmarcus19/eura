/**
 * HTTP Client for Mira API
 * Handles all HTTP requests with authentication and error handling
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import { API_BASE_URL, API_TIMEOUT, DEFAULT_HEADERS, STORAGE_KEYS } from './config';
import { ApiResponse } from './types';

// Token storage for current session
let accessToken: string | null = null;
let refreshToken: string | null = null;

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
  
  const url = `${API_BASE_URL}${endpoint}${params ? buildQueryString(params) : ''}`;
  
  const requestHeaders: Record<string, string> = {
    ...DEFAULT_HEADERS,
    ...headers,
  };
  
  // Add authorization header if required and token exists
  if (requireAuth && accessToken) {
    requestHeaders['Authorization'] = `Bearer ${accessToken}`;
  }
  
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), API_TIMEOUT);
  
  try {
    console.log(`[API] ${method} ${url}`);
    
    const response = await fetch(url, {
      method,
      headers: requestHeaders,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    
    clearTimeout(timeoutId);
    
    // Parse response
    let data: any;
    const contentType = response.headers.get('content-type');
    if (contentType && contentType.includes('application/json')) {
      data = await response.json();
    } else {
      data = await response.text();
    }
    
    // Handle errors
    if (!response.ok) {
      const errorMessage = data?.error || data?.message || `HTTP ${response.status}`;
      const errorCode = data?.code;
      
      // Handle 401 Unauthorized - token might be expired
      if (response.status === 401 && requireAuth) {
        console.log('[API] 401 Unauthorized, attempting token refresh...');
        
        // Try to refresh token
        try {
          const refreshTokenValue = await AsyncStorage.getItem(STORAGE_KEYS.REFRESH_TOKEN);
          if (!refreshTokenValue) {
            console.log('[API] No refresh token available');
            await clearTokens();
            throw new ApiError('Authentication required', 401, 'AUTH_REQUIRED');
          }
          
          const refreshResponse = await fetch(`${API_BASE_URL}/auth/refresh`, {
            method: 'POST',
            headers: DEFAULT_HEADERS,
            body: JSON.stringify({ refreshToken: refreshTokenValue }),
          });
          
          if (refreshResponse.ok) {
            const refreshData = await refreshResponse.json();
            const tokens = refreshData.data || refreshData;
            
            if (!tokens.accessToken || !tokens.refreshToken) {
              console.error('[API] Invalid refresh response:', refreshData);
              await clearTokens();
              throw new ApiError('Token refresh failed', 401, 'AUTH_REFRESH_FAILED');
            }
            
            await setTokens(tokens.accessToken, tokens.refreshToken);
            console.log('[API] Token refreshed successfully, retrying request...');
            
            // Retry the original request with new token
            requestHeaders['Authorization'] = `Bearer ${tokens.accessToken}`;
            const retryResponse = await fetch(url, {
              method,
              headers: requestHeaders,
              body: body ? JSON.stringify(body) : undefined,
            });
            
            if (retryResponse.ok) {
              const contentType = retryResponse.headers.get('content-type');
              let retryData: any;
              if (contentType && contentType.includes('application/json')) {
                retryData = await retryResponse.json();
              } else {
                retryData = await retryResponse.text();
              }
              
              if (retryData && typeof retryData === 'object' && 'data' in retryData) {
                return retryData.data as T;
              }
              return retryData as T;
            } else {
              // Retry also failed
              const retryError = await retryResponse.text();
              console.error('[API] Retry request failed:', retryError);
            }
          } else {
            const refreshError = await refreshResponse.text();
            console.error('[API] Token refresh request failed:', refreshError);
            await clearTokens();
          }
        } catch (refreshError) {
          console.error('[API] Token refresh exception:', refreshError);
          await clearTokens();
          throw new ApiError('Session expired. Please log in again.', 401, 'AUTH_SESSION_EXPIRED');
        }
      }
      
      throw new ApiError(errorMessage, response.status, errorCode, data?.details);
    }
    
    // Return the data directly (backend wraps in success/data structure)
    if (data && typeof data === 'object' && 'data' in data) {
      return data.data as T;
    }
    return data as T;
    
  } catch (error: any) {
    clearTimeout(timeoutId);
    
    if (error.name === 'AbortError') {
      throw new ApiError('Request timed out', 408, 'TIMEOUT');
    }
    
    if (error instanceof ApiError) {
      throw error;
    }
    
    // Network error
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
    
  put: <T>(endpoint: string, body?: any, requireAuth = true) =>
    request<T>('PUT', endpoint, { body, requireAuth }),
    
  patch: <T>(endpoint: string, body?: any, requireAuth = true) =>
    request<T>('PATCH', endpoint, { body, requireAuth }),
    
  delete: <T>(endpoint: string, requireAuth = true) =>
    request<T>('DELETE', endpoint, { requireAuth }),
};

export default http;
