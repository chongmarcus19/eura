/**
 * Authentication Context
 * Provides global authentication state management
 */

import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { authService } from '../services/api/auth.service';
import { User, LoginRequest, RegisterRequest, StyleProfile } from '../services/api/types';

interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  error: string | null;
  hasCompletedOnboarding: boolean;
  setHasCompletedOnboarding: (value: boolean) => void;
  login: (data: LoginRequest) => Promise<void>;
  register: (data: RegisterRequest) => Promise<void>;
  logout: () => Promise<void>;
  updateProfile: (data: Partial<User>) => Promise<void>;
  updateStyleProfile: (styleProfile: StyleProfile) => Promise<void>;
  refreshUser: () => Promise<void>;
  clearError: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [hasCompletedOnboarding, setHasCompletedOnboardingState] = useState(false);

  const setHasCompletedOnboarding = useCallback(async (value: boolean) => {
    setHasCompletedOnboardingState(value);
    await AsyncStorage.setItem('hasCompletedOnboarding', JSON.stringify(value));
  }, []);

  // Initialize auth state on mount
  useEffect(() => {
    let mounted = true;

    async function initAuth() {
      try {
        const currentUser = await authService.initAuth();
        if (mounted) {
          setUser(currentUser);
        }
        // Load onboarding status
        const onboardingStatus = await AsyncStorage.getItem('hasCompletedOnboarding');
        if (mounted && onboardingStatus) {
          setHasCompletedOnboardingState(JSON.parse(onboardingStatus));
        }
      } catch (err) {
        console.error('Auth initialization error:', err);
      } finally {
        if (mounted) {
          setIsLoading(false);
        }
      }
    }

    initAuth();

    return () => {
      mounted = false;
    };
  }, []);

  const login = useCallback(async (data: LoginRequest) => {
    setIsLoading(true);
    setError(null);

    try {
      const response = await authService.login(data);
      setUser(response.user);
    } catch (err: any) {
      const message = err.message || 'Login failed';
      setError(message);
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const register = useCallback(async (data: RegisterRequest) => {
    setIsLoading(true);
    setError(null);

    try {
      const response = await authService.register(data);
      setUser(response.user);
    } catch (err: any) {
      const message = err.message || 'Registration failed';
      setError(message);
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const logout = useCallback(async () => {
    setIsLoading(true);

    try {
      await authService.logout();
      setUser(null);
    } catch (err: any) {
      console.error('Logout error:', err);
    } finally {
      setIsLoading(false);
    }
  }, []);

  const updateProfile = useCallback(async (data: Partial<User>) => {
    setError(null);

    try {
      const updatedUser = await authService.updateProfile(data);
      setUser(updatedUser);
    } catch (err: any) {
      const message = err.message || 'Profile update failed';
      setError(message);
      throw err;
    }
  }, []);

  const updateStyleProfile = useCallback(async (styleProfile: StyleProfile) => {
    setError(null);

    try {
      await authService.updateStyleProfile(styleProfile);
      // Refresh user to get updated profile
      const updatedUser = await authService.getProfile();
      setUser(updatedUser);
    } catch (err: any) {
      const message = err.message || 'Style profile update failed';
      setError(message);
      throw err;
    }
  }, []);

  const refreshUser = useCallback(async () => {
    if (!authService.isAuthenticated()) return;

    try {
      const currentUser = await authService.getProfile();
      setUser(currentUser);
    } catch (err: any) {
      console.error('Error refreshing user:', err);
    }
  }, []);

  const clearError = useCallback(() => {
    setError(null);
  }, []);

  const value: AuthContextType = {
    user,
    isLoading,
    isAuthenticated: !!user,
    error,
    hasCompletedOnboarding,
    setHasCompletedOnboarding,
    login,
    register,
    logout,
    updateProfile,
    updateStyleProfile,
    refreshUser,
    clearError,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}

export default AuthContext;
