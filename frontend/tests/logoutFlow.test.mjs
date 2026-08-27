import assert from "node:assert/strict";
import test from "node:test";

import { runLogoutFlow } from "../src/contexts/logoutFlow.ts";

function deferred() {
  let resolve;
  const promise = new Promise((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

test("authenticated UI exits before asynchronous cleanup settles", async () => {
  const cleanup = deferred();
  const calls = [];

  const logout = runLogoutFlow({
    leaveAuthenticatedUi: () => calls.push("leave-ui"),
    resetPrefetch: () => calls.push("reset-prefetch"),
    clearRemoteAndLocalSession: async () => {
      calls.push("session-started");
      await cleanup.promise;
      calls.push("session-finished");
    },
    clearOnboardingState: async () => calls.push("onboarding-cleared"),
    reportCleanupError: () => assert.fail("cleanup should not fail"),
  });

  assert.deepEqual(calls, ["leave-ui", "reset-prefetch", "session-started", "onboarding-cleared"]);
  cleanup.resolve();
  await logout;
  assert.equal(calls.at(-1), "session-finished");
});

test("cleanup failures cannot reverse local logout", async () => {
  const calls = [];
  const errors = [];

  await runLogoutFlow({
    leaveAuthenticatedUi: () => calls.push("leave-ui"),
    resetPrefetch: () => calls.push("reset-prefetch"),
    clearRemoteAndLocalSession: async () => {
      throw new Error("offline");
    },
    clearOnboardingState: async () => {
      throw new Error("storage unavailable");
    },
    reportCleanupError: (step) => errors.push(step),
  });

  assert.deepEqual(calls, ["leave-ui", "reset-prefetch"]);
  assert.deepEqual(errors.sort(), ["onboarding", "session"]);
});
