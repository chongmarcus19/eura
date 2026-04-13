/**
 * useBridgeTTS — Plays Eura's voice during the bridge flow.
 *
 * Two playback paths:
 *   1. `playBundled(asset)` / `playSequence([...])` — play pre-rendered MP3s
 *      bundled with the app. Zero runtime cost, instant playback, offline.
 *      Same Hume voice as Live-mode EVI. Preferred for scripted lines.
 *   2. `speak(text)` — synthesize dynamic text via backend /bridge/tts proxy
 *      (which calls Hume Octave TTS). Used for the per-user color insight.
 *
 * `playSequence` mixes both: each item is either {bundled: asset} or {text: str}.
 *
 * expo-audio is loaded lazily to avoid crashing when the native runtime
 * isn't ready yet (SDK 55 bridgeless architecture).
 */

import { useRef, useCallback, useState } from "react";
import type { EuraAudioAsset } from "../assets/euraAudio";
import { synthesizeBridgeTTS } from "../services/api/bridge.service";

type SequenceItem = { bundled: EuraAudioAsset } | { text: string };

export function useBridgeTTS() {
  const [isSpeaking, setIsSpeaking] = useState(false);
  const playerRef = useRef<any>(null);
  const subscriptionRef = useRef<any>(null);
  // Resolver for the currently-awaited playback Promise.
  const finishResolverRef = useRef<(() => void) | null>(null);
  // Cancellation token — incremented on stop() to abort in-flight sequences.
  const runTokenRef = useRef(0);

  const getPlayer = useCallback(async () => {
    if (playerRef.current) return playerRef.current;

    const { AudioPlayer, AudioModule } = require("expo-audio");

    AudioModule.setAudioMode({
      playsInSilentMode: true,
      shouldRouteThroughEarpiece: false,
    });

    const player = new AudioPlayer(null);
    playerRef.current = player;

    subscriptionRef.current = player.addListener("playbackStatusUpdate", (status: any) => {
      // Fires on finish AND on pause. Only resolve when playback actually ended.
      if (status.didJustFinish) {
        setIsSpeaking(false);
        const resolve = finishResolverRef.current;
        finishResolverRef.current = null;
        if (resolve) resolve();
      } else if (status.playing === false && !status.didJustFinish) {
        setIsSpeaking(false);
      }
    });

    return player;
  }, []);

  // Play a source and return a Promise that resolves when it finishes naturally.
  // If another play is triggered or stop() is called, the Promise resolves
  // early (the sequence will be aborted by the token check).
  const playAndWait = useCallback(
    async (source: any, token: number) => {
      const player = await getPlayer();
      // If a previous play is pending resolution, resolve it now (we're moving on).
      const prevResolve = finishResolverRef.current;
      finishResolverRef.current = null;
      if (prevResolve) prevResolve();

      player.pause();
      player.replace(source);
      setIsSpeaking(true);

      return new Promise<void>((resolve) => {
        if (token !== runTokenRef.current) {
          resolve();
          return;
        }
        finishResolverRef.current = resolve;
        player.play();
      });
    },
    [getPlayer],
  );

  const speak = useCallback(
    async (text: string) => {
      if (!text || text.length < 3) return;
      const token = ++runTokenRef.current;

      try {
        const audioDataUri = await synthesizeBridgeTTS(text);
        if (token !== runTokenRef.current) return; // aborted
        await playAndWait({ uri: audioDataUri }, token);
      } catch (error) {
        console.warn("[BridgeTTS] speak failed:", error);
        setIsSpeaking(false);
      }
    },
    [playAndWait],
  );

  const playBundled = useCallback(
    async (asset: EuraAudioAsset) => {
      const token = ++runTokenRef.current;
      try {
        await playAndWait(asset, token);
      } catch (error) {
        console.warn("[BridgeTTS] playBundled failed:", error);
        setIsSpeaking(false);
      }
    },
    [playAndWait],
  );

  const playSequence = useCallback(
    async (items: SequenceItem[]) => {
      const token = ++runTokenRef.current;

      for (const item of items) {
        if (token !== runTokenRef.current) return; // aborted
        try {
          if ("bundled" in item) {
            await playAndWait(item.bundled, token);
          } else {
            const audioDataUri = await synthesizeBridgeTTS(item.text);
            if (token !== runTokenRef.current) return;
            await playAndWait({ uri: audioDataUri }, token);
          }
        } catch (error) {
          console.warn("[BridgeTTS] sequence step failed:", error);
          // Continue to next item — bridge degrades gracefully
        }
      }
    },
    [playAndWait],
  );

  const stop = useCallback(async () => {
    // Invalidate any in-flight sequence; resolve pending wait.
    runTokenRef.current += 1;
    const resolve = finishResolverRef.current;
    finishResolverRef.current = null;
    if (resolve) resolve();
    if (playerRef.current) {
      playerRef.current.pause();
    }
    setIsSpeaking(false);
  }, []);

  return { speak, playBundled, playSequence, stop, isSpeaking };
}
