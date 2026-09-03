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
    scheme: "mira",
    ios: {
      supportsTablet: false,
      bundleIdentifier: "com.mirafashionai.mira",
      // NO buildNumber here on purpose. eas.json sets appVersionSource: "remote",
      // which makes EAS the authority — it increments the build number server-side
      // (autoIncrement is on for the production, preview and dev-standalone
      // profiles) and IGNORES this field entirely. EAS warns about it on every
      // build: "ios.buildNumber field in app config is ignored when version source
      // is set to remote". Leaving a BUILD_NUMBER env read here read as though it
      // controlled something; it controlled nothing, which is worse than absent.
      googleServicesFile,
      usesAppleSignIn: true,

      // Privacy manifest (audit S1).
      //
      // Declared here rather than in a bespoke config plugin: Expo supports
      // ios.privacyManifests natively and applies it through
      // IOSConfig.PrivacyInfo.withPrivacyInfo, which is already in the default
      // prebuild chain. NOTE that plugin is a no-op when this key is absent —
      // without it NO app-target PrivacyInfo.xcprivacy is generated at all. The
      // required-reason (NSPrivacyAccessedAPITypes) declarations live in the
      // dependency manifests, which ship their own: react-native, expo,
      // expo-asset, expo-file-system, expo-linking and
      // @react-native-async-storage. Our own target code calls none of those
      // APIs, so it declares none.
      //
      // Every entry below is traced to the code that collects it. Do not add a
      // type speculatively — an over-broad manifest is a false statement in the
      // binary just as an empty one was.
      //
      // PURPOSES matter as much as types, and this manifest under-stated them
      // until 2026-08-27. Apple defines Product Personalization as "customising
      // what the user sees, such as a list of recommended products, posts, or
      // suggestions" — a literal description of the Mart feed and of her outfit
      // suggestions. Declaring only AppFunctionality on the three inputs that
      // drive those (photos, other user content, product interaction) understated
      // it. This is not cosmetic: App Store Connect's App Privacy questionnaire is
      // cross-checked against this manifest, so the two disagreeing is a rejection.
      // Answers for that questionnaire are in docs/plans/EXTERNAL_TESTFLIGHT.md and
      // must be changed together with this block.
      privacyManifests: {
        // No ATT prompt, no IDFA, no NSUserTrackingUsageDescription anywhere in
        // the project. Nothing here is shared with a data broker.
        NSPrivacyTracking: false,
        NSPrivacyTrackingDomains: [],
        NSPrivacyAccessedAPITypes: [],
        NSPrivacyCollectedDataTypes: [
          {
            // RegisterRequest.email; the address is the account identifier.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypeEmailAddress",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
            ],
          },
          {
            // RegisterRequest.name, and credential.fullName.givenName from Sign
            // in with Apple (OnboardingScreen.tsx:202). Eura uses it to address
            // the user by name.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypeName",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
            ],
          },
          {
            // Camera frames on explicit invocation, and photos attached to a
            // text or voice turn. Segmented crops persist server-side.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypePhotosorVideos",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
              "NSPrivacyCollectedDataTypePurposeProductPersonalization",
            ],
          },
          {
            // Microphone audio streamed to Hume EVI while the orb is held.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypeAudioData",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
            ],
          },
          {
            // Conversation transcripts and stated style preferences — the taste
            // profile is built from them and persists.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypeOtherUserContent",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
              "NSPrivacyCollectedDataTypePurposeProductPersonalization",
            ],
          },
          {
            // user_id scopes every request and every stored row.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypeUserID",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
            ],
          },
          {
            // Mart impressions/taps via tracking.service and
            // mart-analytics.service, recorded against the user.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypeProductInteraction",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
              "NSPrivacyCollectedDataTypePurposeAnalytics",
              "NSPrivacyCollectedDataTypePurposeProductPersonalization",
            ],
          },
          {
            // The city or zip the user states in settings (audit F2's
            // replacement for GPS). Declared even though we never touch Core
            // Location: Apple's Coarse Location is "lower resolution than a
            // latitude and longitude with three or more decimal places", which
            // a stated city is, and it is stored against their account.
            //
            // Note this needs NO purpose string and NO permission — nothing in
            // the app asks the device where it is. F2's win stands; this is a
            // disclosure, not a capability.
            NSPrivacyCollectedDataType: "NSPrivacyCollectedDataTypeCoarseLocation",
            NSPrivacyCollectedDataTypeLinked: true,
            NSPrivacyCollectedDataTypeTracking: false,
            NSPrivacyCollectedDataTypePurposes: [
              "NSPrivacyCollectedDataTypePurposeAppFunctionality",
            ],
          },
          // NOT DECLARED, deliberately:
          //   Precise Location — never collected. No Core Location, no
          //     expo-location (removed in F2), no device query of any kind.
          //   Crash/Performance Data — Sentry is wired but INERT:
          //     App.tsx:27 gates Sentry.init on EXPO_PUBLIC_SENTRY_DSN, which is
          //     set neither in .env nor in EAS. Setting that DSN makes this
          //     manifest false — add NSPrivacyCollectedDataTypeCrashData and
          //     NSPrivacyCollectedDataTypePerformanceData at the same time.
          //   Device ID / Advertising Data — no ATT, no IDFA.
        ],
      },
      infoPlist: {
        NSCameraUsageDescription:
          "Eura needs access to your camera to help you visualize and analyze your outfits.",
        NSMicrophoneUsageDescription:
          "Eura listens while you hold the orb so she can hear your styling questions and " +
          "answer out loud. The mic is off the rest of the time.",
        NSPhotoLibraryUsageDescription:
          "Eura reads a photo you pick so she can style what you're wearing in it.",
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
      [
        "expo-splash-screen",
        {
          image: "./assets/splash-wordmark.png",
          imageWidth: 240,
          resizeMode: "contain",
          backgroundColor: "#E8E0CB",
        },
      ],
      "expo-camera",
      "expo-font",
      ["expo-audio", { enableBackgroundPlayback: false }],
      "expo-image",
      "expo-video",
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
            // Google Sign-In pulls AppCheckCore, whose non-modular transitive pods cannot be
            // integrated as static Swift libraries under Expo SDK 55 without module maps.
            extraPods: [
              { name: "GoogleUtilities", modular_headers: true },
              { name: "RecaptchaInterop", modular_headers: true },
            ],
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
