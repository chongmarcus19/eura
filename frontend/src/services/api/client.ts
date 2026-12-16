/**
 * HTTP Client for Eura API
 * Handles all HTTP requests with authentication and error handling
 */

import AsyncStorage from "@react-native-async-storage/async-storage";
import axios from "axios";
import { API_BASE_URL, API_TIMEOUT, DEFAULT_HEADERS, STORAGE_KEYS } from "./config";
import {
  getSecureItem,
  setSecureItem,
  removeSecureItem,
  migrateTokensIfNeeded,
} from "./secureStorage";

// Create axios instance
const axiosClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: API_TIMEOUT,
  headers: DEFAULT_HEADERS,
});

// Token storage for current session (refresh token is read from AsyncStorage on demand)
let accessToken: string | null = null;
// Incremented when the local session is loaded or cleared. Requests capture
// this value so a 401 arriving after logout cannot refresh or resurrect the old
// session. A routine access-token refresh deliberately does not increment it.
let authSessionEpoch = 0;

// Mutex for token refresh — prevents concurrent 401s from racing
let refreshPromise: Promise<string> | null = null;

/**
 * Initialize tokens from storage
 */
export async function initializeTokens(): Promise<void> {
  try {
    await migrateTokensIfNeeded();
    accessToken = await getSecureItem(STORAGE_KEYS.ACCESS_TOKEN);
    authSessionEpoch += 1;
  } catch (error) {
    console.error("Error loading tokens:", error);
  }
}

/**
 * Set authentication tokens
 */
export async function setTokens(access: string, refresh: string): Promise<void> {
  accessToken = access;
  try {
    await setSecureItem(STORAGE_KEYS.ACCESS_TOKEN, access);
    await setSecureItem(STORAGE_KEYS.REFRESH_TOKEN, refresh);
  } catch (error) {
    console.error("Error saving tokens:", error);
  }
}

/**
 * Clear authentication tokens
 */
export async function clearTokens(): Promise<void> {
  authSessionEpoch += 1;
  accessToken = null;
  try {
    await removeSecureItem(STORAGE_KEYS.ACCESS_TOKEN);
    await removeSecureItem(STORAGE_KEYS.REFRESH_TOKEN);
    await AsyncStorage.removeItem(STORAGE_KEYS.USER);
  } catch (error) {
    console.error("Error clearing tokens:", error);
  }
}

/**
 * Get current access token
 */
export function getAccessToken(): string | null {
  return accessToken;
}

export function getAuthSessionEpoch(): number {
  return authSessionEpoch;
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
/**
 * Pull a human-readable message out of an error body.
 *
 * The backend now wraps validation failures in the standard envelope, so
 * `data.error` is a string on every path we control. This stays defensive
 * anyway: FastAPI's built-in handler answers `{"detail": [{...}, ...]}`, and an
 * array handed to `new ApiError(...)` stringifies to the literal "[object
 * Object]" — which is what users saw in the signup Alert. Anything that isn't a
 * string gets flattened here rather than reaching Error().
 */
function extractErrorMessage(data: any, status: number): string {
  const candidates = [data?.error, data?.detail, data?.message];

  for (const candidate of candidates) {
    if (typeof candidate === "string" && candidate.trim()) return candidate;

    // FastAPI validation shape: [{ loc: [...], msg: "...", type: "..." }, ...]
    if (Array.isArray(candidate)) {
      const messages = candidate
        .map((entry) => (typeof entry === "string" ? entry : entry?.msg))
        .filter((msg): msg is string => typeof msg === "string" && msg.trim().length > 0);
      if (messages.length) return messages.join(". ");
    }

    if (candidate && typeof candidate === "object" && typeof candidate.msg === "string") {
      return candidate.msg;
    }
  }

  return `HTTP ${status}`;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public statusCode: number,
    public code?: string,
    public details?: any,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/**
 * Build query string from params object
 */
function buildQueryString(params: Record<string, any>): string {
  const searchParams = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      searchParams.append(key, String(value));
    }
  });
  const queryString = searchParams.toString();
  return queryString ? `?${queryString}` : "";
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
    logErrors?: boolean;
  } = {},
): Promise<T> {
  const { body, params, headers = {}, requireAuth = true, logErrors = true } = options;
  const requestSessionEpoch = authSessionEpoch;
  const requestAccessToken = accessToken;

  const url = `${endpoint}${params ? buildQueryString(params) : ""}`;

  const requestHeaders: Record<string, string> = {
    ...headers,
  };

  // Add authorization header if required and token exists
  if (requireAuth && !requestAccessToken) {
    throw new ApiError("You are logged out.", 401, "AUTH_SESSION_ENDED");
  }
  if (requireAuth && requestAccessToken) {
    requestHeaders["Authorization"] = `Bearer ${requestAccessToken}`;
  }

  try {
    const response = await axiosClient.request({
      method,
      url,
      data: body,
      headers: requestHeaders,
    });

    const data = response.data;

    // Return the data directly (backend wraps in success/data structure)
    if (data && typeof data === "object" && "data" in data) {
      // Preserve pagination when present (paginated endpoints)
      if ("pagination" in data && data.pagination) {
        return { data: data.data, pagination: data.pagination } as T;
      }
      return data.data as T;
    }
    return data as T;
  } catch (error: any) {
    // The request belonged to a session that ended while it was in flight.
    // Its 401 is expected teardown, not a refresh opportunity or a red error.
    if (requireAuth && requestSessionEpoch !== authSessionEpoch) {
      throw new ApiError("Request ended because you logged out.", 401, "AUTH_SESSION_ENDED");
    }

    if (logErrors) console.error(`[API] Request error:`, error?.message);

    // Handle axios error responses (4xx, 5xx)
    if (error.response) {
      const data = error.response.data;
      const errorMessage = extractErrorMessage(data, error.response.status);
      const errorCode = data?.code;

      // Handle 401 Unauthorized - token might be expired
      if (error.response.status === 401 && requireAuth) {
        // Single refresh attempt — uses the shared mutex in refreshAccessToken()
        // to prevent races between concurrent 401s and proactive refreshes.
        if (!refreshPromise) {
          refreshPromise = (async () => {
            try {
              const { refreshAccessToken } = await import("./auth.service");
              const ok = await refreshAccessToken();
              if (!ok) {
                throw new ApiError(
                  "Session expired. Please log in again.",
                  401,
                  "AUTH_SESSION_EXPIRED",
                );
              }
              const token = getAccessToken();
              if (!token) {
                await clearTokens();
                throw new ApiError(
                  "Token refresh succeeded but token not persisted.",
                  401,
                  "AUTH_TOKEN_PERSIST_FAILED",
                );
              }
              return token;
            } catch (e) {
              // Clear tokens before clearing the promise so concurrent awaiters
              // don't start a new refresh with already-cleared tokens.
              await clearTokens();
              throw e;
            } finally {
              refreshPromise = null;
            }
          })();
        }

        let newToken: string;
        try {
          newToken = await refreshPromise;
        } catch (refreshError) {
          if (refreshError instanceof ApiError) throw refreshError;
          throw new ApiError("Session expired. Please log in again.", 401, "AUTH_SESSION_EXPIRED");
        }

        // Refresh succeeded — retry the original request with new token
        const retryResponse = await axiosClient.request({
          method,
          url,
          data: body,
          headers: { ...requestHeaders, Authorization: `Bearer ${newToken}` },
        });
        const retryData = retryResponse.data;
        if (retryData && typeof retryData === "object" && "data" in retryData) {
          if ("pagination" in retryData && retryData.pagination) {
            return { data: retryData.data, pagination: retryData.pagination } as T;
          }
          return retryData.data as T;
        }
        return retryData as T;
      }

      throw new ApiError(errorMessage, error.response.status, errorCode, data?.details);
    }

    // Network error (no response received)
    if (error instanceof ApiError) {
      throw error;
    }

    throw new ApiError(error.message || "Network request failed", 0, "NETWORK_ERROR");
  }
}

/**
 * HTTP Methods
 */
export const http = {
  get: <T>(endpoint: string, params?: Record<string, any>, requireAuth = true) =>
    request<T>("GET", endpoint, { params, requireAuth }),

  post: <T>(endpoint: string, body?: any, requireAuth = true, logErrors = true) =>
    request<T>("POST", endpoint, { body, requireAuth, logErrors }),

  /** POST with multipart/form-data (for file uploads). */
  postForm: <T>(endpoint: string, formData: FormData, requireAuth = true) =>
    request<T>("POST", endpoint, {
      body: formData,
      headers: { "Content-Type": "multipart/form-data" },
      requireAuth,
    }),

  /** POST with explicit headers (e.g. manual Authorization). */
  postWithHeaders: <T>(
    endpoint: string,
    body: any,
    headers: Record<string, string>,
    requireAuth = true,
    logErrors = true,
  ) => request<T>("POST", endpoint, { body, headers, requireAuth, logErrors }),

  put: <T>(endpoint: string, body?: any, requireAuth = true) =>
    request<T>("PUT", endpoint, { body, requireAuth }),

  patch: <T>(endpoint: string, body?: any, requireAuth = true) =>
    request<T>("PATCH", endpoint, { body, requireAuth }),

  delete: <T>(endpoint: string, requireAuth = true) =>
    request<T>("DELETE", endpoint, { requireAuth }),
};

export default http;
