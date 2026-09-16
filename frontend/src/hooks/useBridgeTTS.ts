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
import { useSharedValue, withTiming } from "react-native-reanimated";
import type { EuraAudioAsset, EuraAudioTimeline } from "../assets/euraAudio";
import { synthesizeBridgeTTS } from "../services/api/bridge.service";
import { releaseNativePlayer } from "../utils/audioPlayerRelease";

type SequenceItem = { bundled: EuraAudioAsset } | { text: string };
interface BundledPlaybackOptions {
  timeline?: EuraAudioTimeline;
  onCaptionChange?: (caption: string | null) => void;
  onPlaybackStart?: () => void;
}

// Safety net for a dropped/delayed native `didJustFinish` event. The longest
// bundled clip today is ~10.0s (intro.mp3) — this gives a generous grace window
// past any legitimate clip length so a lost event can never hang onboarding
// indefinitely (observed: a stall of ~26s with no native event ever arriving).
const PLAYBACK_TIMEOUT_MS = 15000;
// A newly-created AVPlayerItem becomes ready asynchronously. Waiting matters on
// real devices, where calling play() before a bundled clip is ready can produce
// silent playback followed by a pause.
const LOAD_TIMEOUT_MS = 4000;
// A short visual hold keeps the card from vanishing on the speaker's final
// consonant. Current phrase gaps are at least 260ms, so this cannot clear the
// following phrase after it has appeared.
const CAPTION_LINGER_MS = 225;

export function useBridgeTTS() {
  const [isSpeaking, setIsSpeaking] = useState(false);
  const audioLevel = useSharedValue(0);
  const playerRef = useRef<any>(null);
  // expo-audio resolves its native module at import time, so a build without the
  // pod throws on every require. Latch the failure: retrying it per clip turns one
  // missing module into a redbox per beat.
  const audioUnavailableRef = useRef(false);
  const audioModuleRef = useRef<any>(null);
  const audioModeConfiguredRef = useRef(false);
  const subscriptionRef = useRef<any>(null);
  const sampleSubscriptionRef = useRef<any>(null);
  const timelineTimersRef = useRef<Set<ReturnType<typeof setTimeout>>>(new Set());
  const timelineDrivenRef = useRef(false);
  const captionCallbackRef = useRef<((caption: string | null) => void) | null>(null);
  // Resolver for the currently-awaited playback Promise.
  // `natural` is true only when the native item reached its end.
  const finishResolverRef = useRef<((natural?: boolean) => void) | null>(null);
  // Cancellation token — incremented on stop() to abort in-flight sequences.
  const runTokenRef = useRef(0);
  // Deferred teardowns of finished players (see audioPlayerRelease). Flushed before the next clip
  // starts and on stop(), so a drain can never run on top of the clip that follows it.
  const pendingReleasesRef = useRef<Set<() => void>>(new Set());

  const flushPendingReleases = useCallback(() => {
    const pending = [...pendingReleasesRef.current];
    pendingReleasesRef.current.clear();
    pending.forEach((flush) => flush());
  }, []);

  const clearPlaybackTimeline = useCallback(() => {
    timelineTimersRef.current.forEach(clearTimeout);
    timelineTimersRef.current.clear();
    timelineDrivenRef.current = false;
    captionCallbackRef.current?.(null);
    captionCallbackRef.current = null;
  }, []);

  const startPlaybackTimeline = useCallback(
    (options?: BundledPlaybackOptions) => {
      clearPlaybackTimeline();
      const timeline = options?.timeline;
      if (!timeline) return;

      timelineDrivenRef.current = true;
      captionCallbackRef.current = options.onCaptionChange ?? null;

      const schedule = (atMs: number, callback: () => void) => {
        const timer = setTimeout(() => {
          timelineTimersRef.current.delete(timer);
          callback();
        }, atMs);
        timelineTimersRef.current.add(timer);
      };

      timeline.envelope.forEach((level, index) => {
        schedule(index * timeline.envelopeStepMs, () => {
          audioLevel.value = withTiming(level, {
            duration: Math.min(40, timeline.envelopeStepMs),
          });
        });
      });

      timeline.captions.forEach((cue) => {
        schedule(cue.startMs, () => captionCallbackRef.current?.(cue.text));
        schedule(cue.endMs + CAPTION_LINGER_MS, () => captionCallbackRef.current?.(null));
      });
    },
    [audioLevel, clearPlaybackTimeline],
  );

  const releasePlayer = useCallback((player?: any, finishedNaturally = false) => {
    const target = player ?? playerRef.current;
    if (!target) return;
    const isCurrentPlayer = playerRef.current === target;

    // Remove listeners before pausing/removing so teardown events from the old
    // item cannot resolve or mutate state for the next clip. A superseded
    // playAndWait may finish cleaning itself up after a newer player exists, so
    // it must never remove that newer player's listeners.
    if (isCurrentPlayer) {
      subscriptionRef.current?.remove?.();
      subscriptionRef.current = null;
      sampleSubscriptionRef.current?.remove?.();
      sampleSubscriptionRef.current = null;
    }
    // Clear the ref now so the next clip never touches a draining player.
    if (isCurrentPlayer) playerRef.current = null;
    const flush = releaseNativePlayer(target, finishedNaturally);
    if (!flush) return;
    const wrapped = () => {
      pendingReleasesRef.current.delete(wrapped);
      flush();
    };
    pendingReleasesRef.current.add(wrapped);
  }, []);

  const createPlayer = useCallback(
    async (source: any) => {
      if (audioUnavailableRef.current) return null;

      // `createAudioPlayer` / `setAudioModeAsync`, NOT `AudioPlayer` / `AudioModule.setAudioMode`.
      // expo-audio exports the AudioPlayer CLASS as a type only — at runtime it is undefined, so the
      // old `new AudioPlayer(null)` read `.prototype` off undefined and every beat threw. The
      // constructor actually lives on the native module (`AudioModule.AudioPlayer`); createAudioPlayer
      // is the public wrapper that resolves the source and passes the full constructor arity.
      if (!audioModuleRef.current) {
        try {
          audioModuleRef.current = require("expo-audio");
        } catch (err) {
          audioUnavailableRef.current = true;
          console.warn(
            "[BridgeTTS] expo-audio native module unavailable — Eura will be silent. " +
              "Check that modules/audio's expo-module.config.json does not claim a class name " +
              "that expo-audio also uses, then re-run pod install.",
            err,
          );
          return null;
        }
      }
      const { createAudioPlayer, setAudioModeAsync } = audioModuleRef.current;

      // An API mismatch must latch like a missing module, not throw once per beat.
      if (typeof createAudioPlayer !== "function" || typeof setAudioModeAsync !== "function") {
        audioUnavailableRef.current = true;
        console.warn(
          "[BridgeTTS] expo-audio present but its API is not what we expect — staying silent.",
        );
        return null;
      }

      if (!audioModeConfiguredRef.current) {
        await setAudioModeAsync({
          playsInSilentMode: true,
          shouldRouteThroughEarpiece: false,
        });
        audioModeConfiguredRef.current = true;
      }

      // Never reuse an AVPlayer across onboarding beats. The animation cue is
      // 44.1 kHz stereo while Eura's speech is 48 kHz mono; replacing the item on
      // one player intermittently stalls the first speech clip on physical iOS.
      // Giving every source its own native player also prevents stale status
      // events from the previous beat satisfying this beat's readiness check.
      // A previous clip's drain must be over before this one starts — see audioPlayerRelease.
      flushPendingReleases();
      releasePlayer();
      const player = createAudioPlayer(source);
      playerRef.current = player;

      subscriptionRef.current = player.addListener("playbackStatusUpdate", (status: any) => {
        // Fires on finish AND on pause. Only resolve when playback actually ended.
        if (status.didJustFinish) {
          setIsSpeaking(false);
          clearPlaybackTimeline();
          audioLevel.value = withTiming(0, { duration: 90 });
          const resolve = finishResolverRef.current;
          finishResolverRef.current = null;
          if (resolve) resolve(true);
        } else if (status.playing === false && !status.didJustFinish) {
          setIsSpeaking(false);
          audioLevel.value = withTiming(0, { duration: 90 });
        }
      });

      if (player.isAudioSamplingSupported) {
        player.setAudioSamplingEnabled(true);
        sampleSubscriptionRef.current = player.addListener("audioSampleUpdate", (sample: any) => {
          // Fixed clips use a precomputed envelope tied to the exact asset. Do not
          // let a device-dependent sampling callback overwrite that clock.
          if (timelineDrivenRef.current) return;
          const frames: number[] = sample?.channels?.[0]?.frames ?? [];
          if (!frames.length) return;
          let sum = 0;
          let count = 0;
          const stride = Math.max(1, Math.floor(frames.length / 160));
          for (let i = 0; i < frames.length; i += stride) {
            sum += frames[i] * frames[i];
            count += 1;
          }
          const rms = Math.sqrt(sum / Math.max(1, count));
          const normalized = Math.max(0, Math.min(1, (rms - 0.012) * 5.5));
          const smoothing = normalized > audioLevel.value ? 0.58 : 0.22;
          audioLevel.value += (normalized - audioLevel.value) * smoothing;
        });
      }

      return player;
    },
    [audioLevel, clearPlaybackTimeline, flushPendingReleases, releasePlayer],
  );

  // Play a source and return a Promise that resolves when it finishes naturally.
  // If another play is triggered or stop() is called, the Promise resolves
  // early (the sequence will be aborted by the token check).
  const playAndWait = useCallback(
    async (source: any, token: number, options?: BundledPlaybackOptions): Promise<boolean> => {
      const player = await createPlayer(source);
      if (!player) return false;
      // If a previous play is pending resolution, resolve it now (we're moving on).
      const prevResolve = finishResolverRef.current;
      finishResolverRef.current = null;
      if (prevResolve) prevResolve();
      clearPlaybackTimeline();

      audioLevel.value = 0;

      const loaded = await new Promise<boolean>((resolve) => {
        let settled = false;
        const handles: {
          timeoutId?: ReturnType<typeof setTimeout>;
          subscription?: { remove: () => void };
        } = {};
        const settleFromStatus = (status: any) => {
          if (settled) return;
          // A fresh local asset starts at zero and has a real duration.
          if (status.isLoaded && status.duration > 0 && status.currentTime <= 0.05) {
            settled = true;
            if (handles.timeoutId) clearTimeout(handles.timeoutId);
            handles.subscription?.remove();
            resolve(true);
          } else if (status.playbackState === "failed") {
            settled = true;
            if (handles.timeoutId) clearTimeout(handles.timeoutId);
            handles.subscription?.remove();
            resolve(false);
          }
        };
        handles.subscription = player.addListener("playbackStatusUpdate", settleFromStatus);
        handles.timeoutId = setTimeout(() => {
          if (settled) return;
          settled = true;
          handles.subscription?.remove();
          console.warn(
            `[BridgeTTS] asset did not become ready within ${LOAD_TIMEOUT_MS}ms — skipping it.`,
          );
          resolve(false);
        }, LOAD_TIMEOUT_MS);
        // Very small bundled assets can become ready before the listener is
        // attached. Check the public snapshot once so we do not wait for a
        // later periodic status event in that case.
        settleFromStatus(player);
      });

      if (!loaded || token !== runTokenRef.current) {
        setIsSpeaking(false);
        releasePlayer(player);
        return false;
      }

      setIsSpeaking(true);
      let finishedNaturally = false;
      await new Promise<void>((resolve) => {
        if (token !== runTokenRef.current) {
          resolve();
          return;
        }
        let settled = false;
        const timeoutId = setTimeout(() => {
          if (settled) return;
          settled = true;
          console.warn(
            `[BridgeTTS] playAndWait timed out after ${PLAYBACK_TIMEOUT_MS}ms waiting for ` +
              "didJustFinish — advancing anyway so onboarding never hangs on a dropped native event.",
          );
          setIsSpeaking(false);
          clearPlaybackTimeline();
          audioLevel.value = withTiming(0, { duration: 90 });
          finishResolverRef.current = null;
          resolve();
        }, PLAYBACK_TIMEOUT_MS);
        finishResolverRef.current = (natural = false) => {
          if (settled) return;
          settled = true;
          clearTimeout(timeoutId);
          finishedNaturally = natural;
          resolve();
        };
        startPlaybackTimeline(options);
        options?.onPlaybackStart?.();
        player.play();
      });
      // A natural finish drains its output buffer before the native player is
      // freed; an interrupted clip is cut immediately.
      releasePlayer(player, finishedNaturally);
      return true;
    },
    [audioLevel, clearPlaybackTimeline, createPlayer, releasePlayer, startPlaybackTimeline],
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
        audioLevel.value = withTiming(0, { duration: 90 });
      }
    },
    [audioLevel, playAndWait],
  );

  /** Resolves true if audio actually played, false if it could not. */
  const playBundled = useCallback(
    async (asset: EuraAudioAsset, options?: BundledPlaybackOptions): Promise<boolean> => {
      const token = ++runTokenRef.current;
      try {
        return await playAndWait(asset, token, options);
      } catch (error) {
        console.warn("[BridgeTTS] playBundled failed:", error);
        setIsSpeaking(false);
        clearPlaybackTimeline();
        audioLevel.value = withTiming(0, { duration: 90 });
        return false;
      }
    },
    [audioLevel, clearPlaybackTimeline, playAndWait],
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
    releasePlayer();
    flushPendingReleases();
    clearPlaybackTimeline();
    setIsSpeaking(false);
    audioLevel.value = withTiming(0, { duration: 90 });
  }, [audioLevel, clearPlaybackTimeline, flushPendingReleases, releasePlayer]);

  return { speak, playBundled, playSequence, stop, isSpeaking, audioLevel };
}
