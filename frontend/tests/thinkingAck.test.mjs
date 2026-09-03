/**
 * The gate on playing a thinking-ack, and the rotation.
 *
 * Unlike spokenBeat, an ack plays a BUNDLED CLIP through the native module rather than sending
 * text through Hume — so there is no refused send, no turn state to collide with, and iOS voice
 * processing (the audio hub runs .videoChat) cancels it out of the mic. What is left to get wrong
 * is landing it on top of her answer, and turning a considered pause into a verbal tic.
 *
 * Run:  cd frontend && node --test tests/thinkingAck.test.mjs
 */

import test from "node:test";
import assert from "node:assert/strict";

import { ackKeysForIntent, canPlayAck, nextAckKey } from "../src/components/live/thinkingAck.ts";

const OK = {
  agentState: "thinking",
  isConnected: true,
  isSuspended: false,
  audioSuppressed: false,
  alreadyPlayedThisTurn: false,
};

test("plays while she is thinking — the whole point", () => {
  assert.equal(canPlayAck(OK), true);
});

test("never lands on top of her answer", () => {
  // The backend fires at classification (~1s) against an answer at ~5s, so this should not
  // happen — but a fast-path turn that resolved early would put the ack ON her first words,
  // which is worse than the silence it replaces.
  assert.equal(canPlayAck({ ...OK, agentState: "speaking" }), false);
});

test("listening and idle are both safe to make a sound in", () => {
  assert.equal(canPlayAck({ ...OK, agentState: "listening" }), true);
  assert.equal(canPlayAck({ ...OK, agentState: "idle" }), true);
});

test("never without a live session to play into", () => {
  assert.equal(canPlayAck({ ...OK, isConnected: false }), false);
  assert.equal(canPlayAck({ ...OK, isSuspended: true }), false);
});

test("never while audio is suppressed", () => {
  // A clip enqueued during suppression is DROPPED, not queued — it would be silently lost and
  // read as the feature simply not working.
  assert.equal(canPlayAck({ ...OK, audioSuppressed: true }), false);
});

test("one per turn — an ack is a breath, not a stutter", () => {
  assert.equal(canPlayAck({ ...OK, alreadyPlayedThisTurn: true }), false);
});

// ---------------------------------------------------------------------------
// Rotation
// ---------------------------------------------------------------------------

const KEYS = ["mm_okay", "right", "let_me_think"];

test("never selects the removed Hmm utterance", () => {
  const available = ["let_me_think", "hmm", "one_sec"];
  assert.deepEqual(ackKeysForIntent("analyze_outfit", available), ["one_sec"]);
  assert.deepEqual(ackKeysForIntent("general", available), ["let_me_think", "one_sec"]);
});

test("does not repeat until the set is exhausted", () => {
  // Six substantive turns in a sitting is ordinary; the same clip six times turns a considered
  // pause into a verbal habit.
  assert.equal(nextAckKey(KEYS, []), "mm_okay");
  assert.equal(nextAckKey(KEYS, ["mm_okay"]), "right");
  assert.equal(nextAckKey(KEYS, ["mm_okay", "right"]), "let_me_think");
});

test("cycles again rather than going silent once exhausted", () => {
  assert.equal(nextAckKey(KEYS, KEYS), "mm_okay");
});

test("deterministic, not random", () => {
  // Stable order so the behaviour is testable and two users do not get different personalities
  // by luck of the draw.
  for (let i = 0; i < 20; i++) assert.equal(nextAckKey(KEYS, ["mm_okay"]), "right");
});

test("no clips at all is 'no ack', never a throw", () => {
  assert.equal(nextAckKey([], []), null);
});
