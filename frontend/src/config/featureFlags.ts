/**
 * Centralized feature flags for Eura TestFlight.
 * Flip flags here to show/hide features across the app.
 * __DEV__ override lets devs see hidden features in development builds.
 */
export const FeatureFlags = {
  /** Style Board section on Taste Profile screen */
  ENABLE_STYLE_BOARD: true,

  /** Notifications toggle on Profile screen */
  ENABLE_NOTIFICATIONS: __DEV__ || false,
} as const;
