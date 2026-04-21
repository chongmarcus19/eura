/**
 * useEuraSidecar — Data channel hook (replaces LiveKit data channel)
 *
 * Connects to the WebSocket sidecar on our backend for all non-voice data:
 * outfit cards, auto-capture signals, visualization results, etc.
 *
 * Voice flows through Hume EVI (useHumeEVI).
 * Data flows through this WebSocket (useEuraSidecar).
 */

import { useState, useCallback, useEffect, useRef } from "react";
import { ensureValidToken } from "../services/api/auth.service";
import { API_BASE_URL } from "../services/api/config";

// Types shared with other components (previously exported from useLiveKit)
export interface OutfitItem {
  item_id: string;
  category: string;
  color: string;
  display_name: string;
  description: string;
  image: string; // base64 JPEG
}

export interface OutfitGroup {
  label: string;
  items: OutfitItem[];
  score: number;
  reasoning: string;
  isComplete: boolean;
}

export interface AutoCaptureItem {
  item_id: string;
  image: string; // base64 JPEG
}

interface UseEuraSidecarOptions {
  /** Called when backend requests a snapshot (auto_snap_request). Return base64 JPEG. */
  onAutoSnapRequest?: (captureId: string) => Promise<string | null>;
}

interface UseEuraSidecarReturn {
  // Connection
  isConnected: boolean;
  isAgentReady: boolean;
  connectSidecar: (sessionId: string) => void;
  disconnectSidecar: () => void;

  // Outfit data (backend → frontend)
  currentOutfit: OutfitItem[] | null;
  isOutfitLoading: boolean;
  outfitLoadingTimedOut: boolean;
  dismissOutfit: () => void;

  // Multi-outfit support
  outfitGroups: OutfitGroup[] | null;
  activeOutfitIndex: number;
  setActiveOutfitIndex: (index: number) => void;
  isMultiOutfit: boolean;

  // Auto-capture (Laundry Mode)
  isAutoMode: boolean;
  toggleAutoMode: () => "not_connected" | "not_ready" | "toggled";
  autoCapturedItems: AutoCaptureItem[];
  isAutoStable: boolean;
  autoStableCount: number;

  // Visualization
  visualizationResult: { success: boolean; image?: string; error?: string } | null;

  // Frontend → backend commands
  sendMicMuted: (muted: boolean) => void;
  sendVisualizeOutfit: (itemIds: string[], gender: string) => void;
  sendCameraFrame: (jpegBytes: Uint8Array) => void;
  sendAddToCloset: (imageBytes: Uint8Array) => void;
  sendAddToContext: (imageBytes: Uint8Array) => void;
}

// Derive sidecar WebSocket URL from API base URL.
// Includes JWT token as query param so the sidecar can resolve user_id
// and MiraController loads the right closet/memory/profile.
async function getSidecarUrl(sessionId: string): Promise<string> {
  const base = API_BASE_URL.replace(/^http/, "ws");
  const token = await ensureValidToken();
  const url = `${base}/ws/${sessionId}`;
  return token ? `${url}?token=${encodeURIComponent(token)}` : url;
}

const BINARY_CAMERA_FRAME = 0x01;
const BINARY_ADD_TO_CLOSET = 0x02;
const BINARY_ADD_TO_CONTEXT = 0x03;

const OUTFIT_LOADING_TIMEOUT = 60_000; // 60s — outfit generation can take a while

export function useEuraSidecar(options: UseEuraSidecarOptions = {}): UseEuraSidecarReturn {
  const onAutoSnapRequestRef = useRef(options.onAutoSnapRequest);
  onAutoSnapRequestRef.current = options.onAutoSnapRequest;

  const wsRef = useRef<WebSocket | null>(null);
  const currentSessionIdRef = useRef<string | null>(null);
  const [isConnected, setIsConnected] = useState(false);
  const [isAgentReady, setIsAgentReady] = useState(false);

  // Outfit state
  const [currentOutfit, setCurrentOutfit] = useState<OutfitItem[] | null>(null);
  const [outfitGroups, setOutfitGroups] = useState<OutfitGroup[] | null>(null);
  const [activeOutfitIndex, setActiveOutfitIndex] = useState(0);
  const [isOutfitLoading, setIsOutfitLoading] = useState(false);
  const [outfitLoadingTimedOut, setOutfitLoadingTimedOut] = useState(false);
  const outfitLoadingTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Pending outfit items (accumulate until header.total_items is reached)
  const pendingItemsRef = useRef<OutfitItem[]>([]);
  const expectedItemCountRef = useRef(0);
  const pendingGroupsRef = useRef<Map<number, { header: any; items: OutfitItem[] }>>(new Map());

  // Auto-capture state
  const [isAutoMode, setIsAutoMode] = useState(false);
  const [autoCapturedItems, setAutoCapturedItems] = useState<AutoCaptureItem[]>([]);
  const [isAutoStable, setIsAutoStable] = useState(false);
  const [autoStableCount, setAutoStableCount] = useState(0);

  // Visualization
  const [visualizationResult, setVisualizationResult] = useState<{
    success: boolean;
    image?: string;
    error?: string;
  } | null>(null);

  const sendJSON = useCallback((data: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(data));
    }
  }, []);

  const sendBinary = useCallback((typePrefix: number, data: Uint8Array) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      const message = new Uint8Array(1 + data.length);
      message[0] = typePrefix;
      message.set(data, 1);
      wsRef.current.send(message);
    }
  }, []);

  const handleMessage = useCallback((event: MessageEvent) => {
    if (typeof event.data !== "string") return;

    let msg: any;
    try {
      msg = JSON.parse(event.data);
    } catch {
      console.warn("[Sidecar] Invalid JSON received");
      return;
    }

    switch (msg.type) {
      case "agent_ready":
        setIsAgentReady(true);
        console.log("[Sidecar] Agent ready");
        break;

      case "outfit_header": {
        const outfitIdx = msg.outfit_index ?? 0;
        const totalOutfits = msg.total_outfits ?? 1;

        if (totalOutfits > 1) {
          // Multi-outfit: accumulate into groups
          pendingGroupsRef.current.set(outfitIdx, {
            header: msg,
            items: [],
          });
        } else {
          // Single outfit
          expectedItemCountRef.current = msg.total_items;
          pendingItemsRef.current = [];
          setIsOutfitLoading(true);
          setOutfitLoadingTimedOut(false);

          if (outfitLoadingTimer.current) clearTimeout(outfitLoadingTimer.current);
          outfitLoadingTimer.current = setTimeout(() => {
            setOutfitLoadingTimedOut(true);
          }, OUTFIT_LOADING_TIMEOUT);
        }
        break;
      }

      case "outfit_item": {
        const item: OutfitItem = {
          item_id: msg.item_id,
          category: msg.category,
          color: msg.color,
          display_name: msg.display_name,
          description: msg.description || msg.display_name,
          image: msg.image,
        };

        const outfitIdx = msg.outfit_index ?? 0;
        const totalOutfits = (msg as any).total_outfits ?? 1;

        if (totalOutfits > 1 || pendingGroupsRef.current.has(outfitIdx)) {
          // Multi-outfit
          const group = pendingGroupsRef.current.get(outfitIdx);
          if (group) {
            group.items.push(item);
            // Check if this group is complete
            if (group.items.length >= group.header.total_items) {
              // Check if ALL groups are complete
              const allGroups = Array.from(pendingGroupsRef.current.values());
              const allComplete = allGroups.every((g) => g.items.length >= g.header.total_items);
              if (allComplete && allGroups.length >= (allGroups[0]?.header.total_outfits ?? 1)) {
                const groups: OutfitGroup[] = allGroups.map((g) => ({
                  label: g.header.label || `Option ${g.header.outfit_index + 1}`,
                  items: g.items,
                  score: g.header.score,
                  reasoning: g.header.reasoning || "",
                  isComplete: true,
                }));
                setOutfitGroups(groups);
                setCurrentOutfit(groups[0]?.items ?? null);
                setActiveOutfitIndex(0);
                setIsOutfitLoading(false);
                if (outfitLoadingTimer.current) clearTimeout(outfitLoadingTimer.current);
                pendingGroupsRef.current.clear();
              }
            }
          }
        } else {
          // Single outfit
          pendingItemsRef.current.push(item);
          if (pendingItemsRef.current.length >= expectedItemCountRef.current) {
            setCurrentOutfit([...pendingItemsRef.current]);
            setIsOutfitLoading(false);
            if (outfitLoadingTimer.current) clearTimeout(outfitLoadingTimer.current);
            pendingItemsRef.current = [];
          }
        }
        break;
      }

      case "visualization_result":
        setVisualizationResult({
          success: msg.success,
          image: msg.image,
          error: msg.error,
        });
        break;

      case "auto_snap_request": {
        const captureId = msg.capture_id;
        console.log("[Sidecar] Auto-snap request:", captureId);
        const handler = onAutoSnapRequestRef.current;
        if (handler) {
          handler(captureId)
            .then((base64) => {
              if (base64) {
                // Send captured frame back to backend
                const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
                sendBinary(BINARY_CAMERA_FRAME, bytes);
              }
            })
            .catch((err) => {
              console.warn("[Sidecar] Auto-snap capture failed:", err);
            });
        }
        break;
      }

      case "auto_snap_confirmed":
        setAutoCapturedItems((prev) => {
          const existing = prev.find((i) => i.item_id === msg.capture_id);
          if (existing) return prev;
          return [...prev, { item_id: msg.capture_id, image: "" }];
        });
        break;

      case "auto_snap_rejected":
        setAutoCapturedItems((prev) => prev.filter((i) => i.item_id !== msg.capture_id));
        break;

      case "auto_capture_stable":
        setIsAutoStable(true);
        setAutoStableCount(msg.item_count);
        break;

      case "auto_capture_summary":
        console.log("[Sidecar] Auto-capture summary:", msg.total_added, "items");
        break;

      default:
        console.log("[Sidecar] Unknown message type:", msg.type);
    }
  }, []);

  const connectSidecar = useCallback(
    async (sessionId: string) => {
      // Skip if we're already connected (or connecting) to this session.
      // Prevents thrashing when the caller's effect re-fires with the same
      // session_id — each reconnect wipes controller state on the backend.
      if (
        currentSessionIdRef.current === sessionId &&
        wsRef.current &&
        (wsRef.current.readyState === WebSocket.OPEN ||
          wsRef.current.readyState === WebSocket.CONNECTING)
      ) {
        return;
      }

      if (wsRef.current) {
        wsRef.current.close();
      }

      currentSessionIdRef.current = sessionId;
      const url = await getSidecarUrl(sessionId);
      console.log(`[Sidecar] Connecting to ${url.split("?")[0]}`);

      const ws = new WebSocket(url);
      ws.onopen = () => {
        console.log("[Sidecar] Connected");
        setIsConnected(true);
      };
      ws.onmessage = handleMessage;
      ws.onerror = (e) => {
        console.error("[Sidecar] WebSocket error:", e);
      };
      ws.onclose = () => {
        console.log("[Sidecar] Disconnected");
        setIsConnected(false);
        setIsAgentReady(false);
        if (wsRef.current === ws) {
          currentSessionIdRef.current = null;
        }
      };

      wsRef.current = ws;
    },
    [handleMessage],
  );

  const disconnectSidecar = useCallback(() => {
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    currentSessionIdRef.current = null;
    setIsConnected(false);
    setIsAgentReady(false);
  }, []);

  const dismissOutfit = useCallback(() => {
    setCurrentOutfit(null);
    setOutfitGroups(null);
    setActiveOutfitIndex(0);
    setIsOutfitLoading(false);
    setOutfitLoadingTimedOut(false);
    setVisualizationResult(null);
    pendingItemsRef.current = [];
    pendingGroupsRef.current.clear();
  }, []);

  const toggleAutoMode = useCallback((): "not_connected" | "not_ready" | "toggled" => {
    if (!isConnected) return "not_connected";
    if (!isAgentReady) return "not_ready";

    const newState = !isAutoMode;
    setIsAutoMode(newState);
    if (!newState) {
      setAutoCapturedItems([]);
      setIsAutoStable(false);
      setAutoStableCount(0);
    }
    sendJSON({ type: "auto_mode", enabled: newState });
    return "toggled";
  }, [isConnected, isAgentReady, isAutoMode, sendJSON]);

  // Frontend → backend commands
  const sendMicMuted = useCallback(
    (muted: boolean) => {
      sendJSON({ type: "mic_muted", muted });
    },
    [sendJSON],
  );

  const sendVisualizeOutfit = useCallback(
    (itemIds: string[], gender: string) => {
      sendJSON({ type: "visualize_outfit", item_ids: itemIds, mannequin_gender: gender });
    },
    [sendJSON],
  );

  const sendCameraFrame = useCallback(
    (jpegBytes: Uint8Array) => {
      sendBinary(BINARY_CAMERA_FRAME, jpegBytes);
    },
    [sendBinary],
  );

  const sendAddToCloset = useCallback(
    (imageBytes: Uint8Array) => {
      sendBinary(BINARY_ADD_TO_CLOSET, imageBytes);
    },
    [sendBinary],
  );

  const sendAddToContext = useCallback(
    (imageBytes: Uint8Array) => {
      sendBinary(BINARY_ADD_TO_CONTEXT, imageBytes);
    },
    [sendBinary],
  );

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      if (outfitLoadingTimer.current) {
        clearTimeout(outfitLoadingTimer.current);
      }
    };
  }, []);

  return {
    isConnected,
    isAgentReady,
    connectSidecar,
    disconnectSidecar,
    currentOutfit,
    isOutfitLoading,
    outfitLoadingTimedOut,
    dismissOutfit,
    outfitGroups,
    activeOutfitIndex,
    setActiveOutfitIndex,
    isMultiOutfit: (outfitGroups?.length ?? 0) > 1,
    isAutoMode,
    toggleAutoMode,
    autoCapturedItems,
    isAutoStable,
    autoStableCount,
    visualizationResult,
    sendMicMuted,
    sendVisualizeOutfit,
    sendCameraFrame,
    sendAddToCloset,
    sendAddToContext,
  };
}
