/**
 * The gate on speaking for Eura.
 *
 * `sendAssistantInput` returns a socket-open boolean and nothing else — Hume never acknowledges
 * that it spoke. So a beat that lands badly is Eura talking over the user, a beat that is refused
 * is silence, and both look identical from the app. The gate has to be right by construction.
 *
 * Run:  cd frontend && node --test tests/spokenBeat.test.mjs
 */

import test from "node:test";
import assert from "node:assert/strict";

import { canSpeakBeat, BEAT_QUIET_MS } from "../src/components/live/spokenBeat.ts";

const OK = {
  agentState: "listening",
  isConnected: true,
  isSuspended: false,
  audioSuppressed: false,
  msSinceUserSpoke: 5000,
  alreadySpoken: false,
};

test("speaks when she is idle and the user has been quiet", () => {
  assert.equal(canSpeakBeat(OK), true);
});

test("never while she is mid-utterance", () => {
  assert.equal(canSpeakBeat({ ...OK, agentState: "speaking" }), false);
});

test("never while a turn is in flight", () => {
  // "thinking" is what `user_message` sets, and it holds for the whole controller turn — which is
  // why the beat delay has to outlast the peek window, or the gate is simply never open.
  assert.equal(canSpeakBeat({ ...OK, agentState: "thinking" }), false);
});

test("never right after the user spoke", () => {
  // THE RESIDUAL RISK. "listening" means Hume has not DECLARED a user turn, not that the user is
  // silent — end-of-turn detection is what produces user_message, so someone 200ms into a
  // sentence still looks idle from here. Recent transcript movement is the only evidence
  // available that they are mid-thought.
  assert.equal(canSpeakBeat({ ...OK, msSinceUserSpoke: BEAT_QUIET_MS - 1 }), false);
  assert.equal(canSpeakBeat({ ...OK, msSinceUserSpoke: BEAT_QUIET_MS }), true);
});

test("never while audio output is suppressed", () => {
  // A beat sent during suppression is DROPPED, not queued — it would vanish and read as Hume
  // ignoring us, which is the one failure mode that looks like a bug in the wrong place.
  assert.equal(canSpeakBeat({ ...OK, audioSuppressed: true }), false);
});

test("never without a socket", () => {
  assert.equal(canSpeakBeat({ ...OK, isConnected: false }), false);
  assert.equal(canSpeakBeat({ ...OK, isSuspended: true }), false);
});

test("one beat per search", () => {
  assert.equal(canSpeakBeat({ ...OK, alreadySpoken: true }), false);
});

test("alreadySpoken wins over everything else", () => {
  // Cheapest check first: a second beat is worse than a missed one.
  assert.equal(
    canSpeakBeat({ ...OK, alreadySpoken: true, agentState: "listening", msSinceUserSpoke: 60000 }),
    false,
  );
});
