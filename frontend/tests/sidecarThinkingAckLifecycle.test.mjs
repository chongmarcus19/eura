import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const sidecar = readFileSync(new URL("../src/hooks/useEuraSidecar.ts", import.meta.url), "utf8");
const liveScreen = readFileSync(new URL("../src/screens/LiveScreen.tsx", import.meta.url), "utf8");

test("a thinking ack cannot survive a dropped or explicitly ended call", () => {
  const clears = sidecar.match(/setThinkingAck\(null\)/g) ?? [];
  assert.ok(
    clears.length >= 2,
    "both socket close and explicit disconnect must disarm the pending ack",
  );
});

test("a confirmed thinking ack owns the loading UI only until speech resumes or the answer starts", () => {
  assert.match(liveScreen, /setActiveThinkingAckId\(thinkingAck\.turnId\)/);
  assert.match(
    liveScreen,
    /current && userTranscript !== transcriptAtThinkingAckRef\.current \? null : current/,
  );
  assert.match(
    liveScreen,
    /agentState === "speaking" \|\| connectionStatus !== "connected"[\s\S]*?setActiveThinkingAckId\(null\)/,
  );
});

test("commerce can start the loading UI without playing a second acknowledgement", () => {
  assert.match(sidecar, /case "processing_started"/);
  assert.match(sidecar, /audible: false/);
  assert.match(liveScreen, /if \(!thinkingAck\.audible\) return/);
});
