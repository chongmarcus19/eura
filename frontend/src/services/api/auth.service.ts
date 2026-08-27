/**
 * Authentication Service
 * Handles user registration, login, logout, and token management
 */

import {
  http,
  setTokens,
  clearTokens,
  initializeTokens,
  isAuthenticated,
  getAccessToken,
  getAuthSessionEpoch,
} from "./client";
import { STORAGE_KEYS } from "./config";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { getSecureItem } from "./secureStorage";
import { clearHumeAccessToken } from "./voice.service";
import {
  User,
  AuthResponse,
  SocialAuthResponse,
  LoginRequest,
  RegisterRequest,
  StyleProfile,
} from "./types";

/**
 * Initialize auth state from storage
 */
export async function initAuth(): Promise<User | null> {
  await initializeTokens();

  if (!isAuthenticated()) {
    return null;
  }

  try {
    // Ensure token is valid, refresh if expired
    const validToken = await ensureValidToken();

    if (!validToken) {
      await clearTokens();
      return null;
    }

    // Get cached user or fetch from API
    const userJson = await AsyncStorage.getItem(STORAGE_KEYS.USER);
    if (userJson) {
      return JSON.parse(userJson);
    }
    // Try to fetch user profile if token exists but no cached user
    return await getProfile();
  } catch (error) {
    console.error("Error initializing auth:", error);
    await clearTokens();
    return null;
  }
}

/**
 * Register a new user
 */
export async function register(data: RegisterRequest): Promise<AuthResponse> {
  const response = await http.post<AuthResponse>("/auth/register", data, false);

  // Save tokens and user
  await setTokens(response.accessToken, response.refreshToken);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));

  return response;
}

/**
 * Login with email and password
 */
export async function login(data: LoginRequest): Promise<AuthResponse> {
  const response = await http.post<AuthResponse>("/auth/login", data, false);

  // Save tokens and user
  await setTokens(response.accessToken, response.refreshToken);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));

  return response;
}

/**
 * Sign in with Google.
 * Sends the Google id_token to the backend for verification.
 */
export async function signInWithGoogle(idToken: string): Promise<SocialAuthResponse> {
  const response = await http.post<SocialAuthResponse>("/auth/google", { idToken }, false);

  await setTokens(response.accessToken, response.refreshToken);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));

  return response;
}

/**
 * Sign in with Apple.
 * Sends the Apple identity_token (and optional full name) to the backend.
 */
export async function signInWithApple(
  identityToken: string,
  fullName?: string | null,
  authorizationCode?: string | null,
): Promise<SocialAuthResponse> {
  // authorizationCode is single-use and expires in minutes, so the backend
  // exchanges it for a refresh token right now — that token is the only thing
  // that lets account deletion call Apple's revoke endpoint later (audit F5).
  const response = await http.post<SocialAuthResponse>(
    "/auth/apple",
    { identityToken, fullName: fullName ?? null, authorizationCode: authorizationCode ?? null },
    false,
  );

  await setTokens(response.accessToken, response.refreshToken);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));

  return response;
}

/**
 * Logout current user
 */
export async function logout(): Promise<void> {
  // Capture the credential needed for best-effort server revocation, then end
  // the local session FIRST. This invalidates in-flight requests before the
  // server revokes the token, so their eventual 401s cannot trigger refresh.
  const token = getAccessToken();
  clearHumeAccessToken();
  await clearTokens();

  if (token) {
    // Do not hold the signed-out UI hostage to network latency. A stale or
    // already-revoked token is expected here and should not produce a red log.
    void http
      .postWithHeaders("/auth/logout", {}, { Authorization: `Bearer ${token}` }, false, false)
      .catch(() => {});
  }
}

/**
 * Permanently delete the current user's account and clear the local session.
 */
export async function deleteAccount(): Promise<void> {
  await http.delete("/user/account");
  await clearTokens();
}

/**
 * Get current user's profile
 */
export async function getProfile(): Promise<User> {
  const user = await http.get<User>("/user/profile");
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(user));
  return user;
}

/**
 * Update user profile
 */
export async function updateProfile(data: Partial<User>): Promise<User> {
  const user = await http.put<User>("/user/profile", data);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(user));
  return user;
}

/**
 * Update style profile
 */
export async function updateStyleProfile(styleProfile: StyleProfile): Promise<StyleProfile> {
  return http.put<StyleProfile>("/user/style-profile", styleProfile);
}

/**
 * Refresh access token using refresh token
 */
// Single in-flight refresh promise — shared between proactive refresh
// (ensureValidToken) and reactive refresh (client.ts 401 handler) to
// prevent double-refresh races that revoke the just-issued token.
let _proactiveRefreshPromise: Promise<boolean> | null = null;

export async function refreshAccessToken(): Promise<boolean> {
  // Deduplicate: if a refresh is already in flight, piggyback on it.
  if (_proactiveRefreshPromise) return _proactiveRefreshPromise;

  _proactiveRefreshPromise = (async () => {
    const refreshSessionEpoch = getAuthSessionEpoch();
    try {
      const refreshTokenValue = await getSecureItem(STORAGE_KEYS.REFRESH_TOKEN);
      if (!refreshTokenValue) {
        return false;
      }

      const response = await http.post<AuthResponse>(
        "/auth/refresh",
        { refreshToken: refreshTokenValue },
        false,
        false,
      );

      // Logout may have completed while the refresh request was in flight.
      // Never let that late response restore credentials for the old session.
      if (getAuthSessionEpoch() !== refreshSessionEpoch) {
        return false;
      }

      // Save new tokens
      await setTokens(response.accessToken, response.refreshToken);
      if (response.user) {
        await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));
      }

      return true;
    } catch (error) {
      if (getAuthSessionEpoch() !== refreshSessionEpoch) return false;
      console.error("Failed to refresh token:", error);
      await clearTokens();
      return false;
    }
  })();

  try {
    return await _proactiveRefreshPromise;
  } finally {
    _proactiveRefreshPromise = null;
  }
}

/**
 * Decode base64 string (React Native compatible)
 */
function base64Decode(str: string): string {
  // React Native doesn't have atob, use Buffer polyfill or alternative
  try {
    // Try using Buffer if available
    if (typeof Buffer !== "undefined") {
      return Buffer.from(str, "base64").toString("utf-8");
    }
    // Fallback: try atob if in web environment
    if (typeof atob !== "undefined") {
      return atob(str);
    }
    throw new Error("No base64 decoder available");
  } catch (e) {
    throw new Error("Failed to decode base64: " + e);
  }
}

/**
 * Ensure we have a valid access token, refresh if needed
 */
export async function ensureValidToken(): Promise<string | null> {
  const token = getAccessToken();
  if (!token) {
    return null;
  }

  // Try to decode the token to check expiration
  try {
    const parts = token.split(".");
    if (parts.length !== 3) {
      return null;
    }

    const payload = JSON.parse(base64Decode(parts[1]));
    const expiresAt = payload.exp * 1000; // Convert to milliseconds
    const now = Date.now();

    // If token is already expired
    if (expiresAt <= now) {
      const refreshed = await refreshAccessToken();
      if (refreshed) {
        return getAccessToken();
      }
      return null;
    }

    // If token expires in less than 5 minutes, refresh it proactively
    if (expiresAt - now < 5 * 60 * 1000) {
      const refreshed = await refreshAccessToken();
      if (refreshed) {
        return getAccessToken();
      }
      // If refresh fails but token still valid, return current token
      return token;
    }

    return token;
  } catch (error) {
    console.error("[Auth] Error checking token expiration:", error);
    // If we can't decode, try refreshing
    const refreshed = await refreshAccessToken();
    if (refreshed) {
      return getAccessToken();
    }
    return null;
  }
}

/**
 * Request password reset
 */
export async function forgotPassword(email: string): Promise<void> {
  await http.post("/auth/forgot-password", { email }, false);
}

/**
 * Reset password with token
 */
export async function resetPassword(token: string, newPassword: string): Promise<void> {
  await http.post("/auth/reset-password", { token, newPassword }, false);
}

/**
 * Check if user is currently authenticated
 */
export { isAuthenticated, getAccessToken };

export const authService = {
  initAuth,
  register,
  login,
  signInWithGoogle,
  signInWithApple,
  logout,
  deleteAccount,
  getProfile,
  updateProfile,
  updateStyleProfile,
  refreshAccessToken,
  ensureValidToken,
  forgotPassword,
  resetPassword,
  isAuthenticated,
};

export default authService;
