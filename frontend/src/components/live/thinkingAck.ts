/**
 * When may the phone play a thinking-ack, and which one?
 *
 * WHY ACKS EXIST. A coaching turn measured 5,171ms median / 7,530ms p90, and ~94% of that is
 * model time. Streaming is blocked in both directions and the classifier sits at its model's
 * floor, so the wait cannot be shortened — only covered. A stylist doesn't answer instantly
 * either; they say "mm, okay" and think. Four seconds of SILENCE reads as broken.
 *
 * HOW THIS DIFFERS FROM spokenBeat. A shop beat speaks Eura's words THROUGH HUME via
 * `sendAssistantInput`, which is why its gate is so careful: Hume never acknowledges that it
 * spoke, a badly-timed beat is Eura talking over the user, and a refused one is silence —
 * indistinguishable from here. An ack plays a BUNDLED CLIP through the native audio module
 * instead. Hume is not involved, so none of those failure modes apply: no send to be refused,
 * no turn state to collide with, and the audio hub's `.videoChat` mode means iOS voice
 * processing cancels it out of the mic, so it cannot be heard as a barge-in.
 *
 * WHAT IS STILL LEFT TO GET WRONG, and what each condition protects:
 *
 *   agentState !== "speaking"   She is not already talking. The backend fires the ack at
 *                               classification (~1s) against an answer at ~5s, so this should
 *                               never be true — but a fast-path turn that resolved early would
 *                               make the ack land ON her answer, which is worse than silence.
 *   connected && !suspended     There is a live session to play into at all.
 *   !audioSuppressed            A clip enqueued during suppression is DROPPED, not queued —
 *                               it would be silently lost and read as the feature not working.
 *   one per turn                An ack is a breath, not a stutter. Keyed on the turn, not a
 *                               timer, so a duplicate sidecar frame cannot double it.
 *
 * The backend already decided whether this TURN deserves an ack (substantive intent, not the
 * session's first turn — see controller/ack_transport.py). Nothing here re-litigates that;
 * these conditions are only about whether the phone can make a sound right now.
 */

export interface AckGateInput {
  agentState: string;
  isConnected: boolean;
  isSuspended: boolean;
  audioSuppressed: boolean;
  alreadyPlayedThisTurn: boolean;
}

export function canPlayAck({
  agentState,
  isConnected,
  isSuspended,
  audioSuppressed,
  alreadyPlayedThisTurn,
}: AckGateInput): boolean {
  if (alreadyPlayedThisTurn) return false;
  if (!isConnected || isSuspended) return false;
  if (audioSuppressed) return false;
  // "speaking" is the one state an ack must never land in. Every other state — thinking,
  // listening, idle — is a turn in flight or a lull, and both are safe to make a sound in.
  if (agentState === "speaking") return false;
  return true;
}

/**
 * Pick the next ack, never repeating until the set is exhausted.
 *
 * ONE CLIP REPEATED IS A TIC. Six substantive turns in a sitting is ordinary, and hearing the
 * same "Mm, okay." six times turns a considered pause into a verbal habit — the exact failure
 * the phrase-suppression rules exist to prevent in her spoken copy. Rotation is deterministic
 * (stable key order, not Math.random) so the behaviour is testable and so two users do not get
 * different personalities by luck.
 *
 * Returns null when there are no clips at all, which the caller treats as "no ack" — the
 * silence we already have, never a throw.
 */
export function nextAckKey(keys: readonly string[], usedKeys: readonly string[]): string | null {
  if (keys.length === 0) return null;
  const unused = keys.filter((k) => !usedKeys.includes(k));
  // Exhausted — start the cycle again rather than going quiet for the rest of the session.
  return (unused.length > 0 ? unused : keys)[0] ?? null;
}
