/**
 * =============================================================================
 * MIRA API CONFIGURATION
 * =============================================================================
 * 
 * Central API configuration with axios instance, interceptors, and error handling.
 * 
 * BACKEND REQUIREMENTS:
 * - Base URL should be configurable via environment variables
 * - All responses should follow ApiResponse<T> structure from api.types.ts
 * - JWT tokens should be sent in Authorization header as Bearer tokens
 * - Refresh token endpoint: POST /api/auth/refresh
 * - Token expiry should return 401 status code
 * 
 * =============================================================================
 */

import axios, { AxiosInstance, AxiosError, InternalAxiosRequestConfig } from 'axios';
import type { ApiResponse, ApiError, RefreshTokenRequest, AuthResponse } from '../types/api.types';

// =============================================================================
// CONFIGURATION
// =============================================================================

/**
 * API Configuration
 * These values should be set via environment variables in production
 */
export const API_CONFIG = {
  /**
   * Base URL for the API
   * BACKEND: Set this to your API server URL
   * Development: http://localhost:3000/api
   * Production: https://api.mira.app/api
   */
  baseURL: import.meta.env.VITE_API_BASE_URL || 'http://localhost:3000/api',
  
  /**
   * Request timeout in milliseconds
   */
  timeout: 30000,
  
  /**
   * Maximum number of retry attempts for failed requests
   */
  maxRetries: 3,
  
  /**
   * Endpoints that don't require authentication
   */
  publicEndpoints: [
    '/auth/login',
    '/auth/register',
    '/auth/forgot-password',
    '/auth/reset-password',
    '/auth/refresh',
  ],
};

// =============================================================================
// TOKEN STORAGE
// =============================================================================

/**
 * Token storage utilities
 * Using localStorage for web, should be replaced with secure storage for mobile
 */
export const TokenStorage = {
  ACCESS_TOKEN_KEY: 'mira_access_token',
  REFRESH_TOKEN_KEY: 'mira_refresh_token',
  
  getAccessToken(): string | null {
    return localStorage.getItem(this.ACCESS_TOKEN_KEY);
  },
  
  setAccessToken(token: string): void {
    localStorage.setItem(this.ACCESS_TOKEN_KEY, token);
  },
  
  getRefreshToken(): string | null {
    return localStorage.getItem(this.REFRESH_TOKEN_KEY);
  },
  
  setRefreshToken(token: string): void {
    localStorage.setItem(this.REFRESH_TOKEN_KEY, token);
  },
  
  setTokens(accessToken: string, refreshToken: string): void {
    this.setAccessToken(accessToken);
    this.setRefreshToken(refreshToken);
  },
  
  clearTokens(): void {
    localStorage.removeItem(this.ACCESS_TOKEN_KEY);
    localStorage.removeItem(this.REFRESH_TOKEN_KEY);
  },
  
  hasValidTokens(): boolean {
    return !!this.getAccessToken();
  },
};

// =============================================================================
// AXIOS INSTANCE
// =============================================================================

/**
 * Create and configure axios instance
 */
const createApiClient = (): AxiosInstance => {
  const client = axios.create({
    baseURL: API_CONFIG.baseURL,
    timeout: API_CONFIG.timeout,
    headers: {
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    },
  });
  
  // Flag to prevent multiple refresh attempts
  let isRefreshing = false;
  let failedQueue: Array<{
    resolve: (value: unknown) => void;
    reject: (reason?: unknown) => void;
  }> = [];
  
  const processQueue = (error: Error | null, token: string | null = null) => {
    failedQueue.forEach(prom => {
      if (error) {
        prom.reject(error);
      } else {
        prom.resolve(token);
      }
    });
    failedQueue = [];
  };
  
  // =============================================================================
  // REQUEST INTERCEPTOR
  // =============================================================================
  
  client.interceptors.request.use(
    (config: InternalAxiosRequestConfig) => {
      // Add auth token to request if available and not a public endpoint
      const isPublicEndpoint = API_CONFIG.publicEndpoints.some(
        endpoint => config.url?.includes(endpoint)
      );
      
      if (!isPublicEndpoint) {
        const token = TokenStorage.getAccessToken();
        if (token) {
          config.headers.Authorization = `Bearer ${token}`;
        }
      }
      
      // Log request in development
      if (import.meta.env.DEV) {
        console.log(`🚀 API Request: ${config.method?.toUpperCase()} ${config.url}`, {
          data: config.data,
          params: config.params,
        });
      }
      
      return config;
    },
    (error: AxiosError) => {
      return Promise.reject(error);
    }
  );
  
  // =============================================================================
  // RESPONSE INTERCEPTOR
  // =============================================================================
  
  client.interceptors.response.use(
    (response) => {
      // Log response in development
      if (import.meta.env.DEV) {
        console.log(`✅ API Response: ${response.config.url}`, response.data);
      }
      
      return response;
    },
    async (error: AxiosError<ApiResponse<unknown>>) => {
      const originalRequest = error.config as InternalAxiosRequestConfig & { _retry?: boolean };
      
      // Log error in development
      if (import.meta.env.DEV) {
        console.error(`❌ API Error: ${originalRequest?.url}`, {
          status: error.response?.status,
          data: error.response?.data,
        });
      }
      
      // Handle 401 Unauthorized - Token expired
      if (error.response?.status === 401 && !originalRequest._retry) {
        // Don't retry if already refreshing or if this is a refresh request
        if (originalRequest.url?.includes('/auth/refresh')) {
          TokenStorage.clearTokens();
          window.dispatchEvent(new CustomEvent('auth:logout'));
          return Promise.reject(error);
        }
        
        if (isRefreshing) {
          // Wait for token refresh to complete
          return new Promise((resolve, reject) => {
            failedQueue.push({ resolve, reject });
          }).then(token => {
            originalRequest.headers.Authorization = `Bearer ${token}`;
            return client(originalRequest);
          }).catch(err => {
            return Promise.reject(err);
          });
        }
        
        originalRequest._retry = true;
        isRefreshing = true;
        
        try {
          const refreshToken = TokenStorage.getRefreshToken();
          
          if (!refreshToken) {
            throw new Error('No refresh token available');
          }
          
          const response = await client.post<ApiResponse<AuthResponse>>(
            '/auth/refresh',
            { refreshToken } as RefreshTokenRequest
          );
          
          const { tokens } = response.data.data;
          TokenStorage.setTokens(tokens.accessToken, tokens.refreshToken);
          
          processQueue(null, tokens.accessToken);
          
          originalRequest.headers.Authorization = `Bearer ${tokens.accessToken}`;
          return client(originalRequest);
        } catch (refreshError) {
          processQueue(refreshError as Error, null);
          TokenStorage.clearTokens();
          window.dispatchEvent(new CustomEvent('auth:logout'));
          return Promise.reject(refreshError);
        } finally {
          isRefreshing = false;
        }
      }
      
      // Transform error to consistent format
      const apiError = transformError(error);
      return Promise.reject(apiError);
    }
  );
  
  return client;
};

// =============================================================================
// ERROR HANDLING
// =============================================================================

/**
 * Transform axios error to consistent ApiError format
 */
const transformError = (error: AxiosError<ApiResponse<unknown>>): ApiError => {
  if (error.response?.data?.error) {
    return error.response.data.error;
  }
  
  // Network error
  if (!error.response) {
    return {
      code: 'NETWORK_ERROR',
      message: 'Unable to connect to the server. Please check your internet connection.',
    };
  }
  
  // Map common HTTP status codes to error messages
  const statusMessages: Record<number, { code: string; message: string }> = {
    400: { code: 'BAD_REQUEST', message: 'Invalid request. Please check your input.' },
    401: { code: 'UNAUTHORIZED', message: 'Please log in to continue.' },
    403: { code: 'FORBIDDEN', message: 'You do not have permission to perform this action.' },
    404: { code: 'NOT_FOUND', message: 'The requested resource was not found.' },
    422: { code: 'VALIDATION_ERROR', message: 'Please check your input and try again.' },
    429: { code: 'RATE_LIMITED', message: 'Too many requests. Please try again later.' },
    500: { code: 'SERVER_ERROR', message: 'An unexpected error occurred. Please try again.' },
    502: { code: 'BAD_GATEWAY', message: 'Server is temporarily unavailable. Please try again.' },
    503: { code: 'SERVICE_UNAVAILABLE', message: 'Service is temporarily unavailable. Please try again.' },
  };
  
  return statusMessages[error.response.status] || {
    code: 'UNKNOWN_ERROR',
    message: 'An unexpected error occurred. Please try again.',
  };
};

// =============================================================================
// API CLIENT INSTANCE
// =============================================================================

/**
 * Main API client instance
 * Use this for all API calls
 */
export const apiClient = createApiClient();

// =============================================================================
// HELPER FUNCTIONS
// =============================================================================

/**
 * Check if user is authenticated
 */
export const isAuthenticated = (): boolean => {
  return TokenStorage.hasValidTokens();
};

/**
 * Logout user and clear tokens
 */
export const logout = (): void => {
  TokenStorage.clearTokens();
  window.dispatchEvent(new CustomEvent('auth:logout'));
};

/**
 * Set auth tokens after login/register
 */
export const setAuthTokens = (accessToken: string, refreshToken: string): void => {
  TokenStorage.setTokens(accessToken, refreshToken);
};

/**
 * Helper to create form data for file uploads
 */
export const createFormData = (
  data: Record<string, unknown>,
  fileKey?: string,
  file?: File
): FormData => {
  const formData = new FormData();
  
  Object.entries(data).forEach(([key, value]) => {
    if (value !== undefined && value !== null) {
      if (Array.isArray(value)) {
        value.forEach((item) => formData.append(key, String(item)));
      } else if (typeof value === 'object') {
        formData.append(key, JSON.stringify(value));
      } else {
        formData.append(key, String(value));
      }
    }
  });
  
  if (fileKey && file) {
    formData.append(fileKey, file);
  }
  
  return formData;
};

/**
 * Helper to build query string from filter object
 */
export const buildQueryString = (filters: Record<string, unknown>): string => {
  const params = new URLSearchParams();
  
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined && value !== null) {
      if (Array.isArray(value)) {
        value.forEach((item) => params.append(key, String(item)));
      } else {
        params.append(key, String(value));
      }
    }
  });
  
  const queryString = params.toString();
  return queryString ? `?${queryString}` : '';
};

export default apiClient;
