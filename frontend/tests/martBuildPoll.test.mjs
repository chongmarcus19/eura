import { test } from "node:test";
import assert from "node:assert/strict";
import {
  MAX_BUILD_WAIT_MS,
  nextBuildPollAction,
  shouldPollAfterError,
} from "../src/utils/martBuildPoll.ts";

const T0 = 1_000_000;

test("keeps polling while the server says building, well past the old 30-poll (~2 min) cap", () => {
  const action = nextBuildPollAction({
    building: true,
    buildFailed: false,
    waitStartedAt: T0,
    now: T0 + 3 * 60 * 1000,
  });
  assert.equal(action, "poll");
});

test("the first building response starts the wait rather than timing out", () => {
  assert.equal(
    nextBuildPollAction({ building: true, buildFailed: false, waitStartedAt: null, now: T0 }),
    "poll",
  );
});

test("the server's verdict ends the wait: a drop, or build_failed", () => {
  assert.equal(
    nextBuildPollAction({ building: false, buildFailed: false, waitStartedAt: T0, now: T0 + 1 }),
    "done",
  );
  assert.equal(
    nextBuildPollAction({ building: false, buildFailed: true, waitStartedAt: T0, now: T0 + 1 }),
    "failed",
  );
});

test("only a wall-clock safety net times the wait out", () => {
  assert.equal(
    nextBuildPollAction({
      building: true,
      buildFailed: false,
      waitStartedAt: T0,
      now: T0 + MAX_BUILD_WAIT_MS,
    }),
    "timeout",
  );
});

test("a retry after a timeout starts a fresh wait (anchor reset to null) and polls again", () => {
  // MartScreen clears the anchor on retryBuild; the decision then sees a brand-new wait.
  assert.equal(
    nextBuildPollAction({
      building: true,
      buildFailed: false,
      waitStartedAt: null,
      now: T0 + 10 * MAX_BUILD_WAIT_MS,
    }),
    "poll",
  );
});

test("a network error mid-build keeps polling; outside a build it does not", () => {
  assert.equal(shouldPollAfterError(T0, T0 + 30_000), true);
  assert.equal(shouldPollAfterError(null, T0), false);
  assert.equal(shouldPollAfterError(T0, T0 + MAX_BUILD_WAIT_MS), false);
});
