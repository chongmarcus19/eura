/**
 * Onboarding API Service
 * Handles onboarding status, color palette analysis, and step completion.
 */

import { http } from "./client";
import type { OnboardingStatus, ColorAnalysisResponse, CaptureGuidance } from "./types";

/**
 * Get per-step onboarding completion status.
 * Used to determine if the user should see the onboarding flow.
 */
export async function getOnboardingStatus(): Promise<OnboardingStatus> {
  const response = await http.get<{ data: OnboardingStatus }>("/user/onboarding-status");
  return (response as any).data ?? response;
}

/**
 * Mark onboarding as complete. Idempotent.
 * Called when the user finishes or skips through the onboarding flow.
 *
 * `gender` is the onboarding presentation pick (the GENDER_OPTIONS id —
 * "womenswear"/"menswear"/"both-fluid", not the label). When present it's PUT as
 * the body so the backend persists it to both gender reads (convergence Cluster A);
 * absent keeps the original no-body behavior.
 */
export async function completeOnboarding(gender?: string | null): Promise<OnboardingStatus> {
  const body = gender ? { gender } : undefined;
  const response = await http.put<{ data: OnboardingStatus }>("/user/onboarding-status", body);
  return (response as any).data ?? response;
}

/**
 * Analyze a selfie to determine the user's seasonal color palette.
 * Sends the image as multipart/form-data (matching closet upload pattern).
 * Returns a tiered response: RED (rejected), YELLOW (degraded), or GREEN (clean).
 */
export async function analyzeColorPalette(imageUri: string): Promise<ColorAnalysisResponse> {
  const formData = new FormData();
  formData.append("file", {
    uri: imageUri,
    type: "image/jpeg",
    name: "selfie.jpg",
  } as any);

  return http.postForm<ColorAnalysisResponse>("/color-analysis/analyze", formData);
}

/**
 * Get capture guidance tips to show before the user takes a selfie.
 * No auth required.
 */
export async function getCaptureGuidance(): Promise<CaptureGuidance> {
  return http.get<CaptureGuidance>("/color-analysis/capture-guidance", undefined, false);
}

/**
 * Save a manually selected color palette.
 * Also marks the color palette onboarding step as completed.
 */
export async function saveColorPaletteManual(data: {
  season: string | null;
  best_colors: string[];
  avoid_colors: string[];
  undertone: string | null;
}): Promise<void> {
  await http.put("/profile/color-palette", data);
}

export const onboardingService = {
  getOnboardingStatus,
  completeOnboarding,
  analyzeColorPalette,
  getCaptureGuidance,
  saveColorPaletteManual,
};
