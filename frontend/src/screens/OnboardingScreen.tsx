import { AppText as Text } from "../components/ui/AppText";
import React, { useState, useEffect } from "react";
import { View, TouchableOpacity, Alert, Platform } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useNavigation } from "@react-navigation/native";
import { NativeStackNavigationProp } from "@react-navigation/native-stack";
import Animated, { FadeIn } from "react-native-reanimated";
import { ChevronLeft } from "lucide-react-native";
import { GoogleSignin } from "@react-native-google-signin/google-signin";
import * as AppleAuthentication from "expo-apple-authentication";
import { Button } from "../components/ui/Button";
import { Input } from "../components/ui/Input";
import { HangerLoader } from "../components/ui/HangerLoader";
import { MiraOrb } from "../components/MiraOrb";
import { RootStackParamList } from "../types/navigation";
import { useAuth } from "../contexts/AuthContext";
import { authService } from "../services/api/auth.service";
import { onboardingService } from "../services/api/onboarding.service";
import { useTheme } from "../theme/ThemeContext";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { ONBOARDING_KEYS } from "../services/api/config";

type OnboardingNavigationProp = NativeStackNavigationProp<RootStackParamList, "Onboarding">;

/**
 * Beat 1 — sign in. The only moment in onboarding where Eura doesn't exist yet.
 *
 * This used to be a 4-step wizard (auth -> selfie palette -> style -> Pinterest).
 * Beats 2-5 now run as an overlay on LiveScreen, so everything past auth left
 * this file. The selfie/palette step is deferred to a post-session-1 deepener —
 * ColorPaletteStep still exists and is still used by ColorPaletteScreen.
 *
 * Auth is first because Eura has no anonymous mode: memory, taste identity and
 * the closet all write against a stable user_id from turn one.
 */
export function OnboardingScreen() {
  const navigation = useNavigation<OnboardingNavigationProp>();
  const {
    login,
    register,
    signInWithGoogle,
    signInWithApple,
    isLoading: authLoading,
    isAuthenticated,
    setHasCompletedOnboarding,
  } = useAuth();
  const { colors } = useTheme();

  // RootNavigator lands an authenticated-but-unfinished user here. The wizard
  // used to catch that by seeding currentStep to 1; with the steps gone there is
  // nothing on this screen for them, so hand straight over to the beats.
  useEffect(() => {
    if (isAuthenticated) {
      void enterBeats();
    }
    // Mount-only: the auth handlers below already navigate on their own.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Auth state
  const [authMode, setAuthMode] = useState<"welcome" | "login" | "register">("welcome");
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [authName, setAuthName] = useState("");

  /**
   * Hand off to Beats 2-5, which run on the Live screen.
   *
   * hasCompletedOnboarding flips here rather than at the end of the beats
   * because it gates navigation, and the beats need to be ON Live to run. The
   * beats guard their own replay with a separate storage flag, so a cold kill
   * mid-beat resumes instead of skipping them forever.
   *
   * Gender is no longer written here — it's collected in Beat 3, which persists
   * it (with retry) alongside the chips.
   */
  const enterBeats = async () => {
    // Storage, not the nav param, is what LiveScreen gates on. The param is kept
    // as a fast path but is no longer load-bearing: params handed to a nested tab
    // navigator through replace() were not reaching LiveScreen's useRoute(), so
    // new users sailed past Beats 2-5 onto a bare Live screen.
    await AsyncStorage.setItem(ONBOARDING_KEYS.BEATS_PENDING, "true");
    await setHasCompletedOnboarding(true);
    navigation.replace("Main", { screen: "Live", params: { onboardingBeats: true } });
  };

  /** Returning user who already finished: straight to Live, no beats. */
  const skipToLive = async () => {
    await AsyncStorage.removeItem(ONBOARDING_KEYS.BEATS_PENDING);
    await setHasCompletedOnboarding(true);
    navigation.replace("Main", { screen: "Live" });
  };

  // Forgot password with in-flight guard
  const [forgotLoading, setForgotLoading] = useState(false);
  const handleForgotPassword = async () => {
    if (!authEmail.trim()) {
      Alert.alert(
        "Enter your email",
        "Please enter your email address first, then tap Forgot Password.",
      );
      return;
    }
    if (forgotLoading) return;
    setForgotLoading(true);
    await authService.forgotPassword(authEmail.trim()).catch(() => {});
    setForgotLoading(false);
    Alert.alert("Check your email", `Reset link sent to ${authEmail.trim()}`);
  };

  // --- Auth handlers ---

  const handleLogin = async () => {
    if (!authEmail || !authPassword) {
      Alert.alert("Error", "Please enter email and password");
      return;
    }
    try {
      await login({ email: authEmail, password: authPassword });
      // Check server-side onboarding status
      try {
        const status = await onboardingService.getOnboardingStatus();
        if (status.onboarding_completed) {
          await skipToLive();
          return;
        }
      } catch {
        // If status check fails, run the beats anyway — a second viewing is
        // cheaper than a user who never meets her.
      }
      await enterBeats();
    } catch (err: any) {
      Alert.alert("Login Failed", err.message || "Invalid credentials");
    }
  };

  const handleRegister = async () => {
    if (!authEmail || !authPassword || !authName) {
      Alert.alert("Error", "Please fill in all fields");
      return;
    }
    try {
      await register({ email: authEmail, password: authPassword, name: authName });
      await enterBeats(); // New users always meet her
    } catch (err: any) {
      Alert.alert("Registration Failed", err.message || "Could not create account");
    }
  };

  // --- Social auth helpers ---

  const handleSocialAuthSuccess = async (isNewUser: boolean) => {
    if (isNewUser) {
      await enterBeats();
      return;
    }
    // Returning user — check onboarding status
    try {
      const status = await onboardingService.getOnboardingStatus();
      if (status.onboarding_completed) {
        await skipToLive();
        return;
      }
    } catch {
      // If status check fails, run the beats anyway.
    }
    await enterBeats();
  };

  const handleGoogleSignIn = async () => {
    if (authLoading) return;
    try {
      GoogleSignin.configure({
        iosClientId: process.env.EXPO_PUBLIC_GOOGLE_IOS_CLIENT_ID,
      });
      const signInResult = await GoogleSignin.signIn();
      const idToken = signInResult.data?.idToken;
      if (!idToken) {
        Alert.alert("Error", "Could not get Google ID token");
        return;
      }
      const response = await signInWithGoogle(idToken);
      await handleSocialAuthSuccess(response.isNewUser);
    } catch (err: any) {
      if (err.code === "SIGN_IN_CANCELLED" || err.code === "12501") return;
      Alert.alert("Google Sign-In Failed", err.message || "Something went wrong");
    }
  };

  const handleAppleSignIn = async () => {
    try {
      const credential = await AppleAuthentication.signInAsync({
        requestedScopes: [
          AppleAuthentication.AppleAuthenticationScope.FULL_NAME,
          AppleAuthentication.AppleAuthenticationScope.EMAIL,
        ],
      });
      if (!credential.identityToken) {
        Alert.alert("Error", "Could not get Apple identity token");
        return;
      }
      const fullName = credential.fullName?.givenName ?? null;
      // Pass the authorization code through: the backend trades it for a refresh
      // token so deleting the account can unlink Eura from the user's Apple ID
      // (audit F5). Apple only hands it out here, and only once.
      const response = await signInWithApple(
        credential.identityToken,
        fullName,
        credential.authorizationCode,
      );
      await handleSocialAuthSuccess(response.isNewUser);
    } catch (err: any) {
      // User cancelled — code 1001
      if (err.code === "ERR_REQUEST_CANCELED") return;
      Alert.alert("Apple Sign-In Failed", err.message || "Something went wrong");
    }
  };

  // --- Render auth screens ---

  if (authMode === "login") {
    return (
      <View className="flex-1" style={{ backgroundColor: colors.background }}>
        <SafeAreaView className="flex-1">
          <View className="flex-1 px-6 pt-8">
            <TouchableOpacity
              onPress={() => setAuthMode("welcome")}
              className="mb-6"
              accessibilityRole="button"
              accessibilityLabel="Go back"
            >
              <ChevronLeft size={24} color={colors.foreground} />
            </TouchableOpacity>
            <Text
              style={{ color: colors.foreground }}
              className="font-display text-3xl mb-2"
              accessibilityRole="header"
            >
              Welcome back
            </Text>
            <Text
              style={{ color: colors.mutedForeground, opacity: 0.7 }}
              className="text-base mb-8"
            >
              Sign in to continue
            </Text>

            <View className="gap-4">
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Email
                </Text>
                <Input
                  placeholder="Enter your email"
                  value={authEmail}
                  onChangeText={setAuthEmail}
                  keyboardType="email-address"
                  autoCapitalize="none"
                />
              </View>
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Password
                </Text>
                <Input
                  placeholder="Enter your password"
                  value={authPassword}
                  onChangeText={setAuthPassword}
                  secureTextEntry
                />
              </View>
            </View>

            <TouchableOpacity
              onPress={handleForgotPassword}
              disabled={forgotLoading}
              className="mt-2 self-end"
              accessibilityRole="button"
              accessibilityLabel="Forgot password"
            >
              <Text style={{ color: colors.primary }} className="text-sm font-medium">
                {forgotLoading ? "Sending..." : "Forgot Password?"}
              </Text>
            </TouchableOpacity>

            <Button
              onPress={handleLogin}
              className="mt-4 rounded-full h-12"
              style={{ backgroundColor: colors.primary }}
              disabled={authLoading}
              accessibilityLabel={authLoading ? "Signing in" : "Sign in"}
            >
              {authLoading ? (
                <HangerLoader size={20} color={colors.primaryForeground} />
              ) : (
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="font-semibold text-base"
                >
                  Sign In
                </Text>
              )}
            </Button>

            <TouchableOpacity
              onPress={() => setAuthMode("register")}
              className="mt-4"
              accessibilityRole="link"
              accessibilityLabel="Don't have an account? Sign up"
            >
              <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-center">
                Don't have an account?{" "}
                <Text style={{ color: colors.primary }} className="font-medium">
                  Sign up
                </Text>
              </Text>
            </TouchableOpacity>
          </View>
        </SafeAreaView>
      </View>
    );
  }

  if (authMode === "register") {
    return (
      <View className="flex-1" style={{ backgroundColor: colors.background }}>
        <SafeAreaView className="flex-1">
          <View className="flex-1 px-6 pt-8">
            <TouchableOpacity
              onPress={() => setAuthMode("welcome")}
              className="mb-6"
              accessibilityRole="button"
              accessibilityLabel="Go back"
            >
              <ChevronLeft size={24} color={colors.foreground} />
            </TouchableOpacity>
            <Text
              style={{ color: colors.foreground }}
              className="font-display text-3xl mb-2"
              accessibilityRole="header"
            >
              Create account
            </Text>
            <Text
              style={{ color: colors.mutedForeground, opacity: 0.7 }}
              className="text-base mb-8"
            >
              Join Eura to get started
            </Text>

            <View className="gap-4">
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Name
                </Text>
                <Input placeholder="Enter your name" value={authName} onChangeText={setAuthName} />
              </View>
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Email
                </Text>
                <Input
                  placeholder="Enter your email"
                  value={authEmail}
                  onChangeText={setAuthEmail}
                  keyboardType="email-address"
                  autoCapitalize="none"
                />
              </View>
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Password
                </Text>
                <Input
                  placeholder="Create a password"
                  value={authPassword}
                  onChangeText={setAuthPassword}
                  secureTextEntry
                />
              </View>
            </View>

            <Button
              onPress={handleRegister}
              className="mt-8 rounded-full h-12"
              style={{ backgroundColor: colors.primary }}
              disabled={authLoading}
              accessibilityLabel={authLoading ? "Creating account" : "Create account"}
            >
              {authLoading ? (
                <HangerLoader size={20} color={colors.primaryForeground} />
              ) : (
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="font-semibold text-base"
                >
                  Create Account
                </Text>
              )}
            </Button>

            <TouchableOpacity
              onPress={() => setAuthMode("login")}
              className="mt-4"
              accessibilityRole="link"
              accessibilityLabel="Already have an account? Sign in"
            >
              <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-center">
                Already have an account?{" "}
                <Text style={{ color: colors.primary }} className="font-medium">
                  Sign in
                </Text>
              </Text>
            </TouchableOpacity>
          </View>
        </SafeAreaView>
      </View>
    );
  }

  // --- Render ---

  return (
    <View className="flex-1" style={{ backgroundColor: colors.background }}>
      {/* No progress bar, deliberately. A completion indicator frames onboarding
          as a gate before the product rather than as the product itself. */}
      <SafeAreaView className="flex-1">
        <Animated.View entering={FadeIn.duration(300)} className="flex-1">
          <View className="flex-1 items-center justify-center px-6">
            <Animated.View entering={FadeIn.duration(800)} className="items-center mb-8">
              <MiraOrb size="lg" state="idle" />
            </Animated.View>
            <Text
              style={{ color: colors.foreground }}
              className="font-display text-4xl text-center mb-3"
              accessibilityRole="header"
            >
              Eura
            </Text>
            <View className="w-full gap-3 mt-5">
              {/* Social login buttons */}
              <Button
                onPress={handleGoogleSignIn}
                className="rounded-full h-12"
                style={{ backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border }}
                disabled={authLoading}
                accessibilityLabel="Continue with Google"
              >
                <Text style={{ color: colors.foreground }} className="font-semibold text-base">
                  Continue with Google
                </Text>
              </Button>

              {Platform.OS === "ios" && (
                <AppleAuthentication.AppleAuthenticationButton
                  buttonType={AppleAuthentication.AppleAuthenticationButtonType.CONTINUE}
                  buttonStyle={AppleAuthentication.AppleAuthenticationButtonStyle.BLACK}
                  cornerRadius={9999}
                  style={{ height: 48, width: "100%" }}
                  onPress={handleAppleSignIn}
                />
              )}

              {/* Divider */}
              <View className="flex-row items-center my-1">
                <View className="flex-1 h-px" style={{ backgroundColor: colors.border }} />
                <Text
                  style={{ color: colors.mutedForeground, opacity: 0.7 }}
                  className="mx-4 text-sm"
                >
                  or
                </Text>
                <View className="flex-1 h-px" style={{ backgroundColor: colors.border }} />
              </View>

              {/* Email auth buttons */}
              <Button
                onPress={() => setAuthMode("register")}
                className="rounded-full h-12"
                style={{ backgroundColor: colors.primary }}
                accessibilityLabel="Create Account"
              >
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="font-semibold text-base"
                >
                  Create Account
                </Text>
              </Button>
              <TouchableOpacity
                onPress={() => setAuthMode("login")}
                className="mt-1"
                accessibilityRole="link"
                accessibilityLabel="Already have an account? Log In"
              >
                <Text
                  style={{ color: colors.mutedForeground, opacity: 0.7 }}
                  className="text-center"
                >
                  Already have an account?{" "}
                  <Text style={{ color: colors.primary }} className="font-medium">
                    Log In
                  </Text>
                </Text>
              </TouchableOpacity>
            </View>
          </View>
        </Animated.View>
      </SafeAreaView>
    </View>
  );
}
