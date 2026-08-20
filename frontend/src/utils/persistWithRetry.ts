/**
 * persistWithRetry — background write with bounded retry.
 *
 * Extracted from the loop OnboardingScreen.finishOnboarding used to inline for
 * the gender write. Beat 3 now has two writes to make and both matter: if the
 * chips are dropped, session 2's opener has nothing to reference and the
 * product's proof-of-memory claim fails silently, with no error anyone sees.
 *
 * Never throws — callers fire this and move on. A final failure is logged
 * loudly precisely because nothing downstream will notice it.
 */
export async function persistWithRetry(
  label: string,
  write: () => Promise<unknown>,
  attempts = 3,
): Promise<boolean> {
  for (let attempt = 1; attempt <= attempts; attempt++) {
    try {
      await write();
      return true;
    } catch (err) {
      if (attempt < attempts) {
        // Linear backoff, matching the cadence finishOnboarding already used.
        await new Promise((r) => setTimeout(r, 1000 * attempt));
      } else {
        console.error(
          `[onboarding] ${label} failed after ${attempts} attempts — this data is now lost for this session`,
          err,
        );
      }
    }
  }
  return false;
}
