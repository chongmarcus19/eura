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
  forgotPassword,
  resetPassword,
  isAuthenticated,
};

export default authService;
