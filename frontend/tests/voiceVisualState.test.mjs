/**
 * Source-level visual contracts for voice-state differentiation.
 *
 * These deliberately verify semantic color ownership rather than snapshotting pixels: the theme
 * can evolve while listening remains green and processing remains plum.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const orb = readFileSync(new URL("../src/components/MiraOrb.tsx", import.meta.url), "utf8");
const live = readFileSync(new URL("../src/screens/LiveScreen.tsx", import.meta.url), "utf8");
const status = readFileSync(
  new URL("../src/components/live/voiceStatus.ts", import.meta.url),
  "utf8",
);

test("thinking shifts the orb's inner ring and inward ripple toward plum", () => {
  assert.match(orb, /state === "thinking" \? colors\.cosmicPlum : colors\.primary/);
  assert.match(orb, /state === "thinking" \? colors\.cosmicPlum : colors\.southernGold/);
  assert.match(orb, /\[colors\.cosmicPlum, colors\.primary\]/);
});

test("the status dot distinguishes processing from live listening", () => {
  assert.match(
    live,
    /backgroundColor: isVoiceProcessing\s*\? colors\.cosmicPlum\s*: colors\.primary/,
  );
});

test("both active labels retain their loader ellipses", () => {
  assert.match(status, /Eura is thinking\.\.\./);
  assert.match(status, /Listening\.\.\./);
});
