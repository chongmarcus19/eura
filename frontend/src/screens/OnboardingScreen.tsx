import { AppText as Text } from "../components/ui/AppText";
import React, { useState } from "react";
import { View, TouchableOpacity, Alert, Platform } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useNavigation } from "@react-navigation/native";
import { NativeStackNavigationProp } from "@react-navigation/native-stack";
import Animated, { FadeInRight, FadeOutLeft, FadeIn } from "react-native-reanimated";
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
import { ColorPaletteStep } from "../components/onboarding/ColorPaletteStep";
import { StyleStep } from "../components/onboarding/StyleStep";
import { PinterestStep } from "../components/onboarding/PinterestStep";
import type { ColorAnalysisResponse } from "../services/api/types";
import { useTheme } from "../theme/ThemeContext";
import { setPreGeneratedOutfit, generateBridgeOutfit } from "../services/api/bridge.service";

type OnboardingNavigationProp = NativeStackNavigationProp<RootStackParamList, "Onboarding">;

/**
 * 3-step onboarding flow:
 *   Step 0: Welcome / Auth (login or register)
 *   Step 1: Color Palette (selfie-based analysis via GPT-4o Vision)
 *   Step 2: Style (gender presentation + aesthetic picks)
 *   Step 3: Pinterest Connection (OAuth-based style profile bootstrapping)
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

  // Auth state
  const [authMode, setAuthMode] = useState<"welcome" | "login" | "register">("welcome");
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [authName, setAuthName] = useState("");

  // Onboarding step: 0 = welcome/auth, 1 = color palette, 2 = style, 3 = pinterest
  // If already authenticated (e.g. debug mode), skip straight to step 1
  const [currentStep, setCurrentStep] = useState(() => (isAuthenticated ? 1 : 0));
  const totalOnboardingSteps = 3; // Steps 1, 2, and 3

  // Bridge: store color palette from analysis for pre-generation + nav params
  const [colorPaletteResult, setColorPaletteResult] = useState<ColorAnalysisResponse | null>(null);

  // Style screen selections
  const [selectedGender, setSelectedGender] = useState<string | null>(null);
  const [selectedAesthetics, setSelectedAesthetics] = useState<string[]>([]);

  const finishOnboarding = async () => {
    // Navigate immediately — don't block UX on network
    await setHasCompletedOnboarding(true);

    // Pass bridge params (all serializable — no Promises).
    // Pre-generated outfit Promise lives in module-level cache (bridge.service.ts).
    const bridgeParams: Record<string, any> = { fromOnboarding: true };
    if (colorPaletteResult?.season) {
      bridgeParams.colorPalette = {
        season: colorPaletteResult.season,
        undertone: colorPaletteResult.undertone,
        best_colors: colorPaletteResult.best_colors || [],
        avoid_colors: colorPaletteResult.avoid_colors || [],
        depth: colorPaletteResult.depth,
        chroma: colorPaletteResult.chroma,
      };
    }
    if (selectedGender) bridgeParams.gender = selectedGender;
    if (selectedAesthetics.length > 0) bridgeParams.aestheticPicks = selectedAesthetics;
    navigation.replace("Main", { screen: "Live", params: bridgeParams });

    // Sync server in background with retry (best-effort)
    (async () => {
      for (let attempt = 1; attempt <= 3; attempt++) {
        try {
          await onboardingService.completeOnboarding(selectedGender);
          return;
        } catch (err) {
          if (attempt < 3) await new Promise((r) => setTimeout(r, 1000 * attempt));
        }
      }
      console.warn("Onboarding server sync failed after 3 attempts — will retry on next launch");
    })();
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
          await setHasCompletedOnboarding(true);
          navigation.replace("Main", { screen: "Live" });
          return;
        }
      } catch {
        // If status check fails, show onboarding anyway
      }
      setCurrentStep(1); // Proceed to color palette step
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
      setCurrentStep(1); // New users always enter onboarding
    } catch (err: any) {
      Alert.alert("Registration Failed", err.message || "Could not create account");
    }
  };

  // --- Social auth helpers ---

  const handleSocialAuthSuccess = async (isNewUser: boolean) => {
    if (isNewUser) {
      setCurrentStep(1); // New users always enter onboarding
    } else {
      // Returning user — check onboarding status
      try {
        const status = await onboardingService.getOnboardingStatus();
        if (status.onboarding_completed) {
          await setHasCompletedOnboarding(true);
          navigation.replace("Main", { screen: "Live" });
          return;
        }
      } catch {
        // If status check fails, show onboarding anyway
      }
      setCurrentStep(1);
    }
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
      const response = await signInWithApple(credential.identityToken, fullName);
      await handleSocialAuthSuccess(response.isNewUser);
    } catch (err: any) {
      // User cancelled — code 1001
      if (err.code === "ERR_REQUEST_CANCELED") return;
      Alert.alert("Apple Sign-In Failed", err.message || "Something went wrong");
    }
  };

  // --- Onboarding step handlers ---

  const handleColorPaletteComplete = (result: ColorAnalysisResponse) => {
    setColorPaletteResult(result);
    setCurrentStep(2); // Proceed to style screen
  };

  const handleColorPaletteManual = () => {
    setCurrentStep(2); // Proceed to style screen even without palette
  };

  const handleStyleComplete = (gender: string, aestheticPicks: string[]) => {
    setSelectedGender(gender);
    setSelectedAesthetics(aestheticPicks);

    // Bridge outfit pre-generation — only if mock outfit flag is enabled.
    // Deprecated: coaching-first product skips the first_outfit phase entirely.
    // Flag mirrors usePostOnboardingBridge.MOCK_OUTFIT_ENABLED.
    const mockOutfitEnabled = process.env.EXPO_PUBLIC_BRIDGE_MOCK_OUTFIT_ENABLED === "true";
    const palette = colorPaletteResult;
    if (mockOutfitEnabled && palette?.season && palette?.best_colors) {
      setPreGeneratedOutfit(
        generateBridgeOutfit({
          color_palette: {
            season: palette.season,
            undertone: palette.undertone || "",
            best_colors: palette.best_colors || [],
            avoid_colors: palette.avoid_colors || [],
            depth: palette.depth,
            chroma: palette.chroma,
          },
          gender,
          aesthetic_picks: aestheticPicks,
          occasion: "casual",
        }),
      );
    }

    setCurrentStep(3); // Proceed to Pinterest
  };

  const handlePinterestComplete = async () => {
    await finishOnboarding();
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

  // --- Render onboarding steps ---

  const renderStep = () => {
    switch (currentStep) {
      case 0:
        // Welcome screen
        return (
          <View className="flex-1 items-center justify-center px-6">
            <Animated.View entering={FadeIn.duration(800)} className="items-center mb-8">
              <MiraOrb size="lg" state="idle" />
            </Animated.View>
            <Text
              style={{ color: colors.foreground }}
              className="font-display text-4xl text-center mb-3"
              accessibilityRole="header"
            >
              Welcome to Eura
            </Text>
            <Text style={{ color: colors.foreground }} className="text-lg text-center mb-2">
              Your AI fashion stylist
            </Text>
            <Text
              style={{ color: colors.mutedForeground, opacity: 0.7 }}
              className="text-base text-center max-w-sm mb-8"
            >
              Let's get to know you so I can help you look and feel amazing every day.
            </Text>

            <View className="w-full gap-3">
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
        );

      case 1:
        // Step 1: Color Palette
        return (
          <ColorPaletteStep
            onComplete={handleColorPaletteComplete}
            onManualSelect={handleColorPaletteManual}
          />
        );

      case 2:
        // Step 2: Style (gender + aesthetic picks)
        return <StyleStep onComplete={handleStyleComplete} onBack={() => setCurrentStep(1)} />;

      case 3:
        // Step 3: Pinterest
        return <PinterestStep onComplete={handlePinterestComplete} onSkip={finishOnboarding} />;

      default:
        return null;
    }
  };

  return (
    <View className="flex-1" style={{ backgroundColor: colors.background }}>
      {/* Progress Bar — only show during onboarding steps (1, 2, 3) */}
      {currentStep > 0 && (
        <View
          className="flex-row h-1"
          style={{ backgroundColor: colors.secondary }}
          accessibilityRole="progressbar"
          accessibilityLabel={`Step ${currentStep} of ${totalOnboardingSteps}`}
          accessibilityValue={{ min: 0, max: totalOnboardingSteps, now: currentStep }}
        >
          {Array.from({ length: totalOnboardingSteps }).map((_, i) => (
            <View
              key={i}
              className="flex-1 h-full"
              style={{ backgroundColor: i < currentStep ? colors.primary : colors.secondary }}
            />
          ))}
        </View>
      )}

      <SafeAreaView className="flex-1">
        <Animated.View
          key={currentStep}
          entering={FadeInRight.duration(300)}
          exiting={FadeOutLeft.duration(300)}
          className="flex-1"
        >
          {renderStep()}
        </Animated.View>
      </SafeAreaView>
    </View>
  );
}
