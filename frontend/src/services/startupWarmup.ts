import AsyncStorage from "@react-native-async-storage/async-storage";
import { Asset } from "expo-asset";
import { ONBOARDING_KEYS } from "./api/config";
import { activateDailyMart, prefetchFeed } from "./api/mart.service";

const LOGIN_VIDEO = require("../../assets/login-video/eura-login-loop.mp4");

let onboardingAssetPromise: Promise<void> | null = null;
let resolveOnboardingVisual: (() => void) | null = null;
const onboardingVisualReady = new Promise<void>((resolve) => {
  resolveOnboardingVisual = resolve;
});

export function markOnboardingVisualReady(): void {
  resolveOnboardingVisual?.();
  resolveOnboardingVisual = null;
}

export function warmOnboardingAssets(): Promise<void> {
  if (!onboardingAssetPromise) {
    onboardingAssetPromise = Asset.loadAsync([LOGIN_VIDEO])
      .then(() => undefined)
      .catch(() => undefined);
  }
  return onboardingAssetPromise;
}

function afterNextPaint(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

async function warmReturningUser(): Promise<void> {
  try {
    // An account partway through authored onboarding is already routed to Main,
    // but the Mart drop must not start before Beat 3 records clothing gender.
    const beatsPending = await AsyncStorage.getItem(ONBOARDING_KEYS.BEATS_PENDING);
    if (beatsPending === "true") return;
  } catch {
    // Prefetch is only an optimization. The backend still validates readiness.
  }
  const activation = await activateDailyMart();
  if (activation.should_prefetch_mart) await prefetchFeed();
}

export async function warmStartupSurface(returningUser: boolean): Promise<void> {
  const routeWarmup = returningUser
    ? warmReturningUser()
    : Promise.all([warmOnboardingAssets(), onboardingVisualReady]).then(() => undefined);

  await Promise.all([afterNextPaint(), routeWarmup]);
}
