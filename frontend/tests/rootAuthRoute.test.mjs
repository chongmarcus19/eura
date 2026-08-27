import assert from "node:assert/strict";
import test from "node:test";

import { resolveRootAuthRoute } from "../src/navigation/rootAuthRoute.ts";

test("signed-out state exposes only onboarding", () => {
  assert.equal(resolveRootAuthRoute(false, false), "Onboarding");
  assert.equal(resolveRootAuthRoute(false, true), "Onboarding");
});

test("authenticated users enter Main only after onboarding", () => {
  assert.equal(resolveRootAuthRoute(true, false), "Onboarding");
  assert.equal(resolveRootAuthRoute(true, true), "Main");
});
