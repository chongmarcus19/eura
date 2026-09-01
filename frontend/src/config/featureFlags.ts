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

  /** Item-specific Mart rationale; hidden until seasonal/context accuracy is release-ready. */
  ENABLE_MART_DETAIL_RATIONALE: false,

  /** Generic starter-mode copy; hidden until "essential" is meaningfully classified. */
  ENABLE_MART_WARDROBE_ESSENTIAL: false,

  /** Default-off TestFlight experiment; requires signed-off Octave copy + device AEC gate. */
  ENABLE_FIRST_TURN_ACKNOWLEDGMENT: false,
} as const;
