/**
 * Expo app configuration
 * Converted from app.json to support dynamic configuration
 */

const fs = require("fs");
const path = require("path");

// ---------------------------------------------------------------------------
// Build-time preflight.
//
// EAS builds from a clean cloud checkout: frontend/.env and
// frontend/GoogleService-Info.plist are both gitignored, so neither travels with
// the build. EXPO_PUBLIC_* values are inlined into the JS bundle at build time,
// which means a missing one does not fail the build — it ships as "" and the app
// is dead on the tester's phone (empty Hume api_key => the EVI socket never
// opens; undefined iosClientId => Google sign-in throws). Fail loudly here
// instead, at config-evaluation time, before anything is compiled.
//
// Supply the values as EAS environment variables (see the `environment` key on
// each build profile in eas.json) and the plist as an EAS file secret named
// GOOGLE_SERVICES_PLIST.
// ---------------------------------------------------------------------------
const IS_EAS_BUILD = process.env.EAS_BUILD === "true";
const EAS_PROFILE = process.env.EAS_BUILD_PROFILE || "";

// Dev-client builds load JS from a local Metro server that carries its own .env,
// so they are exempt. Everything that ships a bundle is not.
const PROFILE_SHIPS_A_BUNDLE = !["development", "development-simulator"].includes(EAS_PROFILE);

// EXPO_PUBLIC_API_URL is absent from this list on purpose — config.ts falls back
// to https://api.eura.style, so an unset value is harmless.
//
// EXPO_PUBLIC_HUME_API_KEY is absent because it no longer exists (audit S5). The
// EVI socket now opens with a short-lived token minted by the backend, so the
// account key lives only in Railway and never reaches a bundle. Do not add it
// back — an EXPO_PUBLIC_* value is, by definition, shipped inside the app.
const REQUIRED_ENV = ["EXPO_PUBLIC_HUME_CONFIG_ID", "EXPO_PUBLIC_GOOGLE_IOS_CLIENT_ID"];

const googleServicesFile = process.env.GOOGLE_SERVICES_PLIST || "./GoogleService-Info.plist";

if (IS_EAS_BUILD && PROFILE_SHIPS_A_BUNDLE) {
  const missing = REQUIRED_ENV.filter((name) => !process.env[name]);

  // expo prebuild copyFileSync()s this path with no existence check, so an absent
  // plist surfaces as a bare ENOENT halfway through the iOS mods. Name it here.
  if (!fs.existsSync(path.resolve(__dirname, googleServicesFile))) {
    missing.push(`GOOGLE_SERVICES_PLIST (no file at ${googleServicesFile})`);
  }

  if (missing.length > 0) {
    throw new Error(
      [
        `EAS build profile "${EAS_PROFILE}" is missing required build-time configuration:`,
        ...missing.map((name) => `  - ${name}`),
        "",
        "These live in EAS, not in the repo (.env and GoogleService-Info.plist are gitignored).",
        "Check with:  npx eas env:list --environment <development|preview|production>",
        "             npx eas secret:list",
        "Without them the build would succeed and ship a broken app, so it stops here.",
      ].join("\n"),
    );
  }
}

export default {
  expo: {
    name: "Eura",
    slug: "mira-ios",
    version: "1.0.0",
    orientation: "portrait",
    icon: "./assets/icon.png",
    userInterfaceStyle: "automatic",
    newArchEnabled: true,
    splash: {
      image: "./assets/splash-icon.png",
      resizeMode: "contain",
      backgroundColor: "#E8E0CB",
    },
    scheme: "mira",
    ios: {
      supportsTablet: false,
      bundleIdentifier: "com.mirafashionai.mira",
      buildNumber: process.env.BUILD_NUMBER || "1",
      googleServicesFile,
      usesAppleSignIn: true,
      infoPlist: {
        NSCameraUsageDescription:
          "Eura needs access to your camera to help you visualize and analyze your outfits.",
        NSMicrophoneUsageDescription:
          "Eura listens while you hold the orb so she can hear your styling questions and " +
          "answer out loud. The mic is off the rest of the time.",
        NSPhotoLibraryUsageDescription:
          "Eura reads a photo you pick so she can style what you're wearing in it.",
        NSLocationWhenInUseUsageDescription:
          "Eura uses your location to factor in the weather — so she never suggests a linen blazer on a 40-degree day.",
        ITSAppUsesNonExemptEncryption: false,
        NSAppTransportSecurity: {
          NSAllowsLocalNetworking: true,
        },
        CFBundleURLTypes: [
          {
            CFBundleURLSchemes: ["mira"],
          },
          {
            CFBundleURLSchemes: [
              "com.googleusercontent.apps.987869880702-fs19h7vhrbe6c0snd63r5f962suu4cc8",
            ],
          },
        ],
      },
    },
    android: {
      adaptiveIcon: {
        foregroundImage: "./assets/adaptive-icon.png",
        backgroundColor: "#E8E0CB",
      },
      package: "com.mira.app",
      edgeToEdgeEnabled: true,
      predictiveBackGestureEnabled: false,
      permissions: [
        "android.permission.CAMERA",
        "android.permission.RECORD_AUDIO",
        "android.permission.MODIFY_AUDIO_SETTINGS",
      ],
    },
    web: {
      favicon: "./assets/favicon.png",
    },
    plugins: [
      "expo-camera",
      "expo-font",
      ["expo-audio", { enableBackgroundPlayback: false }],
      "expo-image",
      ["expo-secure-store", { faceIDPermission: false }],
      "expo-web-browser",
      "expo-apple-authentication",
      [
        "@react-native-google-signin/google-signin",
        {
          iosUrlScheme: "com.googleusercontent.apps.987869880702-fs19h7vhrbe6c0snd63r5f962suu4cc8",
        },
      ],
      "@sentry/react-native",
      [
        "expo-build-properties",
        {
          ios: {
            newArchEnabled: true,
            deploymentTarget: "16.0",
          },
        },
      ],
      "./modules/audio/app.plugin.js",
    ],
    extra: {
      eas: {
        projectId: "2d59e31c-4257-4787-8a6c-422c0358f2ef",
      },
    },
    owner: "miradashionai",
    runtimeVersion: {
      policy: "appVersion",
    },
    updates: {
      url: "https://u.expo.dev/2d59e31c-4257-4787-8a6c-422c0358f2ef",
    },
  },
};
