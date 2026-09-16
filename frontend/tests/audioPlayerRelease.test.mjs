import { test } from "node:test";
import assert from "node:assert/strict";
import { releaseNativePlayer, RELEASE_DRAIN_MS } from "../src/utils/audioPlayerRelease.ts";

function fakePlayer() {
  const calls = [];
  return { calls, pause: () => calls.push("pause"), remove: () => calls.push("remove") };
}

function fakeClock() {
  const timers = new Map();
  let id = 0;
  return {
    schedule: (cb, ms) => {
      timers.set(++id, { cb, ms });
      return id;
    },
    cancel: (handle) => timers.delete(handle),
    run: () => {
      const due = [...timers.values()];
      timers.clear();
      due.forEach((t) => t.cb());
    },
    pending: () => timers.size,
  };
}

test("a naturally finished clip is not paused or freed until it drains", () => {
  const player = fakePlayer();
  const clock = fakeClock();
  const flush = releaseNativePlayer(player, true, clock.schedule, clock.cancel);
  assert.deepEqual(player.calls, []);
  assert.equal(clock.pending(), 1);
  assert.equal(typeof flush, "function");
  clock.run();
  assert.deepEqual(player.calls, ["remove"]);
  assert.ok(RELEASE_DRAIN_MS >= 250, "drain window must cover Bluetooth output latency");
});

test("an interrupted clip is paused and freed immediately, with nothing deferred", () => {
  const player = fakePlayer();
  const flush = releaseNativePlayer(player, false, () =>
    assert.fail("must not defer an interruption"),
  );
  assert.deepEqual(player.calls, ["pause", "remove"]);
  assert.equal(flush, null);
});

test("flushing frees the player now so a drain cannot land inside the NEXT clip", () => {
  // The 2026-09-16 report: beat 5's handoff line starts the instant the user taps past Pinterest,
  // and the previous player's deferred teardown ran on top of it and cut it off.
  const player = fakePlayer();
  const clock = fakeClock();
  const flush = releaseNativePlayer(player, true, clock.schedule, clock.cancel);
  flush();
  assert.deepEqual(player.calls, ["remove"], "freed at flush time, before the next clip starts");
  assert.equal(clock.pending(), 0, "the timer is cancelled, not left to fire later");
});

test("flushing twice, or after the timer ran, frees the player exactly once", () => {
  const player = fakePlayer();
  const clock = fakeClock();
  const flush = releaseNativePlayer(player, true, clock.schedule, clock.cancel);
  flush();
  flush();
  clock.run();
  assert.deepEqual(player.calls, ["remove"]);

  const other = fakePlayer();
  const clock2 = fakeClock();
  const flush2 = releaseNativePlayer(other, true, clock2.schedule, clock2.cancel);
  clock2.run();
  flush2();
  assert.deepEqual(other.calls, ["remove"]);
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
  const clock = fakeClock();
  const flush = releaseNativePlayer(dead, true, clock.schedule, clock.cancel);
  assert.doesNotThrow(() => flush());
});
