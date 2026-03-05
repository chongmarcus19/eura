/**
 * Authentication Service
 * Handles user registration, login, logout, and token management
 */

import { http, setTokens, clearTokens, initializeTokens, isAuthenticated, getAccessToken } from './client';
import { STORAGE_KEYS } from './config';
import AsyncStorage from '@react-native-async-storage/async-storage';
import {
  User,
  AuthResponse,
  LoginRequest,
  RegisterRequest,
  StyleProfile,
} from './types';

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
    console.log('Checking token validity on startup...');
    const validToken = await ensureValidToken();
    
    if (!validToken) {
      console.log('Token invalid or expired, clearing auth state');
      await clearTokens();
      return null;
    }
    
    console.log('Token is valid');
    
    // Get cached user or fetch from API
    const userJson = await AsyncStorage.getItem(STORAGE_KEYS.USER);
    if (userJson) {
      return JSON.parse(userJson);
    }
    // Try to fetch user profile if token exists but no cached user
    return await getProfile();
  } catch (error) {
    console.error('Error initializing auth:', error);
    await clearTokens();
    return null;
  }
}

/**
 * Register a new user
 */
export async function register(data: RegisterRequest): Promise<AuthResponse> {
  const response = await http.post<AuthResponse>('/auth/register', data, false);
  
  // Save tokens and user
  await setTokens(response.accessToken, response.refreshToken);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));
  
  return response;
}

/**
 * Login with email and password
 */
export async function login(data: LoginRequest): Promise<AuthResponse> {
  const response = await http.post<AuthResponse>('/auth/login', data, false);
  
  // Save tokens and user
  await setTokens(response.accessToken, response.refreshToken);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));
  
  return response;
}

/**
 * Logout current user
 */
export async function logout(): Promise<void> {
  try {
    await http.post('/auth/logout', {});
  } catch (error) {
    // Ignore errors on logout
    console.log('Logout API call failed (may be expected):', error);
  } finally {
    await clearTokens();
  }
}

/**
 * Get current user's profile
 */
export async function getProfile(): Promise<User> {
  const user = await http.get<User>('/user/profile');
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(user));
  return user;
}

/**
 * Update user profile
 */
export async function updateProfile(data: Partial<User>): Promise<User> {
  const user = await http.put<User>('/user/profile', data);
  await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(user));
  return user;
}

/**
 * Update style profile
 */
export async function updateStyleProfile(styleProfile: StyleProfile): Promise<StyleProfile> {
  return http.put<StyleProfile>('/user/style-profile', styleProfile);
}

/**
 * Refresh access token using refresh token
 */
export async function refreshAccessToken(): Promise<boolean> {
  try {
    const refreshTokenValue = await AsyncStorage.getItem(STORAGE_KEYS.REFRESH_TOKEN);
    if (!refreshTokenValue) {
      return false;
    }

    const response = await http.post<AuthResponse>(
      '/auth/refresh',
      { refreshToken: refreshTokenValue },
      false
    );

    // Save new tokens
    await setTokens(response.accessToken, response.refreshToken);
    if (response.user) {
      await AsyncStorage.setItem(STORAGE_KEYS.USER, JSON.stringify(response.user));
    }

    return true;
  } catch (error) {
    console.error('Failed to refresh token:', error);
    // Clear invalid tokens
    await clearTokens();
    return false;
  }
}

/**
 * Decode base64 string (React Native compatible)
 */
function base64Decode(str: string): string {
  // React Native doesn't have atob, use Buffer polyfill or alternative
  try {
    // Try using Buffer if available
    if (typeof Buffer !== 'undefined') {
      return Buffer.from(str, 'base64').toString('utf-8');
    }
    // Fallback: try atob if in web environment
    if (typeof atob !== 'undefined') {
      return atob(str);
    }
    throw new Error('No base64 decoder available');
  } catch (e) {
    throw new Error('Failed to decode base64: ' + e);
  }
}

/**
 * Ensure we have a valid access token, refresh if needed
 */
export async function ensureValidToken(): Promise<string | null> {
  const token = getAccessToken();
  if (!token) {
    console.log('[Auth] No token available');
    return null;
  }

  // Try to decode the token to check expiration
  try {
    const parts = token.split('.');
    if (parts.length !== 3) {
      console.log('[Auth] Invalid token format');
      return null;
    }
    
    const payload = JSON.parse(base64Decode(parts[1]));
    const expiresAt = payload.exp * 1000; // Convert to milliseconds
    const now = Date.now();
    
    console.log(`[Auth] Token expires at: ${new Date(expiresAt).toISOString()}`);
    console.log(`[Auth] Time until expiration: ${Math.floor((expiresAt - now) / 1000 / 60)} minutes`);
    
    // If token is already expired
    if (expiresAt <= now) {
      console.log('[Auth] Token expired, refreshing...');
      const refreshed = await refreshAccessToken();
      if (refreshed) {
        return getAccessToken();
      }
      return null;
    }
    
    // If token expires in less than 5 minutes, refresh it proactively
    if (expiresAt - now < 5 * 60 * 1000) {
      console.log('[Auth] Token expiring soon, refreshing...');
      const refreshed = await refreshAccessToken();
      if (refreshed) {
        return getAccessToken();
      }
      // If refresh fails but token still valid, return current token
      return token;
    }
    
    console.log('[Auth] Token is valid');
    return token;
  } catch (error) {
    console.error('[Auth] Error checking token expiration:', error);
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
  await http.post('/auth/forgot-password', { email }, false);
}

/**
 * Reset password with token
 */
export async function resetPassword(token: string, newPassword: string): Promise<void> {
  await http.post('/auth/reset-password', { token, newPassword }, false);
}

/**
 * Check if user is currently authenticated
 */
export { isAuthenticated, getAccessToken };

export const authService = {
  initAuth,
  register,
  login,
  logout,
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
