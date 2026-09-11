/**
 * useHumeEVI — Voice connection hook (replaces useLiveKit for voice)
 *
 * Manages the Hume EVI WebSocket connection for STT/TTS.
 * Audio is handled by the native Audio module (modules/audio).
 *
 * Uses the raw Hume EVI WebSocket API (not the Node.js SDK) because
 * the `hume` npm package depends on `ws` which requires Node's `stream`.
 *
 * This hook ONLY handles voice. Structured data (outfits, auto-capture)
 * flows through useEuraSidecar.
 */

import { useState, useCallback, useEffect, useRef } from "react";
import { AppState, AppStateStatus } from "react-native";
import { Asset } from "expo-asset";
import * as FileSystem from "expo-file-system/legacy";
import NativeAudio, {
  type AudioEventPayload,
  type AudioOutputLevelPayload,
  type AudioSessionEventPayload,
} from "../../modules/audio";
import { readCachedLocation } from "./useEuraLocation";
import {
  getHumeAccessToken,
  getVoiceTicket,
  invalidateHumeAccessToken,
  logVoiceFunnel,
  markVoiceSessionUsed,
} from "../services/api/voice.service";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { ONBOARDING_KEYS } from "../services/api/config";
import { type SharedValue, useSharedValue, withTiming } from "react-native-reanimated";
import { micRouteSettleDelayMs, shouldRearmAfterFirstPlayback } from "./voiceMicHealth";

export type ConnectionStatus = "disconnected" | "connecting" | "connected" | "error";
export type AgentState = "idle" | "listening" | "thinking" | "speaking";

const HUME_CONFIG_ID = process.env.EXPO_PUBLIC_HUME_CONFIG_ID || "";
const HUME_EVI_WS_URL = "wss://api.hume.ai/v0/evi/chat";

/**
 * How long the mic can sit off — muted, or Eura off-screen — before we drop the Hume socket.
 *
 * An open EVI socket bills whether or not anyone is talking into it, so a muted user is paying
 * for nothing. Hume itself force-closes on 120s of silence (error E0714), which means today that
 * user ALREADY loses the session at two minutes — they just lose it by surprise, and come back to
 * a dead orb. Suspending at 45s makes the teardown deliberate and resumable instead, and stops
 * the meter 75s earlier.
 *
 * Only the Hume socket goes. The sidecar stays up, which is what keeps the backend's per-user
 * controller — and with it the whole conversation — alive across the gap. See suspend().
 */
const MIC_IDLE_SUSPEND_MS = 45_000;
const MIC_HEARTBEAT_TIMEOUT_MS = 2_500;
const MIC_RECOVERY_COOLDOWN_MS = 5_000;

const bundledPcmCache = new Map<number, string>();
let hasConnectedThisAppProcess = false;

function readUint32LE(value: string, offset: number): number {
  return (
    (value.charCodeAt(offset) |
      (value.charCodeAt(offset + 1) << 8) |
      (value.charCodeAt(offset + 2) << 16) |
      (value.charCodeAt(offset + 3) << 24)) >>>
    0
  );
}

function extractPcmFromWavBase64(wavBase64: string): string {
  const wav = globalThis.atob(wavBase64);
  if (wav.slice(0, 4) !== "RIFF" || wav.slice(8, 12) !== "WAVE") {
    throw new Error("Recorded opener is not a WAV file");
  }

  let offset = 12;
  while (offset + 8 <= wav.length) {
    const chunkId = wav.slice(offset, offset + 4);
    const chunkSize = readUint32LE(wav, offset + 4);
    const chunkStart = offset + 8;
    if (chunkId === "data") {
      return globalThis.btoa(wav.slice(chunkStart, chunkStart + chunkSize));
    }
    offset = chunkStart + chunkSize + (chunkSize % 2);
  }
  throw new Error("Recorded opener WAV has no PCM data chunk");
}

function measurePcm16Level(base64Audio: string): number {
  try {
    const pcm = globalThis.atob(base64Audio);
    let sum = 0;
    let count = 0;
    // Sampling every eighth frame is plenty for a visual envelope and keeps the
    // microphone callback focused on forwarding audio to Hume.
    for (let i = 0; i + 1 < pcm.length; i += 16) {
      let sample = pcm.charCodeAt(i) | (pcm.charCodeAt(i + 1) << 8);
      if (sample >= 0x8000) sample -= 0x10000;
      const normalized = sample / 32768;
      sum += normalized * normalized;
      count += 1;
    }
    const rms = Math.sqrt(sum / Math.max(1, count));
    return Math.max(0, Math.min(1, (rms - 0.008) * 6));
  } catch {
    return 0;
  }
}

interface UseHumeEVIReturn {
  connectionStatus: ConnectionStatus;
  error: string | null;

  agentState: AgentState;
  agentTranscript: string;
  userTranscript: string;
  /** Monotonic count of REAL user turns — interims and injected prompts excluded. */
  userTurnId: number;
  agentAudioLevel: SharedValue<number>;
  userAudioLevel: SharedValue<number>;

  isAudioEnabled: boolean;
  toggleAudio: () => void;

  /**
   * Pause capture without tearing down the session — for when Eura is still in a call but isn't
   * on screen (the user swiped to text, or navigated to another tab). Independent of the user's
   * own mute: whichever of the two says "off" wins.
   */
  setMicPaused: (paused: boolean) => void;
  /** Drop Hume's audio while something else owns the channel (the onboarding beats). */
  setAudioOutputSuppressed: (suppressed: boolean) => void;

  /**
   * The microphone is denied at the OS level, so there is no session to be had until the user
   * changes it in Settings. Kept separate from `error`, which covers transport failures whose only
   * answer is "try again" — this one has an action attached, and the UI owes the user that action
   * rather than a red banner they can't act on. Cleared on the next successful permission check and
   * on returning from the background, which is how they come back from Settings.
   */
  isMicPermissionDenied: boolean;

  /**
   * The user is in a call — they tapped the orb and haven't tapped it again to hang up. TRUE even
   * while the socket is suspended, which is the point: "in a call" is the user's intent, and
   * `connectionStatus` is merely where the transport happens to be. The UI must render the intent,
   * or a suspended-but-muted user gets told to "tap the orb to connect" mid-conversation.
   */
  isSessionActive: boolean;

  connect: () => Promise<void>;
  disconnect: () => Promise<void>;

  /**
   * Inject a user turn into the live EVI session. Hume routes it to our CLM exactly like a spoken
   * turn, so this is what makes Eura react out loud after the camera hands her a photo.
   * Returns false when the socket isn't open (caller decides whether to retry/ignore).
   */
  sendUserInput: (text: string) => boolean;

  /**
   * Speak exact assistant copy through Hume's live TTS path without starting a CLM turn.
   * Returns false when the socket isn't open.
   */
  sendAssistantInput: (text: string) => boolean;

  /** Rebuild native microphone capture after a system UI (for example Photos) interrupts it. */
  restoreMicAfterInterruption: () => Promise<boolean>;

  /** Prepare/play a bundled 48 kHz mono PCM WAV through the native live-audio graph. */
  prepareBundledPcmWav: (assetModule: number) => Promise<boolean>;
  playBundledPcmWav: (assetModule: number) => Promise<boolean>;

  // Emotion data from user's voice (bonus feature from Hume)
  userEmotions: Record<string, number> | null;

  // Session IDs for linking with sidecar
  chatId: string | null;
  chatGroupId: string | null;
}

export function useHumeEVI(): UseHumeEVIReturn {
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>("disconnected");
  const [error, setError] = useState<string | null>(null);
  const [agentState, setAgentState] = useState<AgentState>("idle");
  const [agentTranscript, setAgentTranscript] = useState("");
  const [userTranscript, setUserTranscript] = useState("");
  // A COUNTER FOR REAL USER TURNS, which "the transcript changed" is not.
  //
  // Interims arrive many times per utterance (Hume's default), `sendUserInput` prompts arrive as
  // user messages, and — because the mic stays open while Eura speaks — a cough mid-answer arrives
  // as a genuine FINAL. All three moved `userTranscript`, and the reference-card expiry keyed on
  // that, so her own cards were expired while she was still describing them.
  //
  // This filters the first two. The third cannot be filtered here (a backchannel final is
  // indistinguishable from a real one at this layer) and is handled by the consumer refusing to
  // expire anything while `agentState === "speaking"` — see components/live/referenceExpiry.
  const [userTurnId, setUserTurnId] = useState(0);
  const [isAudioEnabled, setIsAudioEnabled] = useState(true);
  const [userEmotions, setUserEmotions] = useState<Record<string, number> | null>(null);
  const [chatId, setChatId] = useState<string | null>(null);
  const [chatGroupId, setChatGroupId] = useState<string | null>(null);
  const [isMicPermissionDenied, setIsMicPermissionDenied] = useState(false);
  const agentAudioLevel = useSharedValue(0);
  const userAudioLevel = useSharedValue(0);
  const envelopeCursorRef = useRef(0);
  const envelopeTimersRef = useRef<Set<ReturnType<typeof setTimeout>>>(new Set());

  const clearOutputEnvelope = useCallback(() => {
    envelopeTimersRef.current.forEach(clearTimeout);
    envelopeTimersRef.current.clear();
    envelopeCursorRef.current = 0;
    agentAudioLevel.value = withTiming(0, { duration: 80 });
  }, [agentAudioLevel]);

  const scheduleOutputEnvelope = useCallback(
    (base64: string) => {
      try {
        const pcm = globalThis.atob(base64);
        const now = Date.now();
        let cursor = Math.max(now, envelopeCursorRef.current);
        const samplesPerFrame = 960; // 20ms at the native module's 48kHz format
        const bytesPerFrame = samplesPerFrame * 2;
        for (let offset = 0; offset < pcm.length; offset += bytesPerFrame) {
          const end = Math.min(pcm.length, offset + bytesPerFrame);
          let sum = 0;
          let count = 0;
          for (let i = offset; i + 1 < end; i += 16) {
            let value = pcm.charCodeAt(i) | (pcm.charCodeAt(i + 1) << 8);
            if (value >= 0x8000) value -= 0x10000;
            const normalized = value / 32768;
            sum += normalized * normalized;
            count += 1;
          }
          const rms = Math.sqrt(sum / Math.max(1, count));
          const level = Math.max(0, Math.min(1, (rms - 0.012) * 5.5));
          const timer = setTimeout(
            () => {
              envelopeTimersRef.current.delete(timer);
              const smoothing = level > agentAudioLevel.value ? 0.58 : 0.22;
              agentAudioLevel.value += (level - agentAudioLevel.value) * smoothing;
            },
            Math.max(0, cursor - now),
          );
          envelopeTimersRef.current.add(timer);
          cursor += ((end - offset) / 2 / 48000) * 1000;
        }
        envelopeCursorRef.current = cursor;
      } catch {
        // Sampling is enhancement-only; audio playback must never depend on it.
      }
    },
    [agentAudioLevel],
  );
  // The onboarding beats own the audio channel until their overlay unmounts. A
  // ref, not state: ws.onmessage closes over this and would otherwise read the
  // value captured when the socket opened.
  const audioSuppressedRef = useRef(false);

  const wsRef = useRef<WebSocket | null>(null);
  const isConnectingRef = useRef(false);
  const audioListenerRef = useRef<ReturnType<typeof NativeAudio.addListener> | null>(null);
  const errorListenerRef = useRef<ReturnType<typeof NativeAudio.addListener> | null>(null);
  const outputLevelListenerRef = useRef<ReturnType<typeof NativeAudio.addListener> | null>(null);
  const audioSessionListenerRef = useRef<ReturnType<typeof NativeAudio.addListener> | null>(null);
  const hasNativeOutputMeterRef = useRef(false);
  const lastMicInputAtRef = useRef<number | null>(null);
  const micRecoveryInFlightRef = useRef(false);
  const lastMicRecoveryAtRef = useRef(0);
  const lastAudioRouteChangeAtRef = useRef(0);
  const settledMicRecoveryRef = useRef<Promise<boolean> | null>(null);
  const firstPlaybackRearmDoneRef = useRef(false);

  // The mic is off for either of two independent reasons: the user muted it, or Eura isn't on
  // screen. So it is always DERIVED from both and never set directly — set it directly and the
  // auto-unmute on returning to the screen silently undoes a mute the user chose.
  //
  // Both are held as state (the idle timer below reacts to them) AND as refs (ws.onopen fires from
  // a closure that would otherwise read a stale value).
  const [isMicPaused, setIsMicPaused] = useState(false);
  const isAudioEnabledRef = useRef(true);
  const micPausedRef = useRef(false);

  // The call itself, as distinct from the socket. See isSessionActive in the return type.
  const [isSessionActive, setIsSessionActive] = useState(false);
  // When the current socket opened, so a drop can report how long it survived. A
  // two-second life and a two-minute one are different bugs.
  const socketOpenedAtRef = useRef<number | null>(null);
  const [isSuspended, setIsSuspended] = useState(false);
  const idleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  /**
   * Per-turn latency clock. `user_message` is Hume telling us it decided the user finished
   * talking, and the first `audio_output` is the moment her voice can start — so the gap between
   * them IS the silence the user sits in. Everything else is a share of that one number:
   *
   *   user_message -> assistant_message   her text was ready. STT + OUR clm + controller.
   *   assistant_message -> first audio    Hume's TTS + transport. Not ours to fix, but it decides
   *                                       whether optimising our half is worth anything at all.
   *
   * A ref, not state: this must not re-render anything, and the handler reads it synchronously.
   */
  const turnRef = useRef<{
    id: number;
    askedAt: number;
    textAt: number | null;
    firstAudioAt: number | null;
    audioChunks: number;
    audioBytes: number;
    logged: boolean;
  } | null>(null);
  const turnSequenceRef = useRef(0);
  const chatIdRef = useRef<string | null>(null);
  const dropInterruptedAudioRef = useRef(false);
  const assistantAudioChunksSinceEndRef = useRef(0);
  const connectionRef = useRef<{
    startedAt: number;
    firstAppSession: boolean;
  } | null>(null);

  const applyMicState = useCallback(() => {
    if (isAudioEnabledRef.current && !micPausedRef.current) {
      NativeAudio.unmute();
    } else {
      NativeAudio.mute();
    }
  }, []);

  const restoreMicAfterInterruption = useCallback(async (): Promise<boolean> => {
    if (wsRef.current?.readyState !== WebSocket.OPEN) return false;
    if (micRecoveryInFlightRef.current) return false;
    micRecoveryInFlightRef.current = true;
    // Throttle failures too: a broken route must not start a new audio engine every heartbeat.
    lastMicRecoveryAtRef.current = Date.now();
    try {
      await NativeAudio.restartRecording();
      lastMicInputAtRef.current = Date.now();
      // restartRecording opens the input path. Reapply both independent policy switches so a
      // system interruption never silently unmutes someone who muted themselves or left Live.
      applyMicState();
      console.log("[HumeEVI] Microphone recording path rebuilt");
      return true;
    } catch (err) {
      console.error("[HumeEVI] Failed to restore microphone after system interruption:", err);
      return false;
    } finally {
      micRecoveryInFlightRef.current = false;
    }
  }, [applyMicState]);

  const restoreMicAfterAudioSettles = useCallback((): Promise<boolean> => {
    if (settledMicRecoveryRef.current) return settledMicRecoveryRef.current;

    const requestedAt = Date.now();
    const recovery = (async () => {
      // Playback ending can emit override -> category -> configuration notifications over a few
      // hundred milliseconds. Restarting on the first one races the later changes and can leave
      // AudioHub's input node alive-but-silent. Restart only after the entire burst is quiet.
      let delay = micRouteSettleDelayMs(requestedAt, lastAudioRouteChangeAtRef.current, Date.now());
      while (delay > 0) {
        await new Promise<void>((resolve) => setTimeout(resolve, delay));
        delay = micRouteSettleDelayMs(requestedAt, lastAudioRouteChangeAtRef.current, Date.now());
      }
      return restoreMicAfterInterruption();
    })();

    settledMicRecoveryRef.current = recovery;
    void recovery.finally(() => {
      if (settledMicRecoveryRef.current === recovery) settledMicRecoveryRef.current = null;
    });
    return recovery;
  }, [restoreMicAfterInterruption]);

  const handleIncomingMessage = useCallback(
    async (data: string) => {
      let message: any;
      try {
        message = JSON.parse(data);
      } catch {
        return;
      }

      switch (message.type) {
        case "chat_metadata":
          chatIdRef.current = message.chat_id ?? null;
          setChatId(message.chat_id ?? null);
          setChatGroupId(message.chat_group_id ?? null);
          console.log(`[HumeEVI] Chat started: ${message.chat_id}`);
          if (connectionRef.current) {
            logVoiceFunnel("connection_stage", {
              stage: "chat_metadata",
              elapsedMs: Date.now() - connectionRef.current.startedAt,
              firstAppSession: connectionRef.current.firstAppSession,
            });
          }
          void markVoiceSessionUsed();
          // Tell Hume the id it should forward to our CLM, and make it the SAME id the
          // sidecar registers under (LiveScreen calls connectSidecar(chatId)).
          //
          // Without this the CLM turn arrives with no custom_session_id and no token, so
          // the backend cannot tell whose turn it is: _resolve_turn_user_id falls through
          // to borrowing the only live sidecar user, and with 2+ users live it refuses to
          // guess (correctly — that borrow was audit SEC-1) and drops everyone onto the
          // shared dev fallback. One tester is fine; a room full of testers all become
          // "test-user", losing their closet, taste identity and memory writes.
          //
          // Sent here rather than in the initial session_settings because chat_id is
          // Hume's to assign and does not exist until this message. If Hume ever declines
          // a mid-session custom_session_id, this is inert and we are back to today's
          // behaviour — it cannot make identity resolution worse than not sending it.
          if (message.chat_id && wsRef.current?.readyState === WebSocket.OPEN) {
            wsRef.current.send(
              JSON.stringify({
                type: "session_settings",
                custom_session_id: message.chat_id,
              }),
            );
          }
          break;

        case "audio_output":
          setAgentState("speaking");
          if (dropInterruptedAudioRef.current) {
            logVoiceFunnel("hume_audio_dropped_after_interruption", {
              chatId: chatIdRef.current,
              turnId: turnRef.current?.id,
            });
            break;
          }
          // FIRST chunk only — audio_output fires once per chunk, and it's the leading edge of her
          // voice that the user experiences as "she answered", not the tail.
          if (turnRef.current && !turnRef.current.logged) {
            const t = turnRef.current;
            t.logged = true;
            t.firstAudioAt = Date.now();
            const ttfa = Date.now() - t.askedAt;
            const think = t.textAt === null ? null : t.textAt - t.askedAt;
            const speak = t.textAt === null ? null : Date.now() - t.textAt;
            console.log(
              `[LATENCY] stage=turn | ttfa_ms=${ttfa} | to_text_ms=${think ?? "?"} | ` +
                `text_to_audio_ms=${speak ?? "?"} | first_turn=${turnSequenceRef.current === 1}`,
            );
            logVoiceFunnel("hume_first_audio", {
              chatId: chatIdRef.current,
              turnId: t.id,
              ttfaMs: ttfa,
              toTextMs: think,
              textToAudioMs: speak,
            });
          }
          if (audioSuppressedRef.current) {
            // Drop the chunk rather than queue it — enqueued audio would play the
            // instant suppression lifts, which is precisely the collision.
            break;
          }
          if (message.data) {
            assistantAudioChunksSinceEndRef.current += 1;
            if (turnRef.current) {
              turnRef.current.audioChunks += 1;
              turnRef.current.audioBytes += Math.floor((message.data.length * 3) / 4);
            }
            if (!hasNativeOutputMeterRef.current) scheduleOutputEnvelope(message.data);
            await NativeAudio.enqueueAudio(message.data);
          }
          break;

        case "user_message": {
          const previousTurn = turnRef.current;
          const audioStillPlaying = envelopeCursorRef.current > Date.now();
          if (audioStillPlaying && !dropInterruptedAudioRef.current) {
            dropInterruptedAudioRef.current = true;
            void NativeAudio.interruptPlayback();
            clearOutputEnvelope();
            logVoiceFunnel("hume_playback_stopped_on_user_message", {
              chatId: chatIdRef.current,
              turnId: previousTurn?.id,
              interim: message.interim === true,
              speakingMs: previousTurn?.firstAudioAt
                ? Date.now() - previousTurn.firstAudioAt
                : null,
            });
          }
          if (message.message?.content) {
            setUserTranscript(message.message.content);
          }
          logVoiceFunnel("hume_user_message", {
            chatId: chatIdRef.current,
            turnId: turnSequenceRef.current + (message.interim === true ? 0 : 1),
            interim: message.interim === true,
            fromText: message.fromText === true,
            chars: message.message?.content?.length ?? 0,
          });
          // Verbose transcriptions arrive as the user is still talking. They can stop stale
          // playback, but they are not a turn and must not reset latency or logical-turn state.
          if (message.interim === true) {
            setAgentState("listening");
            break;
          }
          setAgentState("thinking");
          // Start of the turn's clock — see turnRef. Overwrites any previous turn unconditionally,
          // which is what we want: an unfinished turn (interrupted, errored) should be dropped
          // rather than have its stale start time contaminate the next one's number.
          const isRealFinal = message.interim !== true && message.fromText !== true;
          if (isRealFinal) turnSequenceRef.current += 1;
          turnRef.current = {
            id: turnSequenceRef.current,
            askedAt: Date.now(),
            textAt: null,
            firstAudioAt: null,
            audioChunks: 0,
            audioBytes: 0,
            logged: false,
          };
          // `fromText` is our own injected prompt (see sendUserInput) — a turn for Hume's purposes
          // but not a moment the user did anything, so it must not expire what is on screen.
          if (message.interim !== true && message.fromText !== true) {
            setUserTurnId((n) => n + 1);
          }
          // Extract emotion scores from prosody
          const prosody = message.models?.prosody?.scores;
          if (prosody) {
            setUserEmotions(prosody);
          }
          break;
        }

        case "assistant_message":
          dropInterruptedAudioRef.current = false;
          // Her words exist — so our CLM has returned and Hume is now synthesising. Splits the
          // silence into the half we own and the half we don't.
          if (turnRef.current && turnRef.current.textAt === null) {
            turnRef.current.textAt = Date.now();
          }
          if (message.message?.content) {
            setAgentTranscript(message.message.content);
          }
          logVoiceFunnel("hume_assistant_message", {
            chatId: chatIdRef.current,
            turnId: turnRef.current?.id,
            chars: message.message?.content?.length ?? 0,
            userToTextMs: turnRef.current ? Date.now() - turnRef.current.askedAt : null,
          });
          break;

        case "user_interruption":
          // The user talked over her, so this turn's time-to-first-audio is meaningless — the audio
          // that already played wasn't waited for. Drop the clock rather than log a flattering number.
          if (turnRef.current) {
            const now = Date.now();
            logVoiceFunnel("hume_user_interruption", {
              chatId: chatIdRef.current,
              turnId: turnRef.current.id,
              speakingMs: turnRef.current.firstAudioAt ? now - turnRef.current.firstAudioAt : null,
              sinceUserFinalMs: now - turnRef.current.askedAt,
              audioChunks: turnRef.current.audioChunks,
              audioBytes: turnRef.current.audioBytes,
              micLevel: Number(userAudioLevel.value.toFixed(3)),
            });
          }
          dropInterruptedAudioRef.current = true;
          setAgentState("thinking");
          void NativeAudio.interruptPlayback();
          clearOutputEnvelope();
          break;

        case "assistant_end":
          // Hume can close the interrupted assistant turn before it finalizes the user's new
          // speech. That is not a listening window; keep showing processing until user_message.
          if (dropInterruptedAudioRef.current) setAgentState("thinking");
          {
            // Hume opens every new socket with a silent assistant_end. turnRef survives
            // reconnects on purpose, so without this the sentinel re-reported the PREVIOUS
            // chat's turn (id, chunks, bytes, interrupted) under the new chat id and inflated
            // interruption counts (Round 2, L5). No assistant audio since connect → sentinel.
            const isSentinel = assistantAudioChunksSinceEndRef.current === 0;
            logVoiceFunnel("hume_assistant_end", {
              chatId: chatIdRef.current,
              turnId: isSentinel ? null : turnRef.current?.id,
              audioChunks: isSentinel ? 0 : (turnRef.current?.audioChunks ?? 0),
              audioBytes: isSentinel ? 0 : (turnRef.current?.audioBytes ?? 0),
              interrupted: isSentinel ? false : dropInterruptedAudioRef.current,
              sentinel: isSentinel,
            });
          }
          {
            const delay = Math.max(0, envelopeCursorRef.current - Date.now());
            const completedTurnId = turnRef.current?.id;
            // Count this assistant response independently from turnRef. turnRef intentionally
            // survives reconnects for logical turn numbering, while Hume emits a silent
            // assistant_end sentinel at the start of every new socket.
            const completedAudioChunks = assistantAudioChunksSinceEndRef.current;
            assistantAudioChunksSinceEndRef.current = 0;
            const timer = setTimeout(() => {
              envelopeTimersRef.current.delete(timer);
              agentAudioLevel.value = withTiming(0, { duration: 80 });
              if (dropInterruptedAudioRef.current || turnRef.current?.id !== completedTurnId)
                return;

              const shouldRearm = shouldRearmAfterFirstPlayback({
                alreadyRearmed: firstPlaybackRearmDoneRef.current,
                audioChunks: completedAudioChunks,
                socketOpen: wsRef.current?.readyState === WebSocket.OPEN,
                micLive: isAudioEnabledRef.current && !micPausedRef.current,
              });
              if (!shouldRearm) {
                setAgentState("listening");
                return;
              }

              // Do not announce "Listening" until capture has been rebuilt. On a fresh iOS audio
              // graph, the first playback can leave input callbacks flowing but carrying silence;
              // the heartbeat sees callbacks and cannot diagnose that failure.
              firstPlaybackRearmDoneRef.current = true;
              void restoreMicAfterAudioSettles().then((recovered) => {
                logVoiceFunnel(
                  recovered
                    ? "microphone_rearmed_after_first_playback"
                    : "microphone_rearm_after_first_playback_failed",
                  { chatId: chatIdRef.current, turnId: completedTurnId },
                );
                if (!dropInterruptedAudioRef.current && turnRef.current?.id === completedTurnId) {
                  setAgentState("listening");
                }
              });
            }, delay);
            envelopeTimersRef.current.add(timer);
          }
          break;

        case "error":
          console.error("[HumeEVI] Error:", message);
          setError(message.message || "Unknown EVI error");
          break;

        default:
          break;
      }
    },
    [
      agentAudioLevel,
      clearOutputEnvelope,
      restoreMicAfterAudioSettles,
      scheduleOutputEnvelope,
      userAudioLevel,
    ],
  );

  const connect = useCallback(async () => {
    if (isConnectingRef.current || connectionStatus === "connected") return;
    isConnectingRef.current = true;
    // Doubles as resume: the backend controller is keyed by user_id and outlives the socket, so a
    // fresh Hume chat picks the conversation straight back up. Nothing to restore here.
    setIsSessionActive(true);
    setIsSuspended(false);
    setConnectionStatus("connecting");
    setError(null);
    firstPlaybackRearmDoneRef.current = false;
    assistantAudioChunksSinceEndRef.current = 0;
    // A new socket has no chat until chat_metadata names it. Without this, the silent
    // assistant_end every socket opens with was logged under the PREVIOUS chat's id on a
    // resume after an idle suspend, which never passes through disconnect() (Round 2, L5).
    chatIdRef.current = null;
    connectionRef.current = {
      startedAt: Date.now(),
      firstAppSession: !hasConnectedThisAppProcess,
    };
    logVoiceFunnel("orb_tap", { firstAppSession: !hasConnectedThisAppProcess });

    try {
      if (!HUME_CONFIG_ID) {
        throw new Error(
          "Hume EVI is not configured. Set EXPO_PUBLIC_HUME_CONFIG_ID, then restart Metro.",
        );
      }

      // getPermissions() prompts when the state is undetermined and resolves false when it is
      // denied — so this is both the ask and the gate. It has to stay AHEAD of startRecording():
      // that is what keeps a denied mic a handled state instead of something the native layer has
      // to survive. (It has to survive it anyway — see the Hume mic-crash patch in
      // modules/audio/patches — but defence in depth, not instead of.)
      const hasPermission = await NativeAudio.getPermissions();
      if (connectionRef.current) {
        logVoiceFunnel("connection_stage", {
          stage: "permission",
          elapsedMs: Date.now() - connectionRef.current.startedAt,
          granted: hasPermission,
        });
      }
      setIsMicPermissionDenied(!hasPermission);
      if (!hasPermission) {
        throw new Error("Eura needs the microphone to talk");
      }

      // A backend-minted access token, NOT the account API key (audit S5). The key
      // used to be inlined into the bundle by EXPO_PUBLIC_* and sent in this URL,
      // which made it extractable from any installed build. Cached in memory by
      // voice.service, so this is usually not a network call — it is in front of
      // the socket, and voice connect is the most latency-sensitive path we have.
      const accessToken = await getHumeAccessToken();
      if (connectionRef.current) {
        logVoiceFunnel("connection_stage", {
          stage: "token_ready",
          elapsedMs: Date.now() - connectionRef.current.startedAt,
        });
      }

      // Build WebSocket URL with the token and config. Hume forwards socket query
      // params through to our custom language model endpoint, so append the cached
      // lat/lon — the backend CLM reads them (parse_location) to resolve weather.
      // Read imperatively (not via hook state) so the mount-time pre-connect doesn't
      // race the location cache's async hydration. Omitted when there's no fresh
      // cached fix (permission denied / not yet asked / stale).
      let wsUrl = `${HUME_EVI_WS_URL}?access_token=${accessToken}&config_id=${HUME_CONFIG_ID}&verbose_transcription=true`;
      const loc = await readCachedLocation();
      if (loc) {
        wsUrl += `&lat=${loc.latitude.toFixed(4)}&lon=${loc.longitude.toFixed(4)}`;
      }
      const voiceTicket = getVoiceTicket();
      if (voiceTicket) {
        wsUrl += `&voice_ticket=${encodeURIComponent(voiceTicket)}`;
      }
      // Same channel as lat/lon: Hume forwards socket query params to the CLM.
      // BEATS_PENDING covers legacy/in-progress onboarding. FIRST_SESSION_PENDING
      // remains set after the beats hand off to the idle Live stage, so the
      // user-initiated orb connection still receives first-session logic.
      //
      // This is a HINT, not a fact — it is client-asserted and a reinstall resets
      // it. The backend still owns the authoritative answer (it can count sessions
      // once user_id is resolved); this only lets the greeting fast path, which
      // returns before user_id exists, avoid the generic line.
      try {
        const markers = await AsyncStorage.multiGet([
          ONBOARDING_KEYS.BEATS_PENDING,
          ONBOARDING_KEYS.FIRST_SESSION_PENDING,
        ]);
        if (markers.some(([, value]) => value === "true")) {
          wsUrl += "&first_session=1";
        }
      } catch {
        // Storage unreadable — the backend falls back to its own check.
      }
      const ws = new WebSocket(wsUrl);

      ws.onopen = async () => {
        if (connectionRef.current) {
          logVoiceFunnel("connection_stage", {
            stage: "websocket_open",
            elapsedMs: Date.now() - connectionRef.current.startedAt,
          });
        }
        await NativeAudio.startRecording();
        lastMicInputAtRef.current = Date.now();
        // startRecording opens the mic wide. Re-derive from the user's mute and the on-screen
        // pause so a session never comes up hot against either of them.
        applyMicState();

        // Configure audio format
        if (NativeAudio.isLinear16PCM) {
          ws.send(
            JSON.stringify({
              type: "session_settings",
              audio: {
                encoding: "linear16",
                channels: 1,
                sample_rate: NativeAudio.sampleRate,
              },
            }),
          );
        }

        // "Connected" means the native audio graph is ready, not merely that
        // the socket handshake completed. UI-triggered playback can begin the
        // instant this state becomes visible without racing AudioHub.prepare().
        console.log("[HumeEVI] Connected");
        socketOpenedAtRef.current = Date.now();
        if (connectionRef.current) {
          logVoiceFunnel("connection_ready", {
            elapsedMs: Date.now() - connectionRef.current.startedAt,
            firstAppSession: connectionRef.current.firstAppSession,
          });
        }
        hasConnectedThisAppProcess = true;
        setConnectionStatus("connected");
      };

      ws.onmessage = (event) => {
        if (typeof event.data === "string") {
          handleIncomingMessage(event.data);
        }
      };

      ws.onerror = (err: any) => {
        console.error("[HumeEVI] WebSocket error:", err);
        // A rejected socket may mean the access token is dead — revoked
        // credentials, clock skew, a backend restart. We cannot tell which from
        // here, so drop it and let the next connect mint a fresh one. Cheap: the
        // worst case is one extra round-trip on a connect that already failed.
        invalidateHumeAccessToken();
        setError("Connection error");
        setConnectionStatus("error");
      };

      ws.onclose = (event: { code?: number; reason?: string } = {}) => {
        // Only reachable when the socket dropped on its OWN — every intentional teardown detaches
        // this handler first (see teardownSocket). Hume force-closes after 120s of silence (E0714),
        // so this fires in ordinary use: sit quietly for two minutes with the mic live.
        //
        // So END THE CALL. Leaving isSessionActive on would suppress "tap the orb to connect" AND
        // make the orb hang up instead of reconnect — stranding that user in a phantom call whose
        // only affordance does the wrong thing. Deliberately NOT auto-resuming: Hume would just
        // drop us again 120s later, quietly burning minutes on a loop.
        // Log the close code and reason, not just the fact.
        //
        // "Socket dropped" alone cannot distinguish Hume's 120s silence timeout
        // (E0714) from an auth rejection from a CLM turn that failed — and those
        // want opposite fixes. The reported symptom "the orb says listening and
        // immediately goes back to connect" lands here, and without the code there
        // is nothing to tell them apart from the outside.
        console.log(
          `[HumeEVI] Disconnected (socket dropped) code=${event?.code ?? "unknown"} reason=${
            event?.reason || "none"
          } uptime_ms=${socketOpenedAtRef.current ? Date.now() - socketOpenedAtRef.current : "unknown"}`,
        );
        socketOpenedAtRef.current = null;
        audioListenerRef.current?.remove();
        audioListenerRef.current = null;
        errorListenerRef.current?.remove();
        errorListenerRef.current = null;
        outputLevelListenerRef.current?.remove();
        outputLevelListenerRef.current = null;
        hasNativeOutputMeterRef.current = false;
        // The socket is gone but the mic is still open — release it, or iOS keeps showing the
        // recording indicator for a call that no longer exists.
        NativeAudio.stopRecording().catch(() => {});
        wsRef.current = null;
        setConnectionStatus("disconnected");
        setAgentState("idle");
        clearOutputEnvelope();
        setIsSessionActive(false);
        setIsSuspended(false);
      };

      wsRef.current = ws;

      // Stream mic audio to Hume
      audioListenerRef.current = NativeAudio.addListener(
        "onAudioInput",
        ({ base64EncodedAudio }: AudioEventPayload) => {
          lastMicInputAtRef.current = Date.now();
          const level = measurePcm16Level(base64EncodedAudio);
          const smoothing = level > userAudioLevel.value ? 0.52 : 0.18;
          userAudioLevel.value += (level - userAudioLevel.value) * smoothing;
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(
              JSON.stringify({
                type: "audio_input",
                data: base64EncodedAudio,
              }),
            );
          }
        },
      );

      errorListenerRef.current = NativeAudio.addListener(
        "onError",
        ({ message }: { message: string }) => {
          console.error("[HumeEVI] Audio error:", message);
        },
      );

      outputLevelListenerRef.current = NativeAudio.addListener(
        "onAudioOutputLevel",
        ({ decibels }: AudioOutputLevelPayload) => {
          if (!hasNativeOutputMeterRef.current) {
            hasNativeOutputMeterRef.current = true;
            clearOutputEnvelope();
          }
          const normalized = Math.max(0, Math.min(1, (decibels + 50) / 45));
          // Match the authored onboarding audio envelope: respond quickly when
          // Eura begins a word, then ease out between syllables. Writing the raw
          // native meter directly made the Live orb's speaking ring chatter even
          // though it is the exact same MiraOrb used in the intro.
          const smoothing = normalized > agentAudioLevel.value ? 0.58 : 0.22;
          agentAudioLevel.value += (normalized - agentAudioLevel.value) * smoothing;
        },
      );
    } catch (err: any) {
      console.error("[HumeEVI] Connect failed:", err);
      setError(err.message || "Failed to connect");
      setConnectionStatus("error");
      // The call never started (or the resume didn't land) — don't leave the UI claiming she's in
      // one. Nothing is lost by dropping it: the sidecar is untouched, so the backend controller
      // still holds the conversation and the next orb tap picks it straight back up.
      setIsSessionActive(false);
    } finally {
      isConnectingRef.current = false;
    }
  }, [
    connectionStatus,
    handleIncomingMessage,
    applyMicState,
    clearOutputEnvelope,
    agentAudioLevel,
    userAudioLevel,
  ]);

  // Drop the Hume socket and release the mic. Shared by disconnect (the user hung up) and suspend
  // (the meter ran out) — they differ only in what survives afterwards, below.
  const teardownSocket = useCallback(async () => {
    audioListenerRef.current?.remove();
    audioListenerRef.current = null;
    errorListenerRef.current?.remove();
    errorListenerRef.current = null;
    outputLevelListenerRef.current?.remove();
    outputLevelListenerRef.current = null;
    hasNativeOutputMeterRef.current = false;

    const ws = wsRef.current;
    if (ws) {
      // Detach BEFORE closing, for two reasons. (1) A closing socket's onclose fires a tick later —
      // possibly after a resume has already opened the NEXT socket — and would stomp "connecting"
      // back to "disconnected". (2) It makes onclose mean exactly one thing: the call dropped on
      // its own. Everything intentional is handled right here.
      ws.onopen = null;
      ws.onmessage = null;
      ws.onerror = null;
      ws.onclose = null;
      ws.close();
      wsRef.current = null;
    }
    await NativeAudio.stopRecording().catch(() => {});
    await NativeAudio.stopPlayback().catch(() => {});
    clearOutputEnvelope();
    setConnectionStatus("disconnected");
    setAgentState("idle");
  }, [clearOutputEnvelope]);

  const disconnect = useCallback(async () => {
    if (idleTimerRef.current) {
      clearTimeout(idleTimerRef.current);
      idleTimerRef.current = null;
    }
    setIsSessionActive(false);
    setIsSuspended(false);
    await teardownSocket();
    setChatId(null);
    setChatGroupId(null);
  }, [teardownSocket]);

  /**
   * The mic has been off long enough that the socket is pure cost — park it.
   *
   * ONLY the Hume socket goes. The sidecar is deliberately left up, and that is the whole trick:
   * the backend ends a session (distil + evict the per-user controller) when the SIDECAR drops,
   * not when Hume does. Leave the sidecar alone and the controller — and with it the entire
   * conversation — survives the gap, so resuming is just `connect()` again. Tearing down the
   * sidecar too would fire a distillation LLM call on every idle-out and fragment one conversation
   * into several sessions: more expensive than the Hume minutes we came here to save.
   *
   * The call stays "active" so the UI keeps rendering a conversation, not a cold start.
   */
  const suspend = useCallback(async () => {
    setIsSuspended(true);
    await teardownSocket();
    console.log("[HumeEVI] Suspended — mic idle. Sidecar left up; she keeps the conversation.");
  }, [teardownSocket]);

  const sendUserInput = useCallback((text: string): boolean => {
    const ws = wsRef.current;
    if (ws?.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify({ type: "user_input", text }));
    return true;
  }, []);

  const sendAssistantInput = useCallback((text: string): boolean => {
    const ws = wsRef.current;
    if (ws?.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify({ type: "assistant_input", text }));
    return true;
  }, []);

  const prepareBundledPcmWav = useCallback(async (assetModule: number): Promise<boolean> => {
    if (bundledPcmCache.has(assetModule)) return true;
    try {
      const asset = Asset.fromModule(assetModule);
      await asset.downloadAsync();
      const uri = asset.localUri ?? asset.uri;
      const wavBase64 = await FileSystem.readAsStringAsync(uri, {
        encoding: FileSystem.EncodingType.Base64,
      });
      bundledPcmCache.set(assetModule, extractPcmFromWavBase64(wavBase64));
      return true;
    } catch (err) {
      console.warn("[HumeEVI] Could not prepare recorded native audio:", err);
      return false;
    }
  }, []);

  const playBundledPcmWav = useCallback(
    async (assetModule: number): Promise<boolean> => {
      if (!(await prepareBundledPcmWav(assetModule))) return false;
      const pcm = bundledPcmCache.get(assetModule);
      if (!pcm) return false;
      try {
        await NativeAudio.enqueueAudio(pcm);
        return true;
      } catch (err) {
        console.warn("[HumeEVI] Could not play recorded native audio:", err);
        return false;
      }
    },
    [prepareBundledPcmWav],
  );

  const toggleAudio = useCallback(() => {
    const newState = !isAudioEnabled;
    setIsAudioEnabled(newState);
    isAudioEnabledRef.current = newState;
    applyMicState();
  }, [isAudioEnabled, applyMicState]);

  /**
   * Hand the audio channel to (or back from) the onboarding beats.
   *
   * Lifting suppression also flushes whatever Hume queued while it was on, so
   * speech produced during an authored beat cannot surface late.
   */
  const setAudioOutputSuppressed = useCallback(
    (suppressed: boolean) => {
      audioSuppressedRef.current = suppressed;
      NativeAudio.stopPlayback().catch(() => {});
      clearOutputEnvelope();
    },
    [clearOutputEnvelope],
  );

  const setMicPaused = useCallback(
    (paused: boolean) => {
      if (micPausedRef.current === paused) return;
      micPausedRef.current = paused;
      setIsMicPaused(paused);
      applyMicState();
    },
    [applyMicState],
  );

  // Is the mic actually carrying the user's voice right now? Both switches must say yes.
  const isMicLive = isAudioEnabled && !isMicPaused;

  // Hume's iOS SDK does not restore capture after every audio-session interruption or route
  // change. Listen for those native events and rebuild the input path only when the call is
  // genuinely live. The heartbeat below remains the backstop for interruptions iOS never reports.
  useEffect(() => {
    const subscription = NativeAudio.addListener(
      "onAudioSessionEvent",
      (event: AudioSessionEventPayload) => {
        logVoiceFunnel("native_audio_session", event);
        lastAudioRouteChangeAtRef.current = Date.now();
        if (
          !isSessionActive ||
          connectionStatus !== "connected" ||
          !isMicLive ||
          (event.kind === "interruption" && event.phase === "began")
        ) {
          return;
        }
        if (Date.now() - lastMicRecoveryAtRef.current < MIC_RECOVERY_COOLDOWN_MS) return;
        void restoreMicAfterAudioSettles();
      },
    );
    audioSessionListenerRef.current = subscription;
    return () => {
      subscription.remove();
      if (audioSessionListenerRef.current === subscription) {
        audioSessionListenerRef.current = null;
      }
    };
  }, [connectionStatus, isMicLive, isSessionActive, restoreMicAfterAudioSettles]);

  // A connected WebSocket is not proof that iOS is still capturing. PCM callbacks arrive even
  // during silence, so their absence is a reliable, privacy-preserving dead-mic signal.
  useEffect(() => {
    if (!isSessionActive || connectionStatus !== "connected" || !isMicLive) return;
    const timer = setInterval(() => {
      const lastInputAt = lastMicInputAtRef.current;
      const age = lastInputAt === null ? Number.POSITIVE_INFINITY : Date.now() - lastInputAt;
      if (
        age < MIC_HEARTBEAT_TIMEOUT_MS ||
        micRecoveryInFlightRef.current ||
        Date.now() - lastMicRecoveryAtRef.current < MIC_RECOVERY_COOLDOWN_MS
      ) {
        return;
      }
      logVoiceFunnel("microphone_heartbeat_missed", { ageMs: age });
      void restoreMicAfterInterruption();
    }, 1_000);
    return () => clearInterval(timer);
  }, [connectionStatus, isMicLive, isSessionActive, restoreMicAfterInterruption]);

  // The meter. It runs only while the user is in a call with the mic off — that is the exact state
  // where an open socket bills for nothing. Any return to a live mic cancels it.
  useEffect(() => {
    if (!isSessionActive || isSuspended || isMicLive) {
      if (idleTimerRef.current) {
        clearTimeout(idleTimerRef.current);
        idleTimerRef.current = null;
      }
      return;
    }
    idleTimerRef.current = setTimeout(() => {
      idleTimerRef.current = null;
      suspend();
    }, MIC_IDLE_SUSPEND_MS);
    return () => {
      if (idleTimerRef.current) {
        clearTimeout(idleTimerRef.current);
        idleTimerRef.current = null;
      }
    };
  }, [isSessionActive, isSuspended, isMicLive, suspend]);

  // Resume: they unmuted, or came back to her screen. Gated on isSuspended — NOT on a bare
  // "disconnected" — because a failed connect also lands on disconnected (onerror sets "error",
  // then onclose overwrites it), and resuming off that would spin a reconnect loop against a
  // socket that is refusing us. Only a suspend we chose earns an automatic reconnect.
  useEffect(() => {
    if (isSessionActive && isSuspended && isMicLive) {
      connect();
    }
  }, [isSessionActive, isSuspended, isMicLive, connect]);

  // Handle app going to background. Keyed on the CALL, not the socket — a suspended session is
  // still a call, and leaving it half-alive would strand isSessionActive on across a relaunch.
  useEffect(() => {
    const handleAppState = (nextState: AppStateStatus) => {
      if (nextState === "background" && isSessionActive) {
        disconnect();
      }
      // They've come back — quite possibly from the Settings trip the denied-mic card sent them
      // on. Re-read rather than assume: granting flips the card off without a wasted orb tap, and
      // NOT granting leaves it up, still telling the truth. Safe to call here because the state is
      // .denied, so this reads it rather than prompting.
      if (nextState === "active" && isMicPermissionDenied) {
        NativeAudio.getPermissions()
          .then((granted) => setIsMicPermissionDenied(!granted))
          .catch(() => {});
      }
    };
    const sub = AppState.addEventListener("change", handleAppState);
    return () => sub.remove();
  }, [isSessionActive, disconnect, isMicPermissionDenied]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (idleTimerRef.current) {
        clearTimeout(idleTimerRef.current);
        idleTimerRef.current = null;
      }
      audioListenerRef.current?.remove();
      errorListenerRef.current?.remove();
      outputLevelListenerRef.current?.remove();
      audioSessionListenerRef.current?.remove();
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      NativeAudio.stopRecording().catch(() => {});
      NativeAudio.stopPlayback().catch(() => {});
      clearOutputEnvelope();
    };
  }, [clearOutputEnvelope]);

  return {
    connectionStatus,
    error,
    agentState,
    agentTranscript,
    userTranscript,
    userTurnId,
    agentAudioLevel,
    userAudioLevel,
    isAudioEnabled,
    toggleAudio,
    setMicPaused,
    setAudioOutputSuppressed,
    isMicPermissionDenied,
    isSessionActive,
    connect,
    disconnect,
    sendUserInput,
    sendAssistantInput,
    restoreMicAfterInterruption,
    prepareBundledPcmWav,
    playBundledPcmWav,
    userEmotions,
    chatId,
    chatGroupId,
  };
}
