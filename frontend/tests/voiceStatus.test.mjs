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
  hasThinkingAck: false,
  idlePrompt: "Tap Eura to talk",
};

test("listening copy is reserved for live microphone capture", () => {
  assert.deepEqual(getVoiceStatus(connected), {
    text: "Listening...",
    isProcessing: false,
  });
});

test("a background commerce search overrides Hume returning to listening", () => {
  assert.deepEqual(getVoiceStatus({ ...connected, hasShopPending: true }), {
    text: "Finding a few options...",
    isProcessing: true,
  });
});

test("ordinary non-commerce work uses the text-mode thinking copy", () => {
  assert.deepEqual(getVoiceStatus({ ...connected, agentState: "thinking" }), {
    text: "Eura is thinking...",
    isProcessing: true,
  });
});

test("a backend thinking ack overrides Hume's delayed interim transcript", () => {
  assert.deepEqual(getVoiceStatus({ ...connected, hasThinkingAck: true }), {
    text: "Eura is thinking...",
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
