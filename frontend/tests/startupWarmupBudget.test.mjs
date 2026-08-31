import assert from "node:assert/strict";
import test from "node:test";

import { waitWithinStartupBudget } from "../src/services/startupWarmupBudget.ts";

test("startup gate leaves as soon as warmup completes", async () => {
  let completed = false;
  const warmup = Promise.resolve().then(() => {
    completed = true;
  });

  await waitWithinStartupBudget(warmup, 1_000);
  assert.equal(completed, true);
});

test("startup gate cannot be held indefinitely by backend work", async () => {
  const neverSettles = new Promise(() => {});
  const startedAt = Date.now();

  await waitWithinStartupBudget(neverSettles, 10);

  assert.ok(Date.now() - startedAt < 250);
});

test("failed optional warmup cannot block or reject app launch", async () => {
  await assert.doesNotReject(() =>
    waitWithinStartupBudget(Promise.reject(new Error("offline")), 1_000),
  );
});
