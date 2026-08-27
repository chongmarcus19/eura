/**
 * Authentication Context
 * Provides global authentication state management
 */

import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { authService } from "../services/api/auth.service";
import { resetPrefetch } from "../services/api/mart.service";
import { ONBOARDING_KEYS, PRIVACY_KEYS } from "../services/api/config";
import { runLogoutFlow } from "./logoutFlow";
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
  /**
   * True only while the mount-time initAuth() is resolving a stored token.
   *
   * Kept separate from isLoading because RootNavigator swaps the whole
   * Stack.Navigator for a loader while this is true. Gating that on the shared
   * per-call flag unmounted OnboardingScreen mid-register, destroying authMode
   * and every field, so a failed signup silently dumped the user back on the
   * welcome screen with a blank form.
   */
  isBootstrapping: boolean;
  /** True while a login/register/social/logout call is in flight. Per-call, never at boot. */
  isLoading: boolean;
  isAuthenticated: boolean;
  error: string | null;
  hasCompletedOnboarding: boolean;
  setHasCompletedOnboarding: (value: boolean) => void;
  login: (data: LoginRequest) => Promise<void>;
  register: (data: RegisterRequest) => Promise<void>;
  signInWithGoogle: (idToken: string) => Promise<SocialAuthResponse>;
  signInWithApple: (
    identityToken: string,
    fullName?: string | null,
    authorizationCode?: string | null,
  ) => Promise<SocialAuthResponse>;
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
  const [isBootstrapping, setIsBootstrapping] = useState(true);
  // Starts false: this flag now means "an auth call is in flight", and nothing
  // is in flight at mount. Boot is isBootstrapping's job.
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hasCompletedOnboarding, setHasCompletedOnboardingState] = useState(false);
  // Async profile requests can finish after logout. They must not be allowed to
  // put the old user back into context after the local session has ended.
  const authStateEpochRef = useRef(0);

  /**
   * Wipe every device-scoped onboarding flag.
   *
   * These flags must always move together. hasCompletedOnboarding
   * gates navigation; onboardingBeatsCompleted stops the beats replaying;
   * hasSeenMiraGreeting stops the first-run welcome card. All are device-scoped,
   * so a stale one from a previous account on this device silently robs the next
   * user of onboarding — which is precisely what happened when the beats flag
   * shipped wired into none of the reset sites below.
   */
  const clearOnboardingState = useCallback(async () => {
    await AsyncStorage.multiRemove([
      ONBOARDING_KEYS.COMPLETED,
      ONBOARDING_KEYS.BEATS_PENDING,
      ONBOARDING_KEYS.BEATS_COMPLETED,
      ONBOARDING_KEYS.FIRST_SESSION_PENDING,
      ONBOARDING_KEYS.GREETING_SEEN,
      // Not an onboarding flag, but it must move with them for the same reason: it
      // is device-scoped, so leaving it set would mean the next account on this
      // device is never shown what Eura keeps from a camera read.
      PRIVACY_KEYS.CAMERA_DISCLOSURE_SEEN,
    ]);
    setHasCompletedOnboardingState(false);
  }, []);

  /**
   * Reconcile onboarding state with the server. The device flag is a CACHE; the
   * server's users.onboarding_completed_at is the truth.
   *
   * WHY THIS IS CALLED AFTER EVERY LOGIN AND NOT ONLY AT MOUNT. Onboarding used to
   * replay on every single login. logout() wipes the device flags on purpose — a
   * stale flag from the previous account on this device would rob the next user of
   * onboarding — but login() then set nothing but the user, so hasCompletedOnboarding
   * stayed false and RootNavigator sent a returning user back through onboarding.
   * The server knew all along; nobody asked it. Only a cold start repaired it,
   * because this reconciliation lived inside initAuth and nowhere else.
   *
   * `shouldApply` lets initAuth keep its mounted-guard: an in-flight request that
   * lands after unmount must not touch state.
   */
  const syncOnboardingFromServer = useCallback(
    async (shouldApply: () => boolean = () => true) => {
      if (DEBUG_ALWAYS_SHOW_ONBOARDING) {
        await clearOnboardingState();
        return;
      }
      try {
        const { onboardingService } = await import("../services/api/onboarding.service");
        const localOnboarding = await AsyncStorage.getItem(ONBOARDING_KEYS.COMPLETED);
        const localCompleted = localOnboarding === "true";
        const serverStatus = await onboardingService.getOnboardingStatus();

        if (localCompleted && !serverStatus.onboarding_completed) {
          // Local says done, server disagrees — trust local and re-sync the server.
          // Losing onboarding you already sat through is worse than repeating a write.
          if (shouldApply()) setHasCompletedOnboardingState(true);
          onboardingService.completeOnboarding().catch(() => {});
          return;
        }
        if (shouldApply()) {
          setHasCompletedOnboardingState(serverStatus.onboarding_completed);
          await AsyncStorage.setItem(
            ONBOARDING_KEYS.COMPLETED,
            JSON.stringify(serverStatus.onboarding_completed),
          );
        }
      } catch {
        // Server unreachable — fall back to whatever the device remembers.
        const onboardingStatus = await AsyncStorage.getItem(ONBOARDING_KEYS.COMPLETED);
        if (shouldApply() && onboardingStatus) {
          setHasCompletedOnboardingState(JSON.parse(onboardingStatus));
        }
      }
    },
    [clearOnboardingState],
  );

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
          await syncOnboardingFromServer(() => mounted);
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
          setIsBootstrapping(false);
        }
      }
    }

    initAuth();

    return () => {
      mounted = false;
    };
  }, []);

  const login = useCallback(
    async (data: LoginRequest) => {
      setIsLoading(true);
      setError(null);

      try {
        const response = await authService.login(data);
        setUser(response.user);
        // Ask the server whether THIS account has onboarded. Without this the flags
        // logout() just wiped stay wiped, and a returning user is sent back through
        // onboarding every single time.
        await syncOnboardingFromServer();
      } catch (err: any) {
        const message = err.message || "Login failed";
        setError(message);
        throw err;
      } finally {
        setIsLoading(false);
      }
    },
    [syncOnboardingFromServer],
  );

  const register = useCallback(
    async (data: RegisterRequest) => {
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
    },
    [clearOnboardingState],
  );

  const signInWithGoogle = useCallback(
    async (idToken: string): Promise<SocialAuthResponse> => {
      setIsLoading(true);
      setError(null);

      try {
        const response = await authService.signInWithGoogle(idToken);
        if (response.isNewUser) {
          await clearOnboardingState();
        } else {
          // Returning account — the device may have been wiped by a previous logout.
          await syncOnboardingFromServer();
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
    },
    [clearOnboardingState, syncOnboardingFromServer],
  );

  const signInWithApple = useCallback(
    async (
      identityToken: string,
      fullName?: string | null,
      authorizationCode?: string | null,
    ): Promise<SocialAuthResponse> => {
      setIsLoading(true);
      setError(null);

      try {
        const response = await authService.signInWithApple(
          identityToken,
          fullName,
          authorizationCode,
        );
        if (response.isNewUser) {
          await clearOnboardingState();
        } else {
          await syncOnboardingFromServer();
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
    [clearOnboardingState, syncOnboardingFromServer],
  );

  const logout = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    authStateEpochRef.current += 1;

    try {
      await runLogoutFlow({
        // This is deliberately synchronous and first. The server can take time
        // to revoke a token; authenticated screens must not remain mounted and
        // fire requests with that token while logout waits.
        leaveAuthenticatedUi: () => setUser(null),
        resetPrefetch,
        clearRemoteAndLocalSession: authService.logout,
        clearOnboardingState,
        reportCleanupError: (step, error) =>
          console.warn(`Logout ${step} cleanup failed; local logout still completed`, error),
      });
    } finally {
      setIsLoading(false);
    }
  }, [clearOnboardingState]);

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
    const requestEpoch = authStateEpochRef.current;

    try {
      const currentUser = await authService.getProfile();
      if (requestEpoch === authStateEpochRef.current && authService.isAuthenticated()) {
        setUser(currentUser);
      }
    } catch (err: any) {
      console.error("Error refreshing user:", err);
    }
  }, []);

  const clearError = useCallback(() => {
    setError(null);
  }, []);

  const value: AuthContextType = {
    user,
    isBootstrapping,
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
