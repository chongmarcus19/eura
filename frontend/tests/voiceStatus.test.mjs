import test from "node:test";
import assert from "node:assert/strict";

import { getVoiceStatus } from "../src/components/live/voiceStatus.ts";

const connected = {
  connectionStatus: "connected",
  agentState: "listening",
  isSessionActive: true,
  isShowingEura: false,
  isVoiceSuspended: false,
  isAudioEnabled: true,
  isOutfitLoading: false,
  hasShopPending: false,
  idlePrompt: "Tap Eura to talk",
};

test("listening copy is reserved for live microphone capture", () => {
  assert.deepEqual(getVoiceStatus(connected), {
    text: "I'm listening...",
    isProcessing: false,
  });
});

test("a background commerce search overrides Hume returning to listening", () => {
  assert.deepEqual(getVoiceStatus({ ...connected, hasShopPending: true }), {
    text: "Finding a few options...",
    isProcessing: true,
  });
});

test("ordinary non-commerce work has processing copy and a loader", () => {
  assert.deepEqual(getVoiceStatus({ ...connected, agentState: "thinking" }), {
    text: "Working on that...",
    isProcessing: true,
  });
});

test("outfit assembly gets the most specific processing status", () => {
  assert.deepEqual(
    getVoiceStatus({
      ...connected,
      agentState: "thinking",
      hasShopPending: true,
      isOutfitLoading: true,
    }),
    { text: "Putting your outfit together...", isProcessing: true },
  );
});
