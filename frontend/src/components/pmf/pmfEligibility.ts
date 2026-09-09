/**
 * Should this viewer see the PMF survey right now?
 *
 * A PLAIN MODULE, NOT A HOOK, on purpose. Every suite in frontend/tests tests exactly this
 * shape — decision logic lifted out of the component, exercised with hand-rolled fakes —
 * because the component itself needs a renderer and this does not.
 *
 * TWO GATES, AND THEY ANSWER DIFFERENT QUESTIONS.
 *
 *   The SERVER decides whether this user is due: session 5 or day 14, whichever comes
 *   first, and never twice. That has to be server-side — useHumeEVI already records the
 *   rule that a client-asserted session count is a hint and not a fact, because a
 *   reinstall resets it. The backend owns it once user_id resolves.
 *
 *   The DEVICE decides whether now is the moment: not mid-session, and not a second time
 *   in this install. It is a convenience gate, not the guarantee — the guarantee is
 *   UNIQUE(user_id) in the database.
 *
 * The local key is USER-SCOPED (`pmfSurveySeen:<userId>`), following MartScreen's
 * martIntroSeen. Two accounts on one device each get their own ask, and it deliberately
 * sits outside ONBOARDING_KEYS so logout does not clear it.
 */

export const pmfSurveySeenKey = (userId: string) => `pmfSurveySeen:${userId}`;

/** The shape `GET /pmf/eligibility` returns. */
export interface PmfEligibility {
  eligible: boolean;
  answered: boolean;
  sessions: number;
}

export interface PmfPresentInput {
  /** What the server said. `null` = not asked yet, or the call failed. */
  serverEligible: boolean | null;
  /** What this device remembers. `null` = still reading AsyncStorage. */
  seenLocally: boolean | null;
  /** True while a voice session is live. */
  sessionActive: boolean;
  /** False until auth has resolved a user. */
  hasUser: boolean;
}

/**
 * True only when every gate agrees. Undecided reads as NO.
 *
 * The asymmetry is deliberate and it is the whole safety property: the survey is asked
 * ONCE for the life of an account, so a wrongly-shown prompt spends the only chance we
 * get, while a wrongly-withheld one is shown at the next hang-up. Anything unknown —
 * storage still loading, the eligibility call not back, auth mid-flight — therefore
 * withholds rather than proceeds.
 */
export function shouldPresentPmfSurvey(input: PmfPresentInput): boolean {
  const { serverEligible, seenLocally, sessionActive, hasUser } = input;
  if (!hasUser) return false;
  if (sessionActive) return false; // never mid-conversation — the concession to #223
  if (serverEligible !== true) return false; // null (unknown) and false both withhold
  if (seenLocally !== false) return false; // null (still reading) withholds too
  return true;
}
