/**
 * Feedback Service
 *
 * One free-text report from Settings. The client sends what the tester wrote and
 * nothing else that matters: session identity is resolved SERVER-SIDE from the
 * authed user, because the phone only knows Hume's chatId while every transcript
 * we would read keys on the controller's own session UUID.
 *
 * `appVersion` and `platform` are sent for triage, and the backend records them
 * as client-asserted claims rather than facts — there is no way for a server to
 * know the installed build, so they are evidence, never authorization.
 */

import { Platform } from "react-native";
import Constants from "expo-constants";

import { http } from "./client";

const FEEDBACK_API = "/feedback";

export type FeedbackCategory = "coaching" | "shopping" | "voice" | "bug" | "other";

export const FEEDBACK_CATEGORIES: readonly FeedbackCategory[] = [
  "coaching",
  "shopping",
  "voice",
  "bug",
  "other",
] as const;

/** Matches the backend's cap and the DB CHECK constraint. */
export const FEEDBACK_MAX_CHARS = 2000;

export interface FeedbackResponse {
  id: string;
  /** How many of the user's recent sessions the server attached to this report. */
  sessions_attached: number;
}

export async function submitFeedback(params: {
  body: string;
  category?: FeedbackCategory | null;
}): Promise<FeedbackResponse> {
  return http.post<FeedbackResponse>(FEEDBACK_API, {
    body: params.body,
    category: params.category ?? null,
    app_version: Constants.expoConfig?.version ?? null,
    platform: Platform.OS,
  });
}
