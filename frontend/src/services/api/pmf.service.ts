/**
 * PMF Survey Service — the Sean Ellis question, asked once per user.
 *
 * ONE POST CARRIES BOTH FIELDS. An earlier design wrote the row on the three-way answer
 * and sent the free text as a second call; the backend's `ON CONFLICT (user_id) DO
 * NOTHING` would have swallowed that second call in silence, and the most valuable answer
 * in the instrument would have vanished behind a 200. Skip submits with a null.
 *
 * Eligibility is a SERVER call, not a local computation — see pmfEligibility.ts.
 */

import { http } from "./client";

const PMF_API = "/pmf";

export type DisappointmentLevel = "very" | "somewhat" | "not";

/** Matches the backend cap and the DB CHECK constraint. */
export const PMF_MAX_ALTERNATIVE_CHARS = 1000;

export interface PmfEligibilityResponse {
  eligible: boolean;
  answered: boolean;
  sessions: number;
}

export interface PmfSubmitResponse {
  /** False when the user had already answered — a repeat is a 200, not an error. */
  stored: boolean;
}

export async function getPmfEligibility(): Promise<PmfEligibilityResponse> {
  return http.get<PmfEligibilityResponse>(`${PMF_API}/eligibility`);
}

export async function submitPmfSurvey(params: {
  level: DisappointmentLevel;
  alternative?: string | null;
}): Promise<PmfSubmitResponse> {
  const alternative = params.alternative?.trim();
  return http.post<PmfSubmitResponse>(PMF_API, {
    disappointment_level: params.level,
    // Empty and whitespace-only both mean "skipped", and null is how that is recorded —
    // an empty string would read as an answer in every query the backend runs.
    alternative_text: alternative ? alternative : null,
  });
}
