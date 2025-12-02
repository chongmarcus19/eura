/**
 * =============================================================================
 * MIRA AUTHENTICATION API SERVICE
 * =============================================================================
 * 
 * Handles all authentication-related API calls including:
 * - User registration
 * - User login
 * - Password reset
 * - Token refresh
 * - Profile management
 * 
 * BACKEND ENDPOINTS REQUIRED:
 * - POST /api/auth/register - Create new user account
 * - POST /api/auth/login - Authenticate user
 * - POST /api/auth/logout - Invalidate user session
 * - POST /api/auth/refresh - Refresh access token
 * - POST /api/auth/forgot-password - Request password reset
 * - POST /api/auth/reset-password - Reset password with token
 * - GET /api/users/profile - Get current user profile
 * - PUT /api/users/profile - Update user profile
 * - PUT /api/users/preferences - Update user preferences
 * - DELETE /api/users/account - Delete user account
 * 
 * =============================================================================
 */

import { apiClient, setAuthTokens, logout as clearAuth, createFormData } from './config';
import type {
  ApiResponse,
  User,
  UserPreferences,
  LoginRequest,
  RegisterRequest,
  AuthResponse,
  ForgotPasswordRequest,
  ResetPasswordRequest,
} from '../../types/api.types';

// =============================================================================
// AUTHENTICATION ENDPOINTS
// =============================================================================

/**
 * Register a new user account
 * 
 * POST /api/auth/register
 * 
 * Request Body:
 * {
 *   "email": "user@example.com",
 *   "password": "securePassword123",
 *   "name": "John Doe"
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "user": { ...User },
 *     "tokens": {
 *       "accessToken": "eyJhbG...",
 *       "refreshToken": "eyJhbG...",
 *       "expiresIn": 3600
 *     }
 *   }
 * }
 * 
 * Error Responses:
 * - 400: Validation error (invalid email, weak password)
 * - 409: Email already exists
 */
export const register = async (data: RegisterRequest): Promise<AuthResponse> => {
  const response = await apiClient.post<ApiResponse<AuthResponse>>('/auth/register', data);
  
  if (response.data.success) {
    const { accessToken, refreshToken } = response.data.data.tokens;
    setAuthTokens(accessToken, refreshToken);
  }
  
  return response.data.data;
};

/**
 * Login with email and password
 * 
 * POST /api/auth/login
 * 
 * Request Body:
 * {
 *   "email": "user@example.com",
 *   "password": "securePassword123"
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "user": { ...User },
 *     "tokens": {
 *       "accessToken": "eyJhbG...",
 *       "refreshToken": "eyJhbG...",
 *       "expiresIn": 3600
 *     }
 *   }
 * }
 * 
 * Error Responses:
 * - 401: Invalid credentials
 * - 403: Account locked/disabled
 */
export const login = async (data: LoginRequest): Promise<AuthResponse> => {
  const response = await apiClient.post<ApiResponse<AuthResponse>>('/auth/login', data);
  
  if (response.data.success) {
    const { accessToken, refreshToken } = response.data.data.tokens;
    setAuthTokens(accessToken, refreshToken);
  }
  
  return response.data.data;
};

/**
 * Logout current user
 * 
 * POST /api/auth/logout
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Successfully logged out"
 * }
 */
export const logout = async (): Promise<void> => {
  try {
    await apiClient.post('/auth/logout');
  } finally {
    clearAuth();
  }
};

/**
 * Request password reset email
 * 
 * POST /api/auth/forgot-password
 * 
 * Request Body:
 * {
 *   "email": "user@example.com"
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Password reset email sent"
 * }
 * 
 * Note: Always returns success even if email doesn't exist (security)
 */
export const forgotPassword = async (data: ForgotPasswordRequest): Promise<void> => {
  await apiClient.post('/auth/forgot-password', data);
};

/**
 * Reset password with token from email
 * 
 * POST /api/auth/reset-password
 * 
 * Request Body:
 * {
 *   "token": "reset-token-from-email",
 *   "newPassword": "newSecurePassword123"
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Password successfully reset"
 * }
 * 
 * Error Responses:
 * - 400: Invalid or expired token
 * - 400: Password doesn't meet requirements
 */
export const resetPassword = async (data: ResetPasswordRequest): Promise<void> => {
  await apiClient.post('/auth/reset-password', data);
};

// =============================================================================
// USER PROFILE ENDPOINTS
// =============================================================================

/**
 * Get current user's profile
 * 
 * GET /api/users/profile
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "uuid",
 *     "email": "user@example.com",
 *     "name": "John Doe",
 *     "avatarUrl": "https://...",
 *     "preferences": { ...UserPreferences },
 *     "stats": {
 *       "totalItems": 48,
 *       "totalOutfits": 24,
 *       "favoriteItems": 12,
 *       "scheduledOutfits": 5,
 *       "miraConversations": 156
 *     },
 *     "createdAt": "2024-01-15T10:30:00Z",
 *     "updatedAt": "2024-11-15T14:22:00Z"
 *   }
 * }
 */
export const getProfile = async (): Promise<User> => {
  const response = await apiClient.get<ApiResponse<User>>('/users/profile');
  return response.data.data;
};

/**
 * Update current user's profile
 * 
 * PUT /api/users/profile
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body (partial update supported):
 * {
 *   "name": "Jane Doe",
 *   "email": "newemail@example.com"
 * }
 * 
 * For avatar upload, use multipart/form-data:
 * - name: string (optional)
 * - avatar: File (optional)
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...User }
 * }
 */
export const updateProfile = async (
  data: Partial<Pick<User, 'name' | 'email'>>,
  avatarFile?: File
): Promise<User> => {
  let response;
  
  if (avatarFile) {
    const formData = createFormData(data, 'avatar', avatarFile);
    response = await apiClient.put<ApiResponse<User>>('/users/profile', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  } else {
    response = await apiClient.put<ApiResponse<User>>('/users/profile', data);
  }
  
  return response.data.data;
};

/**
 * Update user preferences (from onboarding or profile settings)
 * 
 * PUT /api/users/preferences
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "ageRange": "25-34",
 *   "gender": "Woman",
 *   "stylePersonality": ["Minimalist", "Classic"],
 *   "favoriteColors": ["Black", "White", "Beige"],
 *   "patterns": ["Solid", "Stripes"],
 *   "bodyType": "Athletic",
 *   "fitPreference": "Relaxed",
 *   "occasions": ["Work", "Casual", "Date Night"],
 *   "budget": "Mid-Range",
 *   "comfortStyleBalance": 60,
 *   "sustainability": "Somewhat",
 *   "fashionIcons": "Zendaya, Harry Styles",
 *   "voiceActivationEnabled": true,
 *   "notificationsEnabled": true,
 *   "darkModeEnabled": false
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...UserPreferences }
 * }
 */
export const updatePreferences = async (
  preferences: Partial<UserPreferences>
): Promise<UserPreferences> => {
  const response = await apiClient.put<ApiResponse<UserPreferences>>(
    '/users/preferences',
    preferences
  );
  return response.data.data;
};

/**
 * Get user preferences
 * 
 * GET /api/users/preferences
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...UserPreferences }
 * }
 */
export const getPreferences = async (): Promise<UserPreferences> => {
  const response = await apiClient.get<ApiResponse<UserPreferences>>('/users/preferences');
  return response.data.data;
};

/**
 * Complete onboarding with all preferences
 * 
 * POST /api/users/onboarding
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "name": "John Doe",
 *   "ageRange": "25-34",
 *   "gender": "Man",
 *   "stylePersonality": ["Classic", "Minimalist"],
 *   "favoriteColors": ["Navy", "Gray", "White"],
 *   "patterns": ["Solid", "Stripes"],
 *   "bodyType": "Athletic",
 *   "fitPreference": "Fitted",
 *   "occasions": ["Work", "Casual"],
 *   "budget": "Mid-Range",
 *   "comfortStyleBalance": 50,
 *   "sustainability": "Somewhat",
 *   "fashionIcons": "Ryan Gosling",
 *   "requestCameraPermission": true,
 *   "requestMicrophonePermission": true
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": { ...User },
 *   "message": "Onboarding completed successfully"
 * }
 */
export const completeOnboarding = async (
  data: Partial<UserPreferences> & { 
    name?: string;
    requestCameraPermission?: boolean;
    requestMicrophonePermission?: boolean;
  }
): Promise<User> => {
  const response = await apiClient.post<ApiResponse<User>>('/users/onboarding', data);
  return response.data.data;
};

/**
 * Delete user account
 * 
 * DELETE /api/users/account
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "password": "currentPassword123",
 *   "confirmation": "DELETE"
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Account successfully deleted"
 * }
 */
export const deleteAccount = async (password: string): Promise<void> => {
  await apiClient.delete('/users/account', {
    data: { password, confirmation: 'DELETE' },
  });
  clearAuth();
};

/**
 * Check if email is available
 * 
 * GET /api/auth/check-email?email=user@example.com
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "available": true
 *   }
 * }
 */
export const checkEmailAvailability = async (email: string): Promise<boolean> => {
  const response = await apiClient.get<ApiResponse<{ available: boolean }>>(
    `/auth/check-email?email=${encodeURIComponent(email)}`
  );
  return response.data.data.available;
};

// =============================================================================
// AUTH SERVICE OBJECT
// =============================================================================

export const AuthService = {
  register,
  login,
  logout,
  forgotPassword,
  resetPassword,
  getProfile,
  updateProfile,
  updatePreferences,
  getPreferences,
  completeOnboarding,
  deleteAccount,
  checkEmailAvailability,
};

export default AuthService;
