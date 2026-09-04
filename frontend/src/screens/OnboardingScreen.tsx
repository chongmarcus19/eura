import { AppText as Text } from "../components/ui/AppText";
import React, { useState, useEffect } from "react";
import { View, TouchableOpacity, Alert, Platform, Keyboard } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useNavigation } from "@react-navigation/native";
import { NativeStackNavigationProp } from "@react-navigation/native-stack";
import Animated, { FadeIn } from "react-native-reanimated";
import { ChevronLeft } from "lucide-react-native";
import { GoogleSignin } from "@react-native-google-signin/google-signin";
import * as AppleAuthentication from "expo-apple-authentication";
import { StatusBar } from "expo-status-bar";
import { Button } from "../components/ui/Button";
import { Input } from "../components/ui/Input";
import { HangerLoader } from "../components/ui/HangerLoader";
import { GoogleLogo } from "../components/ui/GoogleLogo";
import { LoginVideoBackdrop } from "../components/onboarding/LoginVideoBackdrop";
import { RootStackParamList } from "../types/navigation";
import { useAuth } from "../contexts/AuthContext";
import { authService } from "../services/api/auth.service";
import { onboardingService } from "../services/api/onboarding.service";
import { useTheme } from "../theme/ThemeContext";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { ONBOARDING_KEYS } from "../services/api/config";

type OnboardingNavigationProp = NativeStackNavigationProp<RootStackParamList, "Onboarding">;

/**
 * Mirrors `validate_password_strength` in backend/api/schemas.py. Kept in sync by
 * hand — if the rule changes there, change it here, because the whole point is
 * that the user reads the requirement BEFORE the request rather than getting a
 * server rejection back.
 */
const PASSWORD_RULE_TEXT = "At least 8 characters, including a letter and a number.";
const PASSWORD_MAX_BYTES = 72;

function passwordProblem(password: string): string | null {
  if (password.length < 8) return PASSWORD_RULE_TEXT;
  if (!/[a-zA-Z]/.test(password)) return PASSWORD_RULE_TEXT;
  if (!/[0-9]/.test(password)) return PASSWORD_RULE_TEXT;
  // Byte count, not length: bcrypt refuses past 72 bytes and a handful of emoji
  // clears that while staying well under 72 characters.
  //
  // Counted by hand rather than with TextEncoder. Hermes does not guarantee that
  // global, and an undefined TextEncoder throws a ReferenceError right here — in a
  // validator that runs before the try block, on an async onPress handler, which
  // means the Create Account button would silently do nothing at all.
  if (utf8ByteLength(password) > PASSWORD_MAX_BYTES) {
    return `Password must be at most ${PASSWORD_MAX_BYTES} bytes.`;
  }
  return null;
}

/** UTF-8 byte length without depending on TextEncoder. */
function utf8ByteLength(value: string): number {
  let bytes = 0;
  for (let i = 0; i < value.length; i++) {
    const code = value.charCodeAt(i);
    if (code < 0x80) bytes += 1;
    else if (code < 0x800) bytes += 2;
    else if (code >= 0xd800 && code <= 0xdbff) {
      // Surrogate pair — one 4-byte code point. Consume the low surrogate too.
      bytes += 4;
      i++;
    } else bytes += 3;
  }
  return bytes;
}

function emailProblem(email: string): string | null {
  if (!email.trim()) return "Enter your email address.";
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()))
    return "That doesn't look like an email address.";
  return null;
}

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

  // Field-level errors render under the input via Input's `error` prop. Alert was
  // the wrong surface: it covers the form, says nothing about WHICH field, and
  // reads as a system failure rather than "fix this line".
  const [fieldErrors, setFieldErrors] = useState<{
    email?: string;
    password?: string;
    name?: string;
    form?: string;
  }>({});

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

  /**
   * Holds the auth screen for a beat after a successful signup, so iOS's
   * "Save Password?" sheet lands HERE rather than on Eura's arrival.
   *
   * iOS fires that prompt when the screen carrying the credential fields goes
   * away, and enterBeats() used to navigate the instant registration returned —
   * dropping a system modal into the middle of a 5.3s first-contact ceremony, on
   * every new email account.
   *
   * This does not suppress the prompt. There is no API for that: Apple treats the
   * offer to save as the system acting for the user, not something an app may
   * silently decline, and textContentType="oneTimeCode" is a heuristic dodge that
   * current iOS no longer falls for. All we control is what is on screen when it
   * appears. So we control that.
   *
   * A timer is a guess, and a slow present can still outrun it. The reliable
   * version is a tap-gate — a "you're in" screen the user dismisses themselves, so
   * the ceremony starts on their tap and nothing races. Worth revisiting if this
   * proves flaky.
   *
   * Google and Apple sign-in skip this entirely: no password field, no prompt.
   */
  const SIGNUP_SETTLE_MS = 1000;
  const [isSettling, setIsSettling] = useState(false);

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
    const errors = {
      email: authEmail.trim() ? undefined : "Enter your email address.",
      password: authPassword ? undefined : "Enter your password.",
    };
    if (errors.email || errors.password) {
      setFieldErrors(errors);
      return;
    }
    setFieldErrors({});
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
      setFieldErrors({ form: err?.message || "Invalid email or password." });
    }
  };

  const handleRegister = async () => {
    // Check locally first. The rule is printed under the field, so failing it
    // should never cost a round-trip — and never a modal.
    const errors = {
      name: authName.trim() ? undefined : "Enter your name.",
      email: emailProblem(authEmail) ?? undefined,
      password: passwordProblem(authPassword) ?? undefined,
    };
    if (errors.name || errors.email || errors.password) {
      setFieldErrors(errors);
      return;
    }

    setFieldErrors({});
    try {
      await register({ email: authEmail, password: authPassword, name: authName });
      // Blur first — the prompt is triggered by the credential fields resigning,
      // so dismissing the keyboard starts iOS's clock while we are still on screen.
      Keyboard.dismiss();
      setIsSettling(true);
      await new Promise((resolve) => setTimeout(resolve, SIGNUP_SETTLE_MS));
      await enterBeats(); // New users always meet her
    } catch (err: any) {
      setIsSettling(false);
      // The server rejected it. Put the message on the field it belongs to when we
      // can tell, and above the button when we can't — never in an Alert that
      // covers the form the user is trying to fix.
      const message = err?.message || "Could not create account";
      if (err?.statusCode === 409) {
        setFieldErrors({ email: "An account with this email already exists." });
      } else if (/password/i.test(message)) {
        setFieldErrors({ password: message });
      } else if (/email/i.test(message)) {
        setFieldErrors({ email: message });
      } else {
        setFieldErrors({ form: message });
      }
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
      // Recent versions of the Google SDK resolve a dismissed sign-in sheet as
      // `{ type: "cancelled" }` instead of rejecting. That is an expected exit
      // path, not a missing-token failure, so leave the onboarding screen quiet.
      if (signInResult.type === "cancelled") return;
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
                  onChangeText={(text) => {
                    setAuthEmail(text);
                    if (fieldErrors.email || fieldErrors.form) setFieldErrors({});
                  }}
                  keyboardType="email-address"
                  autoCapitalize="none"
                  autoCorrect={false}
                  // Declared credential pair on LOGIN only, so Keychain autofill
                  // still works for anyone who saved a password elsewhere.
                  textContentType="username"
                  autoComplete="email"
                  error={fieldErrors.email}
                />
              </View>
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Password
                </Text>
                <Input
                  placeholder="Enter your password"
                  value={authPassword}
                  onChangeText={(text) => {
                    setAuthPassword(text);
                    if (fieldErrors.password || fieldErrors.form) setFieldErrors({});
                  }}
                  secureTextEntry
                  textContentType="password"
                  autoComplete="password"
                  error={fieldErrors.password}
                />
              </View>
              {fieldErrors.form && (
                <Text style={{ color: colors.destructive }} className="text-sm">
                  {fieldErrors.form}
                </Text>
              )}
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
                Don&apos;t have an account?{" "}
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
                <Input
                  placeholder="Enter your name"
                  value={authName}
                  onChangeText={(text) => {
                    setAuthName(text);
                    if (fieldErrors.name || fieldErrors.form) setFieldErrors({});
                  }}
                  textContentType="givenName"
                  error={fieldErrors.name}
                />
              </View>
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Email
                </Text>
                <Input
                  placeholder="Enter your email"
                  value={authEmail}
                  onChangeText={(text) => {
                    setAuthEmail(text);
                    if (fieldErrors.email || fieldErrors.form) setFieldErrors({});
                  }}
                  keyboardType="email-address"
                  autoCapitalize="none"
                  autoCorrect={false}
                  // "emailAddress", deliberately not "username". Pairing a username
                  // field with a password field is what tells iOS a credential was
                  // submitted — see the password field below.
                  textContentType="emailAddress"
                  error={fieldErrors.email}
                />
              </View>
              <View>
                <Text style={{ color: colors.foreground }} className="mb-2 font-medium">
                  Password
                </Text>
                <Input
                  placeholder="Create a password"
                  value={authPassword}
                  onChangeText={(text) => {
                    setAuthPassword(text);
                    if (fieldErrors.password || fieldErrors.form) setFieldErrors({});
                  }}
                  secureTextEntry
                  // "oneTimeCode" suppresses the iOS "Save Password?" prompt.
                  //
                  // That prompt fires when this screen unmounts — which is the exact
                  // moment enterBeats() replaces it with Main and EuraArrival starts a
                  // 5.3s first-contact ceremony. The system sheet landed on top of
                  // Eura introducing herself, on every new account.
                  //
                  // Cost: iOS never offers to save a new user's password. Forgot
                  // Password is the recovery path and is already wired above. The
                  // LOGIN fields keep proper textContentType, so autofill still works
                  // for anyone who saved a password another way.
                  textContentType="oneTimeCode"
                  error={fieldErrors.password}
                />
                {!fieldErrors.password && (
                  <Text
                    style={{ color: colors.mutedForeground, opacity: 0.7 }}
                    className="mt-2 text-sm"
                  >
                    {PASSWORD_RULE_TEXT}
                  </Text>
                )}
              </View>
              {fieldErrors.form && (
                <Text style={{ color: colors.destructive }} className="text-sm">
                  {fieldErrors.form}
                </Text>
              )}
            </View>

            <Button
              onPress={handleRegister}
              className="mt-8 rounded-full h-12"
              style={{ backgroundColor: colors.primary }}
              disabled={authLoading || isSettling}
              accessibilityLabel={authLoading || isSettling ? "Creating account" : "Create account"}
            >
              {authLoading || isSettling ? (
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
      <StatusBar style="light" />
      <LoginVideoBackdrop />
      {/* No progress bar, deliberately. A completion indicator frames onboarding
          as a gate before the product rather than as the product itself. */}
      <SafeAreaView className="flex-1">
        <Animated.View entering={FadeIn.duration(300)} className="flex-1">
          <View className="flex-1">
            <Text
              style={{
                position: "absolute",
                top: 80,
                alignSelf: "center",
                color: "#FFFFFF",
                textShadowColor: "rgba(0, 0, 0, 0.28)",
                textShadowOffset: { width: 0, height: 1 },
                textShadowRadius: 8,
              }}
              className="font-display text-4xl text-center mb-3"
              accessibilityRole="header"
            >
              Eura
            </Text>
            <View className="absolute left-6 right-6 bottom-5 gap-3">
              {/* Social login buttons */}
              <Button
                onPress={handleGoogleSignIn}
                className="rounded-full h-12"
                style={{
                  backgroundColor: "rgba(255, 255, 255, 0.96)",
                  borderWidth: 1,
                  borderColor: "rgba(255, 255, 255, 0.72)",
                }}
                disabled={authLoading}
                accessibilityLabel="Continue with Google"
              >
                <View className="flex-row items-center gap-3">
                  <GoogleLogo size={20} />
                  <Text style={{ color: "#000000" }} className="font-semibold text-base">
                    Continue with Google
                  </Text>
                </View>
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
                <View
                  className="flex-1 h-px"
                  style={{ backgroundColor: "rgba(255, 255, 255, 0.5)" }}
                />
                <Text
                  style={{ color: "rgba(255, 255, 255, 0.82)" }}
                  className="mx-4 text-sm"
                >
                  or
                </Text>
                <View
                  className="flex-1 h-px"
                  style={{ backgroundColor: "rgba(255, 255, 255, 0.5)" }}
                />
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
                  style={{ color: "rgba(255, 255, 255, 0.88)" }}
                  className="text-center"
                >
                  Already have an account?{" "}
                  <Text style={{ color: "#FFFFFF" }} className="font-semibold">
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
