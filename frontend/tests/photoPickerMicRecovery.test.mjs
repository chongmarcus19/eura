/**
 * The iOS photo picker may interrupt AVAudioSession without closing Hume's WebSocket. The
 * text-injected photo turn still works, so this contract prevents the next spoken turn from being
 * silently lost.
 *
 * Run: cd frontend && node --test tests/photoPickerMicRecovery.test.mjs
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const swift = readFileSync(
  new URL("../modules/audio/ios/AudioModule.swift", import.meta.url),
  "utf8",
);
const nativeType = readFileSync(
  new URL("../modules/audio/src/AudioModule.ts", import.meta.url),
  "utf8",
);
const humeHook = readFileSync(new URL("../src/hooks/useHumeEVI.ts", import.meta.url), "utf8");
const liveScreen = readFileSync(new URL("../src/screens/LiveScreen.tsx", import.meta.url), "utf8");

test("native recovery rebuilds the input node instead of trusting stale recording state", () => {
  const recovery = swift.slice(
    swift.indexOf('AsyncFunction("restartRecording")'),
    swift.indexOf('AsyncFunction("mute")'),
  );
  assert.match(recovery, /stopMicrophone\(\)/);
  assert.match(recovery, /startMicrophone\(handler: handleMicrophoneData\)/);
  assert.ok(recovery.indexOf("stopMicrophone") < recovery.indexOf("startMicrophone"));
  assert.match(nativeType, /restartRecording\(\): Promise<void>/);
});

test("recovery reapplies the user's mute policy after native recording restarts", () => {
  const recovery = humeHook.slice(
    humeHook.indexOf("const restoreMicAfterInterruption"),
    humeHook.indexOf("const prepareBundledPcmWav"),
  );
  assert.match(recovery, /await NativeAudio\.restartRecording\(\)/);
  assert.ok(recovery.indexOf("restartRecording") < recovery.indexOf("applyMicState"));
});

test("closing the voice photo picker restores capture even when selection is cancelled", () => {
  const picker = liveScreen.slice(
    liveScreen.indexOf("const handleOpenVoiceLibrary"),
    liveScreen.indexOf("const handleCloseCamera"),
  );
  const finallyBlock = picker.slice(picker.indexOf("finally"));
  assert.match(finallyBlock, /await restoreMicAfterInterruption\(\)/);
});
