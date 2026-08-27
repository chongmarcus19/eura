export type RootAuthRoute = "Onboarding" | "Main";

/**
 * Authenticated screens must not exist in the navigation tree after logout.
 * Keeping both screens registered and changing only initialRouteName/key left
 * some native navigator state parked on Main with a null user ("Guest User").
 */
export function resolveRootAuthRoute(
  isAuthenticated: boolean,
  hasCompletedOnboarding: boolean,
): RootAuthRoute {
  return isAuthenticated && hasCompletedOnboarding ? "Main" : "Onboarding";
}
