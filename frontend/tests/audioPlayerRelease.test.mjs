import { test } from "node:test";
import assert from "node:assert/strict";
import { releaseNativePlayer, RELEASE_DRAIN_MS } from "../src/utils/audioPlayerRelease.ts";

function fakePlayer() {
  const calls = [];
  return { calls, pause: () => calls.push("pause"), remove: () => calls.push("remove") };
}

test("a naturally finished clip is not paused or freed until it drains", () => {
  const player = fakePlayer();
  const scheduled = [];
  releaseNativePlayer(player, true, (cb, ms) => scheduled.push({ cb, ms }));
  assert.deepEqual(player.calls, []);
  assert.equal(scheduled.length, 1);
  assert.ok(scheduled[0].ms >= 250, "drain window must cover Bluetooth output latency");
  assert.equal(scheduled[0].ms, RELEASE_DRAIN_MS);
  scheduled[0].cb();
  assert.deepEqual(player.calls, ["remove"]);
});

test("an interrupted clip is paused and freed immediately", () => {
  const player = fakePlayer();
  releaseNativePlayer(player, false, () => assert.fail("must not defer an interruption"));
  assert.deepEqual(player.calls, ["pause", "remove"]);
});

test("a native player that already died does not throw", () => {
  const dead = {
    pause: () => {
      throw new Error("released");
    },
    remove: () => {
      throw new Error("released");
    },
  };
  assert.doesNotThrow(() => releaseNativePlayer(dead, false));
  let deferred;
  releaseNativePlayer(dead, true, (cb) => {
    deferred = cb;
  });
  assert.doesNotThrow(() => deferred());
});
