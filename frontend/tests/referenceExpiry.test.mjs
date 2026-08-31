/**
 * Reference cards must survive Eura's own turn.
 *
 * Device session, 2026-08-31: Marcus asked for an old-money outfit, the backend pushed four
 * reference cards, and the stage showed the collapsed "Show 3 artifacts" control instead of the
 * cards. The expiry rule was "the user transcript changed", which fires mid-answer for three
 * reasons that are not a new user turn.
 *
 * Run:  cd frontend && node --test tests/referenceExpiry.test.mjs
 */

import test from "node:test";
import assert from "node:assert/strict";

import { shouldExpireReferenceArtifact } from "../src/components/live/referenceExpiry.ts";

test("cards from the current turn stay", () => {
  assert.equal(
    shouldExpireReferenceArtifact({ artifactTurnId: 3, currentTurnId: 3, agentIsSpeaking: false }),
    false,
  );
});

test("cards from a previous turn go once she has stopped", () => {
  assert.equal(
    shouldExpireReferenceArtifact({ artifactTurnId: 2, currentTurnId: 3, agentIsSpeaking: false }),
    true,
  );
});

test("THE COUGH: nothing expires while she is still speaking", () => {
  // The mic stays open while she talks, so a cough arrives as a genuine FINAL user_message and
  // bumps the turn counter. Filtering interims does not help — nothing at that layer can tell a
  // backchannel final from a real one. This clause is what actually closes the defect.
  assert.equal(
    shouldExpireReferenceArtifact({ artifactTurnId: 3, currentTurnId: 4, agentIsSpeaking: true }),
    false,
  );
});

test("a backlog of coughs still cannot expire her own cards", () => {
  assert.equal(
    shouldExpireReferenceArtifact({ artifactTurnId: 3, currentTurnId: 9, agentIsSpeaking: true }),
    false,
  );
});

test("the same cards expire as soon as she finishes and the turn really has moved on", () => {
  const args = { artifactTurnId: 3, currentTurnId: 4 };
  assert.equal(shouldExpireReferenceArtifact({ ...args, agentIsSpeaking: true }), false);
  assert.equal(shouldExpireReferenceArtifact({ ...args, agentIsSpeaking: false }), true);
});

test("a stale counter never expires a newer card", () => {
  // Defensive: ids are monotonic, but an out-of-order render must not drop a fresh card.
  assert.equal(
    shouldExpireReferenceArtifact({ artifactTurnId: 5, currentTurnId: 4, agentIsSpeaking: false }),
    false,
  );
});
