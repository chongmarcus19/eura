/**
 * Centralized feature flags for Eura TestFlight.
 * Flip flags here to show/hide features across the app.
 * __DEV__ override lets devs see hidden features in development builds.
 */
export const FeatureFlags = {
  /** Style Board section on Taste Profile screen */
  ENABLE_STYLE_BOARD: __DEV__ || false,

  /** LiveKit video rendering in Live screen */
  USE_LIVEKIT_VIDEO: true,

  /** "Hey Eura" voice activation toggle on Profile screen */
  ENABLE_VOICE_ACTIVATION: __DEV__ || false,

  /** Notifications toggle on Profile screen */
  ENABLE_NOTIFICATIONS: __DEV__ || false,
} as const;
