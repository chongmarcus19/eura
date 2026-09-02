/**
 * API Configuration for Mira Backend
 */

import { Platform } from "react-native";

// Determine the API base URL based on environment
const getApiBaseUrl = (): string => {
  // Check for environment variable (from .env or EAS build)
  const envUrl = process.env.EXPO_PUBLIC_API_URL;
  if (envUrl) {
    return envUrl;
  }

  // Default to Railway production backend
  const defaultUrl = "https://api.eura.style";
  return defaultUrl;
};

// Backend API base URL
export const API_BASE_URL = getApiBaseUrl();

// API request timeout in milliseconds.
//
// 120s, not 60s (board #488). A text turn with a photo now WAITS for the reasoning fork — the user
// gets one complete answer instead of a placeholder they have to prompt past — and that fork costs
// ~42s mean / ~50s max wall-clock today (measured, board #474/#490), with no head-start to hide it
// behind the way the voice path has. At 60s the slow tail landed on the ceiling and the user got a
// network error after a minute of waiting, which is strictly worse than a slow answer. Raise this
// back down as reasoner latency comes down (the Kimi-for-B probe is aimed at exactly that).
export const API_TIMEOUT = 120000;

// Default headers for API requests
export const DEFAULT_HEADERS = {
  "Content-Type": "application/json",
  Accept: "application/json",
  "ngrok-skip-browser-warning": "true", // Skip ngrok browser warning
};

// Storage keys for persisting auth tokens
export const STORAGE_KEYS = {
  ACCESS_TOKEN: "mira_access_token",
  REFRESH_TOKEN: "mira_refresh_token",
  USER: "mira_user",
} as const;

// Device-scoped onboarding flags. BOTH must be cleared together whenever an
// account changes on this device — see AuthContext.clearOnboardingState.
//
// They are listed here rather than next to their consumers because the failure
// mode is a flag that gets added without being wired into every reset site, and
// that is exactly how the beats stopped firing for new users: BEATS_COMPLETED
// was written on completion and cleared nowhere, so the first person to finish
// onboarding on a device silently consumed it for everyone after them.
export const ONBOARDING_KEYS = {
  COMPLETED: "hasCompletedOnboarding",
  // Set when auth hands off to the beats, cleared when they finish. This is what
  // makes them run — NOT the nav param, which has to survive a replace() into a
  // nested tab navigator and evidently does not.
  BEATS_PENDING: "onboardingBeatsPending",
  BEATS_COMPLETED: "onboardingBeatsCompleted",
  // Set as onboarding hands off to the first live conversation.
  // Removed only when the user intentionally ends that call, so a cold app close
  // returns them to the dedicated orb stage instead of dropping them into Home.
  FIRST_SESSION_PENDING: "onboardingFirstSessionPending",
  // The first-run "Hi, I'm Eura" welcome card on LiveScreen. It predates the beats
  // and was reading its own raw string, which is how it stayed outside every reset
  // site — the same shape of bug as the beats flag before it moved in here.
  // Onboarding IS meeting her, so the beats set this on the way out.
  GREETING_SEEN: "hasSeenMiraGreeting",
} as const;

/**
 * Device-scoped privacy flags. Separate from ONBOARDING_KEYS because these are not
 * onboarding — a user who onboarded long ago still has to be shown a disclosure the
 * first time the behaviour it describes can happen.
 *
 * They clear on logout alongside the onboarding flags (AuthContext.clearOnboardingState),
 * and that is load-bearing rather than tidiness: these keys are device-scoped, so a flag
 * left behind by the previous account on this device would mean the NEXT person is never
 * told what Eura keeps from a photo.
 */
export const PRIVACY_KEYS = {
  // Keep the stored value stable: this began as a camera-only notice, but now covers every photo
  // Eura is explicitly shown. Existing acknowledgements remain valid because the retained-data
  // behaviour and disclosure copy did not change.
  PHOTO_DISCLOSURE_SEEN: "hasSeenCameraDisclosure",
} as const;
