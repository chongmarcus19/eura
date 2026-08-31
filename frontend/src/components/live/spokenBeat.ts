/**
 * When may the phone speak on Eura's behalf?
 *
 * WHY THE PHONE SPEAKS AT ALL. A cold SerpAPI query is genuinely 7-9s. She says her bridge line
 * ("Let me pull a few options. One sec.") and then, until the results arrive, nothing — which on
 * device reads as a freeze rather than a search. The backend cannot fill that gap: Hume
 * concatenates a whole CLM stream into ONE TTS utterance, so a second spoken beat cannot come from
 * a turn that is already speaking. `sendAssistantInput` is the only frame that speaks our text
 * without a CLM round-trip, and it is sent from here.
 *
 * WHY THIS IS THE RISKY PART. `sendAssistantInput` returns a socket-open boolean and nothing else
 * — Hume never acknowledges that it spoke. A beat that lands badly is not an error, it is Eura
 * talking over the user; a beat that is refused is silence. Both look identical from here, so the
 * gate has to be right by construction rather than by observation.
 *
 * THE CONDITIONS, and what each one is actually protecting against:
 *
 *   agentState === "listening"   She is not mid-utterance, and Hume is not closing a turn. Git
 *                               history (73912bf2 -> 7d358590) records assistant_input being
 *                               refused while a turn is closing, which is why this is not merely
 *                               "connected".
 *   connected && !suspended     There is a socket to speak into.
 *   !audioSuppressed            A beat sent during suppression is DROPPED, not queued — it would
 *                               be silently lost and read as Hume ignoring us.
 *   quiet for QUIET_MS          The residual risk. "listening" means Hume has not declared a user
 *                               turn, NOT that the user is silent — end-of-turn detection is what
 *                               produces user_message, so someone 200ms into a sentence still
 *                               looks like "listening" from here. A recent transcript change is
 *                               the only evidence available that they are mid-thought.
 *   not already spoken          One beat per search. A loop is more chances to collide and reads
 *                               as nervous.
 */

/** How long after the last transcript movement before we assume the user has actually stopped. */
export const BEAT_QUIET_MS = 1500;

/** How long into a pending search the progress beat fires. */
export const BEAT_DELAY_MS = 6000;

export interface BeatGateInput {
  agentState: string;
  isConnected: boolean;
  isSuspended: boolean;
  audioSuppressed: boolean;
  /** ms since the user transcript last changed. Infinity when it never has. */
  msSinceUserSpoke: number;
  alreadySpoken: boolean;
}

export function canSpeakBeat({
  agentState,
  isConnected,
  isSuspended,
  audioSuppressed,
  msSinceUserSpoke,
  alreadySpoken,
}: BeatGateInput): boolean {
  if (alreadySpoken) return false;
  if (!isConnected || isSuspended) return false;
  if (audioSuppressed) return false;
  // Not "thinking" (a turn is in flight) and not "speaking" (she is mid-utterance).
  if (agentState !== "listening") return false;
  return msSinceUserSpoke >= BEAT_QUIET_MS;
}
