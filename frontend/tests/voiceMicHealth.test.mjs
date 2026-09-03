import assert from "node:assert/strict";
import test from "node:test";

import {
  MIC_ROUTE_SETTLE_MS,
  micRouteSettleDelayMs,
  shouldRearmAfterFirstPlayback,
} from "../src/hooks/voiceMicHealth.ts";

test("waits for the latest route change, not merely the original recovery request", () => {
  const requestedAt = 1_000;
  assert.equal(micRouteSettleDelayMs(requestedAt, 0, requestedAt), MIC_ROUTE_SETTLE_MS);
  assert.equal(micRouteSettleDelayMs(requestedAt, 1_250, 1_300), 250);
  assert.equal(micRouteSettleDelayMs(requestedAt, 1_250, 1_550), 0);
});

test("rearms capture after the first audible response on a live socket", () => {
  assert.equal(
    shouldRearmAfterFirstPlayback({
      alreadyRearmed: false,
      audioChunks: 2,
      socketOpen: true,
      micLive: true,
    }),
    true,
  );
});

test("does not rearm for Hume's silent greeting sentinel", () => {
  assert.equal(
    shouldRearmAfterFirstPlayback({
      alreadyRearmed: false,
      audioChunks: 0,
      socketOpen: true,
      micLive: true,
    }),
    false,
  );
});

test("rearms at most once per socket and never while muted or disconnected", () => {
  for (const state of [
    { alreadyRearmed: true, audioChunks: 2, socketOpen: true, micLive: true },
    { alreadyRearmed: false, audioChunks: 2, socketOpen: false, micLive: true },
    { alreadyRearmed: false, audioChunks: 2, socketOpen: true, micLive: false },
  ]) {
    assert.equal(shouldRearmAfterFirstPlayback(state), false);
  }
});
