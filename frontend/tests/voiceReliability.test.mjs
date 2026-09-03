/**
 * Durable source-level contracts for the native audio recovery and quiet-photo path.
 *
 * Run: cd frontend && node --test tests/voiceReliability.test.mjs
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const audioModule = readFileSync(
  new URL("../modules/audio/ios/AudioModule.swift", import.meta.url),
  "utf8",
);
const nativeTypes = readFileSync(
  new URL("../modules/audio/src/AudioModule.types.ts", import.meta.url),
  "utf8",
);
const humeHook = readFileSync(new URL("../src/hooks/useHumeEVI.ts", import.meta.url), "utf8");
const liveScreen = readFileSync(new URL("../src/screens/LiveScreen.tsx", import.meta.url), "utf8");
const humePlaybackPatch = readFileSync(
  new URL("../modules/audio/patches/hume-0.0.1-beta8-playback-tail.patch", import.meta.url),
  "utf8",
);
const audioPlugin = readFileSync(
  new URL("../modules/audio/app.plugin.js", import.meta.url),
  "utf8",
);

test("native audio reports interruptions and route resets to the voice hook", () => {
  assert.match(nativeTypes, /onAudioSessionEvent/);
  assert.match(audioModule, /AVAudioSession\.interruptionNotification/);
  assert.match(audioModule, /AVAudioSession\.routeChangeNotification/);
  assert.match(audioModule, /mediaServicesWereResetNotification/);
  assert.match(audioModule, /AVAudioEngineConfigurationChange/);
});

test("the voice hook rebuilds a connected mic when callbacks stop", () => {
  assert.match(humeHook, /MIC_HEARTBEAT_TIMEOUT_MS/);
  assert.match(humeHook, /microphone_heartbeat_missed/);
  assert.match(humeHook, /await NativeAudio\.restartRecording\(\)/);
  assert.match(humeHook, /onAudioSessionEvent/);
});

test("post-playback recovery waits for audio-route churn to settle", () => {
  assert.match(humeHook, /restoreMicAfterAudioSettles/);
  assert.match(humeHook, /lastAudioRouteChangeAtRef\.current = Date\.now\(\)/);
  assert.match(humeHook, /micRouteSettleDelayMs/);
  const assistantEnd = humeHook.slice(
    humeHook.indexOf('case "assistant_end"'),
    humeHook.indexOf('case "error"'),
  );
  assert.match(assistantEnd, /restoreMicAfterAudioSettles\(\)\.then/);
});

test("the first audible response rearms capture before returning to listening", () => {
  assert.match(humeHook, /shouldRearmAfterFirstPlayback/);
  assert.match(humeHook, /assistantAudioChunksSinceEndRef\.current = 0/);
  const assistantEnd = humeHook.slice(
    humeHook.indexOf('case "assistant_end"'),
    humeHook.indexOf('case "error"'),
  );
  assert.match(assistantEnd, /firstPlaybackRearmDoneRef\.current = true/);
  assert.match(assistantEnd, /restoreMicAfterAudioSettles\(\)\.then/);
  assert.match(assistantEnd, /microphone_rearmed_after_first_playback/);
});

test("the Hume playback patch preserves non-empty final partial buffers", () => {
  assert.match(humePlaybackPatch, /RawAudioPlayer\.swift/);
  assert.match(humePlaybackPatch, /isSilence\.pointee = ObjCBool\(bytesProvided == 0\)/);
  assert.match(humePlaybackPatch, /final render buffer still contains real speech/);
  assert.match(audioPlugin, /PLAYBACK_TAIL_PATCH/);
  assert.match(audioPlugin, /hume_playback_patch/);
});

test("voice photos return to listening with one clear handoff", () => {
  const handler = liveScreen.slice(
    liveScreen.indexOf("const handleShowEuraPhoto"),
    liveScreen.indexOf("useEffect(() =>", liveScreen.indexOf("const handleShowEuraPhoto")),
  );
  assert.doesNotMatch(handler, /sendUserInput/);
  assert.doesNotMatch(liveScreen, /onAskEuraNow/);
  assert.doesNotMatch(liveScreen, /SHOW_EURA_PROMPT/);
  assert.match(handler, /setIsPhotoReady\(true\)/);
  assert.match(liveScreen, /"Photo ready"/);
});
