/**
 * When is a reference card stale?
 *
 * THE DEFECT. Marcus asked for an old-money outfit, Eura described it, the backend pushed four
 * reference cards (`stage=reference_cards | cards=4 | pushed=True`) — and the stage showed the
 * collapsed "Show 3 artifacts" button instead of the cards. Only ever reference cards; shop cards
 * were fine.
 *
 * The expiry rule was "the user transcript changed", and three things make that fire in the middle
 * of Eura's own answer:
 *
 *   - The mic stays open while she speaks (deliberately — it is what makes barge-in work). A
 *     cough, an "mm-hmm", or her voice bleeding back through produces a fresh FINAL `user_message`.
 *   - Hume's `interim` flag was never checked, and interims are on by its server-side default.
 *   - `sendUserInput` prompts count as a transcript change too.
 *
 * And the backend pushes reference cards BEFORE the words stream, on purpose ("cards are on screen
 * as she starts naming them"), which hands that window its maximum width. Shop cards escaped only
 * because the old rule was hard-coded to `kind === "reference"`.
 *
 * WHY A TURN COUNTER ALONE DOES NOT FIX IT. Filtering interims does nothing about a backchannel
 * FINAL, and nothing at this layer can tell one from a real utterance — Hume hands you a final
 * either way. The first cough would still have collapsed the cards.
 *
 * THE INVARIANT THAT HOLDS: a card created during Eura's turn cannot be expired while she is still
 * speaking that turn. Anything arriving mid-answer is a backchannel by construction, whatever the
 * transcript says. Once she stops, the next real user turn expires it normally — which is the
 * behaviour the original rule was reaching for.
 */

export interface ReferenceExpiryInput {
  /** The user-turn counter at the moment the artifact was recorded. */
  artifactTurnId: number;
  /** The user-turn counter now. */
  currentTurnId: number;
  /** Is Eura mid-utterance? */
  agentIsSpeaking: boolean;
}

export function shouldExpireReferenceArtifact({
  artifactTurnId,
  currentTurnId,
  agentIsSpeaking,
}: ReferenceExpiryInput): boolean {
  // She is still saying the thing these cards illustrate. Nothing that arrives now is a new turn,
  // no matter what Hume calls it.
  if (agentIsSpeaking) return false;
  return currentTurnId > artifactTurnId;
}
