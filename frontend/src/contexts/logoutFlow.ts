interface LogoutActions {
  leaveAuthenticatedUi: () => void;
  resetPrefetch: () => void;
  clearRemoteAndLocalSession: () => Promise<void>;
  clearOnboardingState: () => Promise<void>;
  reportCleanupError: (step: "session" | "onboarding", error: unknown) => void;
}

/**
 * Leave authenticated UI synchronously, then clean up independent session data.
 * Cleanup failures are reported but can never put the user back into the app.
 */
export async function runLogoutFlow(actions: LogoutActions): Promise<void> {
  actions.leaveAuthenticatedUi();
  actions.resetPrefetch();

  await Promise.all([
    actions
      .clearRemoteAndLocalSession()
      .catch((error) => actions.reportCleanupError("session", error)),
    actions
      .clearOnboardingState()
      .catch((error) => actions.reportCleanupError("onboarding", error)),
  ]);
}
