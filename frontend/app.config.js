/**
 * Expo app configuration
 * Converted from app.json to support dynamic configuration
 */

export default {
  expo: {
    name: "Mira",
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
      googleServicesFile: process.env.GOOGLE_SERVICES_PLIST || "./GoogleService-Info.plist",
      usesAppleSignIn: true,
      infoPlist: {
        NSCameraUsageDescription:
          "Eura needs access to your camera to help you visualize and analyze your outfits.",
        NSMicrophoneUsageDescription: "Eura uses your microphone for voice interaction.",
        NSSpeechRecognitionUsageDescription:
          "Eura uses speech recognition to understand your styling requests and questions.",
        NSPhotoLibraryUsageDescription:
          "Eura needs access to your photo library to add clothing items to your closet.",
        NSLocationWhenInUseUsageDescription:
          "Eura uses your location to factor in the weather — so she never suggests a linen blazer on a 40-degree day.",
        UIBackgroundModes: ["audio"],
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
      "expo-audio",
      "expo-image",
      "expo-location",
      "expo-secure-store",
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
