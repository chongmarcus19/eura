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
      backgroundColor: "#F7F6F3"
    },
    scheme: "mira",
    ios: {
      supportsTablet: false,
      bundleIdentifier: "com.mirafashionai.mira",
      googleServicesFile: process.env.GOOGLE_SERVICES_PLIST || "./GoogleService-Info.plist",
      usesAppleSignIn: true,
      infoPlist: {
        NSCameraUsageDescription: "Mira needs access to your camera to help you visualize and analyze your outfits.",
        NSMicrophoneUsageDescription: "Mira uses your microphone for voice commands and 'Hey Mira' wake word detection.",
        NSSpeechRecognitionUsageDescription: "Mira uses speech recognition to understand your styling requests and questions.",
        UIBackgroundModes: ['audio'],
        ITSAppUsesNonExemptEncryption: false,
        NSAppTransportSecurity: {
          NSAllowsLocalNetworking: true,
        },
        CFBundleURLTypes: [
          {
            CFBundleURLSchemes: ["mira"]
          },
          {
            CFBundleURLSchemes: ["com.googleusercontent.apps.987869880702-fs19h7vhrbe6c0snd63r5f962suu4cc8"]
          }
        ]
      }
    },
    android: {
      adaptiveIcon: {
        foregroundImage: "./assets/adaptive-icon.png",
        backgroundColor: "#F7F6F3"
      },
      package: "com.mira.app",
      edgeToEdgeEnabled: true,
      predictiveBackGestureEnabled: false,
      permissions: [
        "android.permission.CAMERA",
        "android.permission.RECORD_AUDIO",
        "android.permission.MODIFY_AUDIO_SETTINGS"
      ]
    },
    web: {
      favicon: "./assets/favicon.png"
    },
    plugins: [
      "@livekit/react-native-expo-plugin",
      "expo-camera",
      "expo-av",
      "expo-web-browser",
      "expo-apple-authentication",
      ["@react-native-google-signin/google-signin", {
        iosUrlScheme: "com.googleusercontent.apps.987869880702-fs19h7vhrbe6c0snd63r5f962suu4cc8"
      }],
      "@sentry/react-native",
      [
        "expo-build-properties",
        {
          ios: {
            newArchEnabled: true,
            deploymentTarget: "15.1"
          }
        }
      ]
    ],
    extra: {
      eas: {
        projectId: "2d59e31c-4257-4787-8a6c-422c0358f2ef"
      }
    },
    owner: "miradashionai",
    runtimeVersion: {
      policy: "appVersion"
    },
    updates: {
      url: "https://u.expo.dev/2d59e31c-4257-4787-8a6c-422c0358f2ef"
    }
  }
};
