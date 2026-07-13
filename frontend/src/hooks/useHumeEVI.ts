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
import NativeAudio, { type AudioEventPayload } from "../../modules/audio";
import { ensureValidToken } from "../services/api/auth.service";
import { API_BASE_URL } from "../services/api/config";
import { readCachedLocation } from "./useEuraLocation";

export type ConnectionStatus = "disconnected" | "connecting" | "connected" | "error";
export type AgentState = "idle" | "listening" | "thinking" | "speaking";

const HUME_API_KEY = process.env.EXPO_PUBLIC_HUME_API_KEY || "";
const HUME_CONFIG_ID = process.env.EXPO_PUBLIC_HUME_CONFIG_ID || "";
const HUME_EVI_WS_URL = "wss://api.hume.ai/v0/evi/chat";

interface UseHumeEVIReturn {
  connectionStatus: ConnectionStatus;
  error: string | null;

  agentState: AgentState;
  agentTranscript: string;
  userTranscript: string;

  isAudioEnabled: boolean;
  toggleAudio: () => void;

  connect: () => Promise<void>;
  disconnect: () => Promise<void>;

  /**
   * Inject a user turn into the live EVI session. Hume routes it to our CLM exactly like a spoken
   * turn, so this is what makes Eura react out loud after the camera hands her a photo.
   * Returns false when the socket isn't open (caller decides whether to retry/ignore).
   */
  sendUserInput: (text: string) => boolean;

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
  const [isAudioEnabled, setIsAudioEnabled] = useState(true);
  const [userEmotions, setUserEmotions] = useState<Record<string, number> | null>(null);
  const [chatId, setChatId] = useState<string | null>(null);
  const [chatGroupId, setChatGroupId] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const isConnectingRef = useRef(false);
  const audioListenerRef = useRef<ReturnType<typeof NativeAudio.addListener> | null>(null);
  const errorListenerRef = useRef<ReturnType<typeof NativeAudio.addListener> | null>(null);

  const handleIncomingMessage = useCallback(async (data: string) => {
    let message: any;
    try {
      message = JSON.parse(data);
    } catch {
      return;
    }

    switch (message.type) {
      case "chat_metadata":
        setChatId(message.chat_id ?? null);
        setChatGroupId(message.chat_group_id ?? null);
        console.log(`[HumeEVI] Chat started: ${message.chat_id}`);
        break;

      case "audio_output":
        setAgentState("speaking");
        if (message.data) await NativeAudio.enqueueAudio(message.data);
        break;

      case "user_message":
        setAgentState("thinking");
        if (message.message?.content) {
          setUserTranscript(message.message.content);
        }
        // Extract emotion scores from prosody
        const prosody = message.models?.prosody?.scores;
        if (prosody) {
          setUserEmotions(prosody);
        }
        break;

      case "assistant_message":
        if (message.message?.content) {
          setAgentTranscript(message.message.content);
        }
        break;

      case "user_interruption":
        NativeAudio.stopPlayback();
        break;

      case "assistant_end":
        setAgentState("listening");
        break;

      case "error":
        console.error("[HumeEVI] Error:", message);
        setError(message.message || "Unknown EVI error");
        break;

      default:
        break;
    }
  }, []);

  const connect = useCallback(async () => {
    if (isConnectingRef.current || connectionStatus === "connected") return;
    isConnectingRef.current = true;
    setConnectionStatus("connecting");
    setError(null);

    try {
      const hasPermission = await NativeAudio.getPermissions();
      if (!hasPermission) {
        throw new Error("Microphone permission denied");
      }

      // Build WebSocket URL with API key and config. Hume forwards socket query
      // params through to our custom language model endpoint, so append the cached
      // lat/lon — the backend CLM reads them (parse_location) to resolve weather.
      // Read imperatively (not via hook state) so the mount-time pre-connect doesn't
      // race the location cache's async hydration. Omitted when there's no fresh
      // cached fix (permission denied / not yet asked / stale).
      let wsUrl = `${HUME_EVI_WS_URL}?api_key=${HUME_API_KEY}&config_id=${HUME_CONFIG_ID}`;
      const loc = await readCachedLocation();
      if (loc) {
        wsUrl += `&lat=${loc.latitude.toFixed(4)}&lon=${loc.longitude.toFixed(4)}`;
      }
      const ws = new WebSocket(wsUrl);

      ws.onopen = async () => {
        console.log("[HumeEVI] Connected");
        setConnectionStatus("connected");

        await NativeAudio.startRecording();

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
      };

      ws.onmessage = (event) => {
        if (typeof event.data === "string") {
          handleIncomingMessage(event.data);
        }
      };

      ws.onerror = (err: any) => {
        console.error("[HumeEVI] WebSocket error:", err);
        setError("Connection error");
        setConnectionStatus("error");
      };

      ws.onclose = () => {
        console.log("[HumeEVI] Disconnected");
        setConnectionStatus("disconnected");
        setAgentState("idle");
      };

      wsRef.current = ws;

      // Stream mic audio to Hume
      audioListenerRef.current = NativeAudio.addListener(
        "onAudioInput",
        ({ base64EncodedAudio }: AudioEventPayload) => {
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
    } catch (err: any) {
      console.error("[HumeEVI] Connect failed:", err);
      setError(err.message || "Failed to connect");
      setConnectionStatus("error");
    } finally {
      isConnectingRef.current = false;
    }
  }, [connectionStatus, handleIncomingMessage]);

  const disconnect = useCallback(async () => {
    audioListenerRef.current?.remove();
    audioListenerRef.current = null;
    errorListenerRef.current?.remove();
    errorListenerRef.current = null;

    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    await NativeAudio.stopRecording().catch(() => {});
    await NativeAudio.stopPlayback().catch(() => {});
    setConnectionStatus("disconnected");
    setAgentState("idle");
    setChatId(null);
    setChatGroupId(null);
  }, []);

  const sendUserInput = useCallback((text: string): boolean => {
    const ws = wsRef.current;
    if (ws?.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify({ type: "user_input", text }));
    return true;
  }, []);

  const toggleAudio = useCallback(() => {
    const newState = !isAudioEnabled;
    setIsAudioEnabled(newState);
    if (newState) {
      NativeAudio.unmute();
    } else {
      NativeAudio.mute();
    }
  }, [isAudioEnabled]);

  // Handle app going to background
  useEffect(() => {
    const handleAppState = (nextState: AppStateStatus) => {
      if (nextState === "background" && connectionStatus === "connected") {
        disconnect();
      }
    };
    const sub = AppState.addEventListener("change", handleAppState);
    return () => sub.remove();
  }, [connectionStatus, disconnect]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      audioListenerRef.current?.remove();
      errorListenerRef.current?.remove();
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      NativeAudio.stopRecording().catch(() => {});
      NativeAudio.stopPlayback().catch(() => {});
    };
  }, []);

  return {
    connectionStatus,
    error,
    agentState,
    agentTranscript,
    userTranscript,
    isAudioEnabled,
    toggleAudio,
    connect,
    disconnect,
    sendUserInput,
    userEmotions,
    chatId,
    chatGroupId,
  };
}
