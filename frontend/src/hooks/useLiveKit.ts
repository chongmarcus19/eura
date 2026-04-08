/**
 * LiveKit Hook for Mira AI Agent
 * Manages LiveKit room connection and media tracks using React Native components
 */

import { useState, useCallback, useEffect, useRef } from "react";
import { AppState, AppStateStatus } from "react-native";
import { registerGlobals, AudioSession, AndroidAudioTypePresets } from "@livekit/react-native";
import {
  capturePhoto as nativeCapturePhoto,
  isReady as nativePhotoIsReady,
  isModuleLoaded as nativePhotoModuleLoaded,
} from "expo-native-photo";
import { Room, RoomEvent, Track, ConnectionState, VideoPresets } from "livekit-client";
import type {
  RemoteParticipant,
  LocalParticipant,
  RemoteTrackPublication,
  Participant,
} from "livekit-client";
import { getLiveKitToken } from "../services/livekit";
import http from "../services/api/client";

// Register LiveKit globals for React Native
registerGlobals();

export type ConnectionStatus = "disconnected" | "connecting" | "connected" | "error";
export type AgentState = "idle" | "listening" | "thinking" | "speaking";

export interface OutfitItem {
  item_id: string;
  category: string;
  color: string;
  display_name: string;
  description: string;
  image: string; // base64 jpeg
}

export interface FitPreferenceOption {
  value: string;
  label: string;
  description: string;
}

export interface FitPreferencePrompt {
  options: FitPreferenceOption[];
}

export interface OutfitGroup {
  label: string;
  items: OutfitItem[];
  score: number;
  reasoning: string;
  isComplete: boolean;
}

interface UseLiveKitReturn {
  // Connection state
  connectionStatus: ConnectionStatus;
  error: string | null;

  // Room and participants
  room: Room | null;
  localParticipant: LocalParticipant | null;
  remoteParticipants: RemoteParticipant[];

  // Agent state
  agentState: AgentState;
  agentTranscript: string;
  userTranscript: string;

  // Media controls
  isVideoEnabled: boolean;
  isAudioEnabled: boolean;
  toggleVideo: () => Promise<void>;
  toggleAudio: () => Promise<void>;
  flipCamera: () => Promise<void>;
  isFrontCamera: boolean;

  // Connection controls
  connect: () => Promise<void>;
  disconnect: () => Promise<void>;

  // Audio level for visualization
  audioLevel: number;

  // Outfit preview
  currentOutfit: OutfitItem[] | null;
  isOutfitLoading: boolean;
  outfitLoadingTimedOut: boolean;
  dismissOutfit: () => void;

  // Multi-outfit support
  outfitGroups: OutfitGroup[] | null;
  activeOutfitIndex: number;
  setActiveOutfitIndex: (index: number) => void;
  isMultiOutfit: boolean;

  // Fit preference prompt
  fitPreferencePrompt: FitPreferencePrompt | null;
  dismissFitPreference: () => void;

  // Auto-capture (Laundry Mode)
  isAutoMode: boolean;
  isAgentReady: boolean;
  toggleAutoMode: () => "not_connected" | "not_ready" | "toggled";
  autoCapturedItems: AutoCaptureItem[];
  isAutoStable: boolean;
  autoStableCount: number;
}

export interface AutoCaptureItem {
  item_id: string;
  image: string; // base64 JPEG — native 12MP quality (no VP8 codec artifacts)
}

export function useLiveKit(): UseLiveKitReturn {
  const [room, setRoom] = useState<Room | null>(null);
  const roomRef = useRef<Room | null>(null);
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>("disconnected");
  const isConnectingRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [localParticipant, setLocalParticipant] = useState<LocalParticipant | null>(null);
  const [remoteParticipants, setRemoteParticipants] = useState<RemoteParticipant[]>([]);

  const [agentState, setAgentState] = useState<AgentState>("idle");
  const [agentTranscript, setAgentTranscript] = useState("");
  const [userTranscript, setUserTranscript] = useState("");

  const [isVideoEnabled, setIsVideoEnabled] = useState(true);
  const isVideoEnabledRef = useRef(true);
  const [isAudioEnabled, setIsAudioEnabled] = useState(true);
  const [audioLevel, setAudioLevel] = useState(0);
  const [isFrontCamera, setIsFrontCamera] = useState(true);
  const isFrontCameraRef = useRef(true);

  // Outfit preview state
  const [currentOutfit, setCurrentOutfit] = useState<OutfitItem[] | null>(null);
  const [outfitBuffer, setOutfitBuffer] = useState<OutfitItem[]>([]);
  const [expectedItemCount, setExpectedItemCount] = useState(0);
  const expectedItemCountRef = useRef(0);
  const [isOutfitLoading, setIsOutfitLoading] = useState(false);
  const [outfitLoadingTimedOut, setOutfitLoadingTimedOut] = useState(false);
  const outfitLoadingTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Multi-outfit state
  const [outfitGroups, setOutfitGroups] = useState<OutfitGroup[] | null>(null);
  const [activeOutfitIndex, setActiveOutfitIndex] = useState(0);
  const totalOutfitsRef = useRef(1);
  const outfitBuffersRef = useRef<Map<number, OutfitItem[]>>(new Map());
  const outfitMetaRef = useRef<
    Map<number, { label: string; expectedCount: number; score: number; reasoning: string }>
  >(new Map());
  // Pending items that arrived before their outfit_header
  const pendingItemsRef = useRef<Map<number, OutfitItem[]>>(new Map());

  const isMultiOutfit = (outfitGroups?.length ?? 0) > 1;

  // Fit preference prompt state
  const [fitPreferencePrompt, setFitPreferencePrompt] = useState<FitPreferencePrompt | null>(null);

  // Auto-capture state
  const [isAutoMode, setIsAutoMode] = useState(false);
  const [autoCapturedItems, setAutoCapturedItems] = useState<AutoCaptureItem[]>([]);
  const [isAgentReady, setIsAgentReady] = useState(false);
  const isAgentReadyRef = useRef(false);
  const [isAutoStable, setIsAutoStable] = useState(false);
  const [autoStableCount, setAutoStableCount] = useState(0);

  // Vision gate pending map: holds captured photos until agent confirms/rejects.
  // Items only appear in autoCapturedItems (carousel) after confirmation.
  const pendingSnapsRef = useRef<Map<string, { base64: string; timestamp: number }>>(new Map());
  // Pre-resolved: agent's confirm/reject arrived before native capture finished (race condition).
  const preResolvedRef = useRef<
    Map<string, { result: "confirmed" | "rejected"; timestamp: number }>
  >(new Map());

  // TTL sweep: flush stale pending entries into carousel (fail-open safety net).
  // If agent never sends confirm/reject (crash, network drop), items auto-confirm after 3s.
  // Also cleans stale preResolved entries older than 5s to prevent unbounded growth.
  useEffect(() => {
    const PENDING_TTL_MS = 3000;
    const PRE_RESOLVED_TTL_MS = 5000;
    const interval = setInterval(() => {
      const now = Date.now();
      const expired: AutoCaptureItem[] = [];

      pendingSnapsRef.current.forEach((entry, captureId) => {
        if (now - entry.timestamp > PENDING_TTL_MS) {
          expired.push({ item_id: captureId, image: entry.base64 });
          pendingSnapsRef.current.delete(captureId);
          console.log(`[AutoCapture] TTL expired → carousel (fail-open): ${captureId}`);
        }
      });
      if (expired.length > 0) {
        setAutoCapturedItems((prev) => [...prev, ...expired]);
      }

      // Clean stale preResolved entries (confirm/reject arrived but native capture never did)
      preResolvedRef.current.forEach((entry, captureId) => {
        if (now - entry.timestamp > PRE_RESOLVED_TTL_MS) {
          preResolvedRef.current.delete(captureId);
          console.log(`[AutoCapture] Stale preResolved cleaned: ${captureId}`);
        }
      });
    }, 5000);
    return () => clearInterval(interval);
  }, []);

  // Keep roomRef in sync with room state
  useEffect(() => {
    roomRef.current = room;
  }, [room]);

  // Clean up on unmount
  useEffect(() => {
    return () => {
      if (roomRef.current) {
        roomRef.current.removeAllListeners();
        roomRef.current.disconnect();
      }
      if (outfitLoadingTimeoutRef.current) {
        clearTimeout(outfitLoadingTimeoutRef.current);
        outfitLoadingTimeoutRef.current = null;
      }
      AudioSession.stopAudioSession();
    };
  }, []);

  const connect = useCallback(async () => {
    // Prevent concurrent connect attempts (e.g. AppState + manual tap racing)
    if (isConnectingRef.current) return;
    isConnectingRef.current = true;
    try {
      // Clean up any existing room and its listeners before creating a new one
      const currentRoom = roomRef.current;
      if (currentRoom) {
        currentRoom.removeAllListeners();
        await currentRoom.disconnect();
        setRoom(null);
      }

      setConnectionStatus("connecting");
      setError(null);

      // Configure and start iOS audio session (required for remote audio playback)
      await AudioSession.configureAudio({
        android: {
          preferredOutputList: ["speaker"],
          audioTypeOptions: AndroidAudioTypePresets.communication,
        },
        ios: {
          defaultOutput: "speaker",
        },
      });
      await AudioSession.startAudioSession();

      // Get token from backend
      const { token, url } = await getLiveKitToken();

      // Create room
      const newRoom = new Room({
        adaptiveStream: false, // Disable to maintain consistent resolution
        dynacast: true,
        videoCaptureDefaults: {
          resolution: VideoPresets.h1080.resolution,
        },
        publishDefaults: {
          videoEncoding: VideoPresets.h1080.encoding,
        },
        audioCaptureDefaults: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      // Set up event listeners
      newRoom.on(RoomEvent.Connected, () => {
        setConnectionStatus("connected");
        setLocalParticipant(newRoom.localParticipant);
      });

      newRoom.on(RoomEvent.Disconnected, () => {
        setConnectionStatus("disconnected");
        setLocalParticipant(null);
        setRemoteParticipants([]);
        setAgentState("idle");
      });

      newRoom.on(RoomEvent.ParticipantConnected, (participant: RemoteParticipant) => {
        setRemoteParticipants((prev) => [...prev, participant]);

        // Check if this is the AI agent (production: 'agent-xxx', dev: 'simulated-agent-xxx')
        if (participant.identity.includes("agent-")) {
          setAgentState("idle");
        }
      });

      newRoom.on(RoomEvent.ParticipantDisconnected, (participant: RemoteParticipant) => {
        setRemoteParticipants((prev) => prev.filter((p) => p.identity !== participant.identity));
      });

      newRoom.on(
        RoomEvent.TrackSubscribed,
        (track: Track, publication: RemoteTrackPublication, participant: RemoteParticipant) => {
          // Handle agent audio track for speaking state
          if (participant.identity.includes("agent-") && track.kind === Track.Kind.Audio) {
            setAgentState("speaking");
            // Mark agent as ready when we receive its audio track
            // (data channel agent_ready message may not arrive reliably)
            if (!isAgentReadyRef.current) {
              isAgentReadyRef.current = true;
              setIsAgentReady(true);
            }
          }
        },
      );

      newRoom.on(
        RoomEvent.TrackUnsubscribed,
        (track: Track, publication: RemoteTrackPublication, participant: RemoteParticipant) => {
          if (participant.identity.includes("agent-") && track.kind === Track.Kind.Audio) {
            setAgentState("idle");
          }
        },
      );

      newRoom.on(RoomEvent.ActiveSpeakersChanged, (speakers: Participant[]) => {
        // Update audio level based on active speakers
        if (speakers.length > 0) {
          const maxLevel = Math.max(...speakers.map((s) => s.audioLevel || 0));
          setAudioLevel(maxLevel);
        } else {
          setAudioLevel(0);
        }
      });

      /** Build OutfitGroup[] from current buffers and metadata. */
      function _buildOutfitGroups(): OutfitGroup[] {
        const groups: OutfitGroup[] = [];
        for (let i = 0; i < totalOutfitsRef.current; i++) {
          const m = outfitMetaRef.current.get(i);
          const b = outfitBuffersRef.current.get(i) || [];
          if (m) {
            groups.push({
              label: m.label,
              items: [...b],
              score: m.score,
              reasoning: m.reasoning,
              isComplete: b.length >= m.expectedCount,
            });
          }
        }
        return groups;
      }

      newRoom.on(
        RoomEvent.DataReceived,
        (payload: Uint8Array, participant?: RemoteParticipant, kind?: any, topic?: string) => {
          console.log(
            `[DataReceived] Got ${payload.length} bytes from ${participant?.identity ?? "unknown"} topic=${topic ?? "none"}`,
          );
          try {
            const data = JSON.parse(new TextDecoder().decode(payload));
            console.log(`[DataReceived] Parsed type=${data.type}`);

            // Handle different data types from the agent
            if (data.type === "transcript") {
              if (data.role === "agent") {
                setAgentTranscript(data.text);
              } else if (data.role === "user") {
                setUserTranscript(data.text);
              }
            } else if (data.type === "agent_state") {
              setAgentState(data.state as AgentState);
              // Any agent_state message proves the agent is ready (fallback for missed agent_ready signal)
              if (!isAgentReadyRef.current) {
                isAgentReadyRef.current = true;
                setIsAgentReady(true);
              }
            } else if (data.type === "outfit_header") {
              const outfitIndex = data.outfit_index ?? 0;
              const outfitTotal = data.total_outfits ?? 1;

              if (outfitTotal > 1) {
                // Multi-outfit mode
                if (outfitIndex === 0) {
                  // First outfit header — reset all multi-outfit state
                  totalOutfitsRef.current = outfitTotal;
                  setOutfitGroups(null);
                  setActiveOutfitIndex(0);
                  setCurrentOutfit(null);
                  outfitBuffersRef.current = new Map();
                  outfitMetaRef.current = new Map();
                  pendingItemsRef.current = new Map();
                  setIsOutfitLoading(true);
                  setOutfitLoadingTimedOut(false);

                  if (outfitLoadingTimeoutRef.current)
                    clearTimeout(outfitLoadingTimeoutRef.current);
                  outfitLoadingTimeoutRef.current = setTimeout(() => {
                    setIsOutfitLoading(false);
                    setOutfitLoadingTimedOut(true);
                    pendingItemsRef.current = new Map(); // Clean up orphaned pending items
                  }, 30000); // Longer timeout for multi-outfit
                }
                // Store metadata for this outfit
                outfitMetaRef.current.set(outfitIndex, {
                  label: data.label || `Option ${String.fromCharCode(65 + outfitIndex)}`,
                  expectedCount: data.total_items,
                  score: data.score ?? 0,
                  reasoning: data.reasoning || "",
                });
                // Flush any items that arrived before this header
                const pending = pendingItemsRef.current.get(outfitIndex) || [];
                outfitBuffersRef.current.set(outfitIndex, pending);
                pendingItemsRef.current.delete(outfitIndex);

                // Check if this outfit is already complete from pending items
                if (pending.length > 0 && pending.length >= data.total_items) {
                  const groups = _buildOutfitGroups();
                  setOutfitGroups(groups);
                  if (outfitIndex === 0) setCurrentOutfit([...pending]);
                  const allComplete =
                    groups.length === totalOutfitsRef.current && groups.every((g) => g.isComplete);
                  if (allComplete) {
                    setIsOutfitLoading(false);
                    if (outfitLoadingTimeoutRef.current) {
                      clearTimeout(outfitLoadingTimeoutRef.current);
                      outfitLoadingTimeoutRef.current = null;
                    }
                  }
                }
              } else {
                // Single outfit — existing behavior
                totalOutfitsRef.current = 1;
                setOutfitGroups(null);
                setExpectedItemCount(data.total_items);
                expectedItemCountRef.current = data.total_items;
                setOutfitBuffer([]);
                setIsOutfitLoading(true);
                setOutfitLoadingTimedOut(false);
                setCurrentOutfit(null);

                if (outfitLoadingTimeoutRef.current) clearTimeout(outfitLoadingTimeoutRef.current);
                outfitLoadingTimeoutRef.current = setTimeout(() => {
                  setIsOutfitLoading(false);
                  setOutfitLoadingTimedOut(true);
                }, 20000);
              }
            } else if (data.type === "fit_preference_prompt") {
              // Deferred fit preference collection — show tappable cards
              setFitPreferencePrompt({ options: data.options || [] });
            } else if (data.type === "outfit_item") {
              // Validate outfit_index is present when in multi-outfit mode
              if (totalOutfitsRef.current > 1 && data.outfit_index == null) {
                console.warn("[Outfit] Dropped item missing outfit_index in multi-outfit mode");
                return;
              }
              // Validate required fields before accepting
              if (!data.item_id || !data.image || !data.display_name) {
                console.warn("[Outfit] Dropped item with missing required fields:", {
                  item_id: !!data.item_id,
                  image: !!data.image,
                  display_name: !!data.display_name,
                });
                return;
              }
              const item: OutfitItem = {
                item_id: data.item_id,
                category: data.category || "item",
                color: data.color || "unknown",
                display_name: data.display_name,
                description: data.description || data.display_name,
                image: data.image,
              };

              const outfitIndex = data.outfit_index ?? 0;

              if (totalOutfitsRef.current > 1) {
                // Multi-outfit mode
                if (outfitBuffersRef.current.has(outfitIndex)) {
                  // Header already received — add to buffer
                  const buffer = outfitBuffersRef.current.get(outfitIndex)!;
                  buffer.push(item);
                } else {
                  // Header not yet received — hold in pending buffer
                  const pending = pendingItemsRef.current.get(outfitIndex) || [];
                  pending.push(item);
                  pendingItemsRef.current.set(outfitIndex, pending);
                  return; // Don't update groups yet — no metadata available
                }

                const meta = outfitMetaRef.current.get(outfitIndex);
                const buffer = outfitBuffersRef.current.get(outfitIndex)!;
                const isThisComplete = meta ? buffer.length >= meta.expectedCount : false;

                // Build updated groups from all buffers
                const groups = _buildOutfitGroups();
                setOutfitGroups(groups);

                // Set currentOutfit to first complete outfit for backward compat
                if (outfitIndex === 0 && isThisComplete) {
                  setCurrentOutfit([...buffer]);
                }

                // Check if ALL outfits are complete
                const allComplete =
                  groups.length === totalOutfitsRef.current && groups.every((g) => g.isComplete);
                if (allComplete) {
                  setIsOutfitLoading(false);
                  if (outfitLoadingTimeoutRef.current) {
                    clearTimeout(outfitLoadingTimeoutRef.current);
                    outfitLoadingTimeoutRef.current = null;
                  }
                }
              } else {
                // Single outfit — existing behavior
                setOutfitBuffer((prev) => {
                  const newBuffer = [...prev, item];
                  if (
                    expectedItemCountRef.current > 0 &&
                    newBuffer.length >= expectedItemCountRef.current
                  ) {
                    setCurrentOutfit(newBuffer);
                    setOutfitBuffer([]);
                    setExpectedItemCount(0);
                    expectedItemCountRef.current = 0;
                    setIsOutfitLoading(false);
                    if (outfitLoadingTimeoutRef.current) {
                      clearTimeout(outfitLoadingTimeoutRef.current);
                      outfitLoadingTimeoutRef.current = null;
                    }
                  }
                  return newBuffer;
                });
              }
            } else if (data.type === "agent_ready") {
              // Agent has finished initialization and is listening for data messages
              isAgentReadyRef.current = true;
              setIsAgentReady(true);
            } else if (data.type === "auto_snap_request") {
              const rawCaptureId = data.capture_id;
              const captureId =
                typeof rawCaptureId === "string" && rawCaptureId.length > 0
                  ? rawCaptureId
                  : `auto-${Date.now()}`;
              // Fire native capture. Photo goes into pending map (not carousel) until
              // the agent's vision gate sends auto_snap_confirmed or auto_snap_rejected.
              (async () => {
                try {
                  if (!nativePhotoIsReady()) {
                    if (!nativePhotoModuleLoaded()) {
                      console.warn(
                        "[AutoCapture] Native photo module not compiled — run npx expo run:ios",
                      );
                    } else {
                      console.warn(
                        "[AutoCapture] Native photo module loaded but session not attached yet — snap dropped",
                      );
                    }
                    return;
                  }
                  const base64 = await nativeCapturePhoto();

                  // Race condition: agent's vision gate may have resolved before native capture finished.
                  const preEntry = preResolvedRef.current.get(captureId);
                  if (preEntry) {
                    preResolvedRef.current.delete(captureId);
                    if (preEntry.result === "confirmed") {
                      const item: AutoCaptureItem = { item_id: captureId, image: base64 };
                      setAutoCapturedItems((prev) => [...prev, item]);
                      setIsAutoStable(false);
                      console.log(`[AutoCapture] Pre-confirmed → carousel: ${captureId}`);
                    } else {
                      console.log(`[AutoCapture] Pre-rejected → discarded: ${captureId}`);
                    }
                    return;
                  }

                  // Normal path: hold in pending map until confirm/reject arrives.
                  pendingSnapsRef.current.set(captureId, { base64, timestamp: Date.now() });
                  console.log(`[AutoCapture] Native snap → pending: ${captureId}`);
                } catch (err) {
                  console.warn("[AutoCapture] Native snap failed:", err);
                }
              })();
            } else if (data.type === "auto_snap_confirmed") {
              const captureId = typeof data.capture_id === "string" ? data.capture_id : "";
              const pending = pendingSnapsRef.current.get(captureId);
              if (pending) {
                // Normal path: photo was waiting, move to carousel.
                pendingSnapsRef.current.delete(captureId);
                const item: AutoCaptureItem = { item_id: captureId, image: pending.base64 };
                setAutoCapturedItems((prev) => [...prev, item]);
                setIsAutoStable(false);
                console.log(`[AutoCapture] Confirmed → carousel: ${captureId}`);
              } else {
                // Race: confirm arrived before native capture finished. Stash for pickup.
                preResolvedRef.current.set(captureId, {
                  result: "confirmed",
                  timestamp: Date.now(),
                });
                console.log(`[AutoCapture] Pre-confirmed (capture pending): ${captureId}`);
              }
            } else if (data.type === "auto_snap_rejected") {
              const captureId = typeof data.capture_id === "string" ? data.capture_id : "";
              if (pendingSnapsRef.current.has(captureId)) {
                // Normal path: discard from pending, never shown in carousel.
                pendingSnapsRef.current.delete(captureId);
                console.log(`[AutoCapture] Rejected → discarded: ${captureId}`);
              } else {
                // Race: reject arrived before native capture finished. Stash for pickup.
                preResolvedRef.current.set(captureId, {
                  result: "rejected",
                  timestamp: Date.now(),
                });
                console.log(`[AutoCapture] Pre-rejected (capture pending): ${captureId}`);
              }
            } else if (data.type === "auto_capture_stable") {
              // No new items for a while — prompt user
              setIsAutoStable(true);
              setAutoStableCount(data.item_count || 0);
              console.log(`[AutoCapture] Stable: ${data.item_count} items`);
            } else if (data.type === "auto_capture_summary") {
              // Final summary — auto mode session ended
              setIsAutoMode(false);
              setIsAutoStable(false);
            }
          } catch (e) {
            console.error("Error parsing data:", e);
          }
        },
      );

      newRoom.on(RoomEvent.ConnectionStateChanged, (state: ConnectionState) => {
        if (state === ConnectionState.Reconnecting) {
          setConnectionStatus("connecting");
        }
      });

      // Set room state before connecting so toggleVideo can access it when RoomEvent.Connected fires
      setRoom(newRoom);

      // Connect to room
      await newRoom.connect(url, token);

      // Touch native photo module before starting the camera so its OnCreate fires
      // and registers the AVCaptureSessionDidStartRunning observer. With New Architecture
      // (JSI), modules can initialize lazily — calling isReady() here ensures the Swift
      // module instance exists before AVCaptureSession.startRunning() is called below.
      const photoModuleStatus = nativePhotoModuleLoaded()
        ? `loaded, session=${nativePhotoIsReady() ? "attached" : "pending"}`
        : "not compiled (needs npx expo run:ios)";
      console.log(`[NativePhoto] Status before camera start: ${photoModuleStatus}`);

      // If user had back camera selected, set the preferred device BEFORE enabling
      // the camera to avoid the visible front→back flip on connect.
      if (!isFrontCameraRef.current && isVideoEnabledRef.current) {
        try {
          const devices = await Room.getLocalDevices("videoinput");
          let backDevice = devices.find(
            (d) =>
              d.label.toLowerCase().includes("back") ||
              d.label.toLowerCase().includes("rear") ||
              d.label.toLowerCase().includes("environment"),
          );
          if (!backDevice && devices.length >= 2) {
            backDevice = devices.find((d) => !d.label.toLowerCase().includes("front"));
          }
          if (backDevice) {
            await newRoom.switchActiveDevice("videoinput", backDevice.deviceId, /* exact */ false);
          }
        } catch (err) {
          console.warn("Could not pre-select back camera on connect:", err);
        }
      }

      // Enable camera and microphone based on current state (use ref for latest value)
      await newRoom.localParticipant.setCameraEnabled(isVideoEnabledRef.current);
      await newRoom.localParticipant.setMicrophoneEnabled(isAudioEnabled);
    } catch (err: any) {
      console.error("Error connecting to LiveKit:", err);
      setError(err.message || "Failed to connect to Eura");
      setConnectionStatus("error");
    } finally {
      isConnectingRef.current = false;
    }
  }, [isAudioEnabled]);

  // Reconnect LiveKit after iOS backgrounding
  useEffect(() => {
    const appStateRef = { current: AppState.currentState };
    const subscription = AppState.addEventListener("change", (nextState: AppStateStatus) => {
      if (appStateRef.current.match(/inactive|background/) && nextState === "active") {
        const currentRoom = roomRef.current;
        if (currentRoom && currentRoom.state === ConnectionState.Disconnected) {
          console.log("[LiveKit] Room disconnected while backgrounded — will auto-reconnect");
          setConnectionStatus("connecting");
          // Re-start audio session (iOS kills it on background)
          AudioSession.startAudioSession().catch(() => {});
          // Use the existing connect flow which fetches a fresh token
          connect().catch(() => {
            setConnectionStatus("error");
            setError("Connection lost while in background. Tap to reconnect.");
          });
        }
      }
      appStateRef.current = nextState;
    });
    return () => subscription.remove();
  }, [connect]);

  const disconnect = useCallback(async () => {
    const currentRoom = roomRef.current;
    if (currentRoom) {
      currentRoom.removeAllListeners();
      await currentRoom.disconnect();
      setRoom(null);
    }
    if (outfitLoadingTimeoutRef.current) {
      clearTimeout(outfitLoadingTimeoutRef.current);
      outfitLoadingTimeoutRef.current = null;
    }
    await AudioSession.stopAudioSession();
    setConnectionStatus("disconnected");
    setAgentState("idle");
    setAgentTranscript("");
    setUserTranscript("");
    setIsOutfitLoading(false);
    setIsAutoMode(false);
    setAutoCapturedItems([]);
    pendingSnapsRef.current.clear();
    preResolvedRef.current.clear();
    isAgentReadyRef.current = false;
    setIsAgentReady(false);
  }, []);

  const toggleVideo = useCallback(async () => {
    const previous = isVideoEnabledRef.current;
    const newEnabled = !previous;
    // Update both state and ref for immediate reads
    setIsVideoEnabled(newEnabled);
    isVideoEnabledRef.current = newEnabled;

    if (!room?.localParticipant) {
      return;
    }

    try {
      await room.localParticipant.setCameraEnabled(newEnabled);
    } catch (err) {
      console.error("Error toggling camera:", err);
      setIsVideoEnabled(previous);
      isVideoEnabledRef.current = previous;
    }
  }, [room]);

  const toggleAudio = useCallback(async () => {
    if (room?.localParticipant) {
      const newEnabled = !isAudioEnabled;
      await room.localParticipant.setMicrophoneEnabled(newEnabled);
      setIsAudioEnabled(newEnabled);
      // Notify the agent so it can skip audio processing when muted
      try {
        room.localParticipant.publishData(
          new TextEncoder().encode(JSON.stringify({ muted: !newEnabled })),
          { reliable: true, topic: "mic_muted" },
        );
      } catch (err) {
        console.warn("Failed to publish mic mute state:", err);
      }
    } else {
      // Pre-set state before connecting
      setIsAudioEnabled((prev) => !prev);
    }
  }, [room, isAudioEnabled]);

  const flipCamera = useCallback(async () => {
    // Always update local facing state so CameraView can flip even without LiveKit room.
    const newFacing = !isFrontCamera;
    setIsFrontCamera(newFacing);
    isFrontCameraRef.current = newFacing;

    if (!room) {
      // No LiveKit session — local state already toggled above, just return
      return;
    }

    try {
      // Query local devices and switch to the opposite camera.
      const devices = await Room.getLocalDevices("videoinput");
      const targetFacing = newFacing ? "front" : "back";

      let targetDevice = devices.find((device) =>
        device.label.toLowerCase().includes(targetFacing),
      );

      if (!targetDevice && targetFacing === "back") {
        targetDevice = devices.find(
          (device) =>
            device.label.toLowerCase().includes("rear") ||
            device.label.toLowerCase().includes("environment"),
        );
      }

      if (!targetDevice && devices.length >= 2) {
        const currentDevice = await room.localParticipant
          .getTrackPublication(Track.Source.Camera)
          ?.videoTrack?.getDeviceId();
        targetDevice = devices.find((d) => d.deviceId !== currentDevice);
      }

      if (!targetDevice) {
        console.warn("No alternate camera device found");
        setIsFrontCamera(!newFacing);
        isFrontCameraRef.current = !newFacing;
        return;
      }

      await room.switchActiveDevice("videoinput", targetDevice.deviceId);
    } catch (err) {
      console.error("Error flipping camera:", err);
      // Revert local state if switch fails while connected.
      setIsFrontCamera(!newFacing);
      isFrontCameraRef.current = !newFacing;
    }
  }, [room, isFrontCamera]);

  const dismissOutfit = useCallback(() => {
    setCurrentOutfit(null);
    setOutfitBuffer([]);
    setExpectedItemCount(0);
    setIsOutfitLoading(false);
    // Clear multi-outfit state
    setOutfitGroups(null);
    setActiveOutfitIndex(0);
    totalOutfitsRef.current = 1;
    outfitBuffersRef.current = new Map();
    outfitMetaRef.current = new Map();
    pendingItemsRef.current = new Map();
    if (outfitLoadingTimeoutRef.current) {
      clearTimeout(outfitLoadingTimeoutRef.current);
      outfitLoadingTimeoutRef.current = null;
    }
  }, []);

  const dismissFitPreference = useCallback(() => {
    setFitPreferencePrompt(null);
  }, []);

  const isAutoModeRef = useRef(false);
  useEffect(() => {
    isAutoModeRef.current = isAutoMode;
  }, [isAutoMode]);

  const toggleAutoMode = useCallback((): "not_connected" | "not_ready" | "toggled" => {
    const currentRoom = roomRef.current;
    if (!currentRoom || currentRoom.state !== ConnectionState.Connected) {
      console.warn("Cannot toggle auto mode: room not connected");
      return "not_connected";
    }
    if (!isAgentReadyRef.current) {
      console.warn("Cannot toggle auto mode: agent not yet ready");
      return "not_ready";
    }

    const newEnabled = !isAutoModeRef.current;
    setIsAutoMode(newEnabled);
    if (newEnabled) {
      setAutoCapturedItems([]);
      pendingSnapsRef.current.clear();
      preResolvedRef.current.clear();
    }
    const payload = JSON.stringify({ enabled: newEnabled });
    currentRoom.localParticipant.publishData(new TextEncoder().encode(payload), {
      reliable: true,
      topic: "auto_mode",
    });
    console.log(`[AutoMode] Toggled: ${newEnabled ? "ON" : "OFF"}`);
    return "toggled";
  }, []);

  return {
    connectionStatus,
    error,
    room,
    localParticipant,
    remoteParticipants,
    agentState,
    agentTranscript,
    userTranscript,
    isVideoEnabled,
    isAudioEnabled,
    toggleVideo,
    toggleAudio,
    flipCamera,
    isFrontCamera,
    connect,
    disconnect,
    audioLevel,
    currentOutfit,
    isOutfitLoading,
    outfitLoadingTimedOut,
    dismissOutfit,
    outfitGroups,
    activeOutfitIndex,
    setActiveOutfitIndex,
    isMultiOutfit,
    fitPreferencePrompt,
    dismissFitPreference,
    isAutoMode,
    isAgentReady,
    toggleAutoMode,
    autoCapturedItems,
    isAutoStable,
    autoStableCount,
  };
}
