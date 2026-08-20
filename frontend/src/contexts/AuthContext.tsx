/**
 * Authentication Context
 * Provides global authentication state management
 */

import React, { createContext, useContext, useState, useEffect, useCallback } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { authService } from "../services/api/auth.service";
import { resetPrefetch } from "../services/api/mart.service";
import { ONBOARDING_KEYS } from "../services/api/config";
import {
  User,
  LoginRequest,
  RegisterRequest,
  StyleProfile,
  SocialAuthResponse,
} from "../services/api/types";

// Debug onboarding flag — only active in dev builds, never in production
const DEBUG_ALWAYS_SHOW_ONBOARDING = __DEV__ && false;

interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  error: string | null;
  hasCompletedOnboarding: boolean;
  setHasCompletedOnboarding: (value: boolean) => void;
  login: (data: LoginRequest) => Promise<void>;
  register: (data: RegisterRequest) => Promise<void>;
  signInWithGoogle: (idToken: string) => Promise<SocialAuthResponse>;
  signInWithApple: (identityToken: string, fullName?: string | null) => Promise<SocialAuthResponse>;
  logout: () => Promise<void>;
  deleteAccount: () => Promise<void>;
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

  /**
   * Wipe every device-scoped onboarding flag.
   *
   * There are two, and they must always move together. hasCompletedOnboarding
   * gates navigation; onboardingBeatsCompleted stops the beats replaying. Both
   * are device-scoped, so a stale one from a previous account on this device
   * silently robs the next user of onboarding — which is precisely what happened
   * when the beats flag shipped wired into none of the reset sites below.
   */
  const clearOnboardingState = useCallback(async () => {
    await AsyncStorage.multiRemove([
      ONBOARDING_KEYS.COMPLETED,
      ONBOARDING_KEYS.BEATS_PENDING,
      ONBOARDING_KEYS.BEATS_COMPLETED,
    ]);
    setHasCompletedOnboardingState(false);
  }, []);

  const setHasCompletedOnboarding = useCallback(async (value: boolean) => {
    setHasCompletedOnboardingState(value);
    await AsyncStorage.setItem(ONBOARDING_KEYS.COMPLETED, JSON.stringify(value));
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

        // Check server-side onboarding status if authenticated
        if (currentUser) {
          if (DEBUG_ALWAYS_SHOW_ONBOARDING) {
            // Debug mode: always show onboarding. Must clear the BEATS flag too —
            // clearing only hasCompletedOnboarding lands you on the auth screen and
            // then skips Beats 2-5, which makes the escape hatch useless for the
            // one thing anyone flips it to test.
            await clearOnboardingState();
          } else {
            try {
              const { onboardingService } = await import("../services/api/onboarding.service");
              const localOnboarding = await AsyncStorage.getItem(ONBOARDING_KEYS.COMPLETED);
              const localCompleted = localOnboarding === "true";
              const serverStatus = await onboardingService.getOnboardingStatus();

              if (localCompleted && !serverStatus.onboarding_completed) {
                // Local says done but server disagrees — trust local, re-sync server
                if (mounted) setHasCompletedOnboardingState(true);
                onboardingService.completeOnboarding().catch(() => {});
              } else if (mounted) {
                setHasCompletedOnboardingState(serverStatus.onboarding_completed);
                await AsyncStorage.setItem(
                  ONBOARDING_KEYS.COMPLETED,
                  JSON.stringify(serverStatus.onboarding_completed),
                );
              }
            } catch {
              // Fall back to local storage if server check fails
              const onboardingStatus = await AsyncStorage.getItem(ONBOARDING_KEYS.COMPLETED);
              if (mounted && onboardingStatus) {
                setHasCompletedOnboardingState(JSON.parse(onboardingStatus));
              }
            }
          }
        } else {
          // Not authenticated — load from local storage
          const onboardingStatus = await AsyncStorage.getItem(ONBOARDING_KEYS.COMPLETED);
          if (mounted && onboardingStatus) {
            setHasCompletedOnboardingState(JSON.parse(onboardingStatus));
          }
        }
      } catch (err) {
        console.error("Auth initialization error:", err);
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
      const message = err.message || "Login failed";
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
      // New account — always reset onboarding flags so stale AsyncStorage
      // from a previous account on this device doesn't skip onboarding.
      await clearOnboardingState();
      setUser(response.user);
    } catch (err: any) {
      const message = err.message || "Registration failed";
      setError(message);
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const signInWithGoogle = useCallback(async (idToken: string): Promise<SocialAuthResponse> => {
    setIsLoading(true);
    setError(null);

    try {
      const response = await authService.signInWithGoogle(idToken);
      if (response.isNewUser) {
        await clearOnboardingState();
      }
      setUser(response.user);
      return response;
    } catch (err: any) {
      const message = err.message || "Google sign-in failed";
      setError(message);
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const signInWithApple = useCallback(
    async (identityToken: string, fullName?: string | null): Promise<SocialAuthResponse> => {
      setIsLoading(true);
      setError(null);

      try {
        const response = await authService.signInWithApple(identityToken, fullName);
        if (response.isNewUser) {
          await clearOnboardingState();
        }
        setUser(response.user);
        return response;
      } catch (err: any) {
        const message = err.message || "Apple sign-in failed";
        setError(message);
        throw err;
      } finally {
        setIsLoading(false);
      }
    },
    [],
  );

  const logout = useCallback(async () => {
    setIsLoading(true);

    try {
      await authService.logout();
      await clearOnboardingState();
      resetPrefetch();
      setUser(null);
    } catch (err: any) {
      console.error("Logout error:", err);
    } finally {
      setIsLoading(false);
    }
  }, []);

  const deleteAccount = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    try {
      await authService.deleteAccount();
      await clearOnboardingState();
      resetPrefetch();
      setUser(null);
    } catch (err: any) {
      const message = err.message || "Account deletion failed";
      setError(message);
      throw err;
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
      const message = err.message || "Profile update failed";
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
      const message = err.message || "Style profile update failed";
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
      console.error("Error refreshing user:", err);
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
    signInWithGoogle,
    signInWithApple,
    logout,
    deleteAccount,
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
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}

export default AuthContext;
