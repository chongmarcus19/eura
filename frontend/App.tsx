import "./global.css";
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  BricolageGrotesque_200ExtraLight,
  BricolageGrotesque_300Light,
  BricolageGrotesque_400Regular,
  BricolageGrotesque_500Medium,
  BricolageGrotesque_600SemiBold,
  BricolageGrotesque_700Bold,
  BricolageGrotesque_800ExtraBold,
  useFonts,
} from "@expo-google-fonts/bricolage-grotesque";
import { Righteous_400Regular } from "@expo-google-fonts/righteous";
import { StatusBar } from "expo-status-bar";
import * as SplashScreen from "expo-splash-screen";
import {
  DarkTheme as NavigationDarkTheme,
  DefaultTheme as NavigationDefaultTheme,
  NavigationContainer,
} from "@react-navigation/native";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import { Linking, Alert, AppState, AppStateStatus } from "react-native";
import * as Sentry from "@sentry/react-native";
import { ThemeProvider, useTheme } from "./src/theme/ThemeContext";
import { AuthProvider, useAuth } from "./src/contexts/AuthContext";
import { ErrorBoundary } from "./src/components/ErrorBoundary";
import { RootNavigator } from "./src/navigation/RootNavigator";
import * as pinterestService from "./src/services/api/pinterest.service";
import { warmOnboardingAssets, warmStartupSurface } from "./src/services/startupWarmup";
import { waitWithinStartupBudget } from "./src/services/startupWarmupBudget";
import { activateDailyMart, prefetchFeed } from "./src/services/api/mart.service";
import { prefetchVoiceStartup } from "./src/services/api/voice.service";

// Keep the native Eura launch screen in place while fonts and the saved session
// are restored. Calling this at module scope prevents a blank frame before React
// is ready to render the correct signed-in or signed-out route.
void SplashScreen.preventAutoHideAsync().catch(() => {});
SplashScreen.setOptions({
  duration: 250,
  fade: true,
});

const SENTRY_DSN = process.env.EXPO_PUBLIC_SENTRY_DSN;
if (SENTRY_DSN) {
  Sentry.init({
    dsn: SENTRY_DSN,
    environment: __DEV__ ? "development" : "production",
    tracesSampleRate: 0.5,
    enabled: !__DEV__,
  });
}

function AppContent() {
  const { colorScheme, colors } = useTheme();
  const { isAuthenticated, isBootstrapping, hasCompletedOnboarding } = useAuth();
  const [navigationReady, setNavigationReady] = useState(false);
  const startupWarmupStarted = useRef(false);
  const handleNavigationReady = useCallback(() => setNavigationReady(true), []);
  const appStateRef = useRef<AppStateStatus>(AppState.currentState);
  const lastMartActivationRef = useRef(0);
  const authenticatedActivationStarted = useRef(false);
  const voiceStartupStarted = useRef(false);
  const navigationTheme = React.useMemo(() => {
    const baseTheme = colorScheme === "dark" ? NavigationDarkTheme : NavigationDefaultTheme;
    return {
      ...baseTheme,
      colors: {
        ...baseTheme.colors,
        primary: colors.primary,
        background: colors.background,
        card: colors.card,
        text: colors.foreground,
        border: colors.border,
        notification: colors.destructive,
      },
    };
  }, [colorScheme, colors]);

  useEffect(() => {
    if (isBootstrapping || !navigationReady || startupWarmupStarted.current) return;
    startupWarmupStarted.current = true;

    // By this point the correct navigation tree is mounted beneath the native
    // splash. Give it a small, bounded window to prepare its first visual and,
    // for returning users, start the Mart feed/image cache.
    const returningUser = isAuthenticated && hasCompletedOnboarding;
    void waitWithinStartupBudget(warmStartupSurface(returningUser)).finally(() => {
      void SplashScreen.hideAsync().catch(() => {});
    });
  }, [hasCompletedOnboarding, isAuthenticated, isBootstrapping, navigationReady]);

  useEffect(() => {
    if (!isAuthenticated || !hasCompletedOnboarding) {
      authenticatedActivationStarted.current = false;
      return;
    }
    if (authenticatedActivationStarted.current) return;
    authenticatedActivationStarted.current = true;
    lastMartActivationRef.current = Date.now();
    void activateDailyMart()
      .then((activation) => {
        if (activation.should_prefetch_mart) return prefetchFeed();
      })
      .catch(() => {});
  }, [hasCompletedOnboarding, isAuthenticated]);

  useEffect(() => {
    if (!isAuthenticated || !hasCompletedOnboarding) {
      voiceStartupStarted.current = false;
      return;
    }
    if (voiceStartupStarted.current) return;
    voiceStartupStarted.current = true;
    // Token prefetch is always cheap and opens no Hume session. Full per-user
    // preparation remains controlled by EXPO_PUBLIC_VOICE_PREPARE_POLICY.
    void prefetchVoiceStartup().catch(() => {});
  }, [hasCompletedOnboarding, isAuthenticated]);

  useEffect(() => {
    if (!isAuthenticated || !hasCompletedOnboarding) return;
    const subscription = AppState.addEventListener("change", (nextState) => {
      const previous = appStateRef.current;
      appStateRef.current = nextState;
      if (previous !== "background" || nextState !== "active") return;
      const now = Date.now();
      if (now - lastMartActivationRef.current < 15 * 60 * 1000) return;
      lastMartActivationRef.current = now;
      void activateDailyMart()
        .then((activation) => {
          if (activation.promoted && activation.should_prefetch_mart) return prefetchFeed();
        })
        .catch(() => {});
    });
    return () => subscription.remove();
  }, [hasCompletedOnboarding, isAuthenticated]);

  // Handle deep linking for Pinterest OAuth callback
  useEffect(() => {
    const handleDeepLink = async (event: { url: string }) => {
      const { url } = event;
      console.log("Deep link received:", url);

      // Handle Pinterest callback
      if (url.includes("pinterest-success") || url.includes("pinterest-error")) {
        try {
          const result = pinterestService.handlePinterestCallback(url);

          if (result.success) {
            console.log("[App] Pinterest OAuth successful");
            // No Alert — TasteProfileScreen and PinterestStep handle the callback UX
          } else {
            Alert.alert("Pinterest Error", result.message);
          }
        } catch (error) {
          console.error("[App] Pinterest callback error:", error);
          Alert.alert("Error", "Failed to process Pinterest callback. Please try again.");
        }
      }
    };

    // Listen for incoming deep links
    const subscription = Linking.addEventListener("url", handleDeepLink);

    // Check if app was opened with a deep link
    Linking.getInitialURL()
      .then((url) => {
        if (url) {
          handleDeepLink({ url });
        }
      })
      .catch((err) => {
        console.error("[App] Failed to get initial URL:", err);
      });

    return () => {
      subscription.remove();
    };
  }, []);

  return (
    <GestureHandlerRootView style={{ flex: 1, backgroundColor: colors.background }}>
      <NavigationContainer theme={navigationTheme} onReady={handleNavigationReady}>
        <StatusBar style={colorScheme === "dark" ? "light" : "dark"} />
        <RootNavigator />
      </NavigationContainer>
    </GestureHandlerRootView>
  );
}

export default function App() {
  const [fontsLoaded, fontError] = useFonts({
    BricolageGrotesque_200ExtraLight,
    BricolageGrotesque_300Light,
    BricolageGrotesque_400Regular,
    BricolageGrotesque_500Medium,
    BricolageGrotesque_600SemiBold,
    BricolageGrotesque_700Bold,
    BricolageGrotesque_800ExtraBold,
    Righteous_400Regular,
  });

  // The bundled login video is cheap to prepare and can overlap font/session
  // restoration. If this is a returning user, the work is harmless and local.
  useEffect(() => {
    void warmOnboardingAssets();
  }, []);

  // Fall back to the system font if a font asset fails instead of leaving the
  // user stuck on the splash screen indefinitely.
  if (!fontsLoaded && !fontError) return null;

  return (
    <ErrorBoundary>
      <ThemeProvider>
        <AuthProvider>
          <AppContent />
        </AuthProvider>
      </ThemeProvider>
    </ErrorBoundary>
  );
}
