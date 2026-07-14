import React, { useState, useEffect, useRef, useCallback, useMemo } from "react";
import {
  View,
  Text,
  Pressable,
  ScrollView,
  TouchableOpacity,
  ActivityIndicator,
  Alert,
  FlatList,
  KeyboardAvoidingView,
  Platform,
  Keyboard,
  useWindowDimensions,
  Linking,
} from "react-native";
import { Image } from "expo-image";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";
import { Camera } from "expo-camera";
import {
  Menu,
  Mic,
  MicOff,
  RotateCcw,
  MessageCircle,
  Camera as CameraIcon,
} from "lucide-react-native";
import Animated, {
  FadeIn,
  FadeOut,
  SlideInDown,
  SlideOutDown,
  runOnJS,
} from "react-native-reanimated";
import { GestureDetector, Gesture } from "react-native-gesture-handler";
import { useRoute } from "@react-navigation/native";
import { format } from "date-fns";
import { FeatureFlags } from "../config/featureFlags";
import * as ImagePicker from "expo-image-picker";
import { MiraOrb } from "../components/MiraOrb";
import { useTheme } from "../theme/ThemeContext";
import { LinearGradient } from "expo-linear-gradient";
import { useSidebar } from "../contexts/SidebarContext";
import { useHumeEVI } from "../hooks/useHumeEVI";
import {
  useEuraSidecar,
  type OutfitItem,
  type OutfitGroup,
  type CameraFeedback,
} from "../hooks/useEuraSidecar";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { outfitService } from "../services/api/outfit.service";
import { trackOutfitDismissed, trackOutfitRegenerated } from "../services/api/tracking.service";
import { CameraInvocationSheet } from "../components/live/CameraInvocationSheet";
import { withAlpha } from "../utils/withAlpha";
import { useConversation } from "../hooks/useConversation";
import { MessageBubble } from "../components/chat/MessageBubble";
import { MessageInput } from "../components/chat/MessageInput";
import { TypingIndicator } from "../components/chat/TypingIndicator";
import type { Message as ChatMessage, MessageAttachment } from "../services/api/types";
import type { BridgeParams } from "../types/navigation";
import { usePostOnboardingBridge } from "../hooks/usePostOnboardingBridge";
import { BridgeStyleRead } from "../components/BridgeStyleRead";
import { BridgeOutfitCard } from "../components/BridgeOutfitCard";
import { BridgeHandoff } from "../components/BridgeHandoff";
import { BridgeItemComment } from "../components/BridgeItemComment";
import { BridgeOutcomePrompt } from "../components/BridgeOutcomePrompt";
import { BridgeCollage } from "../components/BridgeCollage";
import { OutfitCarousel } from "../components/live/OutfitCarousel";
import { useScheduleState } from "../components/live/SchedulePanel";

interface Message {
  role: "user" | "mira";
  text: string;
}

/**
 * The turn we inject when the user hands Eura a photo. Hume treats it as a user turn, so it shows
 * in the transcript as the user's line — which is honest, since they did just show her something.
 */
const SHOW_EURA_PROMPT = "Here — take a look at this.";

export function LiveScreen() {
  const { colors, colorScheme } = useTheme();
  const { width: screenWidth } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const sidebarContext = useSidebar();
  const { setSidebarVisible, setActiveScreen } = sidebarContext;
  const [showGreeting, setShowGreeting] = useState(false);

  // Bridge: extract nav params
  const route = useRoute();
  const bridgeParams = (route.params as BridgeParams | undefined) ?? {};
  const [isVisualizingOutfit, setIsVisualizingOutfit] = useState(false);
  const [isSavingOutfit, setIsSavingOutfit] = useState(false);
  const [savedMessageIds, setSavedMessageIds] = useState<Set<string>>(new Set());
  const [savingMessageId, setSavingMessageId] = useState<string | null>(null);
  const [visualizedImage, setVisualizedImage] = useState<string | null>(null);

  // Interaction mode: voice (camera + Hume EVI) or text (chat)
  const [interactionMode, setInteractionMode] = useState<"voice" | "text">("voice");

  // Text mode state
  const {
    messages: chatMessages,
    isLoading: isChatLoading,
    isSending: isChatSending,
    error: conversationError,
    startNewConversation,
    sendMessage: sendChatMessage,
    setError: setChatError,
    clearError: clearConversationError,
  } = useConversation();
  const [chatInputText, setChatInputText] = useState("");
  const [chatAttachment, setChatAttachment] = useState<{ uri: string; base64: string } | null>(
    null,
  );
  const chatListRef = useRef<FlatList>(null);
  const hasStartedConversation = useRef(false);
  const prevMessageCount = useRef(0);
  const [textModeOutfit, setTextModeOutfit] = useState<OutfitItem[] | null>(null);
  const scrollChatToBottom = useCallback((animated = true) => {
    requestAnimationFrame(() => {
      chatListRef.current?.scrollToEnd({ animated });
    });
  }, []);

  // Post-onboarding bridge
  const bridge = usePostOnboardingBridge({
    fromOnboarding: bridgeParams.fromOnboarding,
    colorPalette: bridgeParams.colorPalette,
    gender: bridgeParams.gender,
    aestheticPicks: bridgeParams.aestheticPicks,
  });

  const isBridgeActive = !["inactive", "complete", "dormant", "loading", "adding"].includes(
    bridge.phase,
  );
  const isBridgeInProgress = !["inactive", "complete"].includes(bridge.phase);

  // Camera invocation state. `invitedByEura` matters for the SILENT no: if SHE asked and the user
  // closes the camera without showing her, that's a decline she needs to hear about. A user who
  // opened the camera themselves and thought better of it has declined nothing.
  const [isCameraOpen, setIsCameraOpen] = useState(false);
  const [invitedByEura, setInvitedByEura] = useState(false);
  const photoSentRef = useRef(false);
  // Mirrors isCameraOpen for the invoke guard, which is memoised with no deps (it's an option to
  // useEuraSidecar, so it must be stable) and would otherwise read a stale `false` forever.
  const isCameraOpenRef = useRef(false);
  // The invoke handler is defined before useEuraSidecar (it's an option to it), so it reaches the
  // sender through a ref rather than a use-before-declare.
  const sendCameraFeedbackRef = useRef<((fb: CameraFeedback) => void) | null>(null);

  // Hume EVI (voice) + Eura Sidecar (data channel)
  const {
    connectionStatus,
    error,
    agentState,
    agentTranscript,
    userTranscript,
    isAudioEnabled,
    toggleAudio,
    setMicPaused,
    isSessionActive,
    connect: connectVoice,
    disconnect: disconnectVoice,
    sendUserInput,
    chatId,
  } = useHumeEVI();

  // Eura asked to look. Ask for the camera at THIS moment if we've never asked — she's just given
  // the user a reason, which beats a cold permission prompt at launch. If it's denied, tell her so
  // she stops offering something that can't happen.
  const handleEuraInvokedCamera = useCallback(async () => {
    // She asked twice — Hume splits an utterance into two turns and she can invoke on both. The
    // backend also guards this, but the phone is the one that actually knows, so guard here too.
    if (isCameraOpenRef.current) return;

    const current = await Camera.getCameraPermissionsAsync();
    let granted = current.status === "granted";
    if (!granted && current.canAskAgain) {
      granted = (await Camera.requestCameraPermissionsAsync()).status === "granted";
    }
    if (!granted) {
      sendCameraFeedbackRef.current?.({ available: false });
      return;
    }
    photoSentRef.current = false;
    setInvitedByEura(true);
    setIsCameraOpen(true);
    sendCameraFeedbackRef.current?.({ open: true });
  }, []);

  const sidecarOptions = useMemo(
    () => ({ onCameraInvoke: handleEuraInvokedCamera }),
    [handleEuraInvokedCamera],
  );

  const {
    isConnected: isSidecarConnected,
    connectSidecar,
    disconnectSidecar,
    sendCameraFeedback,
    currentOutfit,
    isOutfitLoading,
    outfitLoadingTimedOut,
    dismissOutfit,
    outfitGroups,
    activeOutfitIndex,
    setActiveOutfitIndex,
    isMultiOutfit,
    sendInvocationFrame,
  } = useEuraSidecar(sidecarOptions);

  // The photo is in flight (sending → backend camera read → her turn). The sheet is already gone,
  // so the voice screen has to be the one that says "she's looking at it".
  const [isShowingEura, setIsShowingEura] = useState(false);
  const audioLevel = 0; // TODO: derive from Hume emotion data or audio module
  const [fitPreferencePrompt] = useState<{
    options: { value: string; label: string; description: string }[];
  } | null>(null); // TODO: re-implement if needed
  const dismissFitPreference = useCallback(() => {}, []);

  // Connect both voice + sidecar together
  const connect = useCallback(async () => {
    await connectVoice();
  }, [connectVoice]);

  const disconnect = useCallback(async () => {
    await disconnectVoice();
    disconnectSidecar();
  }, [disconnectVoice, disconnectSidecar]);

  // The sidecar carries camera frames and outfit cards for a LIVE coaching session, so Hume's
  // chatId is the only session it ever needs. It used to ALSO connect under a locally-minted id so
  // auto-capture could stream frames with the voice off — auto-capture is gone, and that fallback
  // had become pure cost: every session opened a local-id socket and then immediately threw it away
  // for the chatId one. Each throwaway disconnect can trip the backend's session-end teardown, which
  // evicts the per-user controller — and takes the pending camera frame down with it.
  useEffect(() => {
    if (chatId && connectionStatus === "connected") {
      connectSidecar(chatId);
    }
  }, [chatId, connectionStatus, connectSidecar]);

  // Hand a photo to Eura and prompt her to react to it.
  //
  // The photo goes over the sidecar socket and the turn that makes her speak goes over the Hume
  // socket — two sockets with no ordering between them. So we wait for the backend to ack that its
  // camera read landed before prompting her; otherwise she'd answer about a photo she hasn't
  // finished looking at. The ack self-resolves on a timeout, so a slow or broken read costs her the
  // detail of the read, never her voice.
  // Runs in the BACKGROUND — the camera sheet closes the moment the user taps "Show Eura", so this
  // must never throw at a component that's already gone. It owns its own failure surfacing.
  const handleShowEuraPhoto = useCallback(
    async (base64: string) => {
      setIsShowingEura(true);
      photoSentRef.current = true; // they showed her — closing the sheet now is not a decline
      try {
        const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));

        const ack = await sendInvocationFrame(bytes);
        if (ack === "superseded") return; // a newer photo owns the turn now
        if (ack === "not_connected") {
          Alert.alert("Couldn't reach Eura", "The photo didn't send. Try showing her again.");
          return;
        }

        if (!sendUserInput(SHOW_EURA_PROMPT)) {
          Alert.alert("Eura isn't listening", "Reconnect to Eura and show her again.");
        }
      } catch (err) {
        console.warn("[LiveScreen] Show Eura failed:", err);
        Alert.alert("Couldn't reach Eura", "The photo didn't send. Try showing her again.");
      } finally {
        setIsShowingEura(false);
      }
    },
    [sendInvocationFrame, sendUserInput],
  );

  // Derived state
  const getOrbState = (): "idle" | "listening" | "thinking" => {
    // The connect costs 2-3s now that she no longer pre-connects. The orb carries it: "thinking"
    // is her waking up. An idle orb for three seconds after a tap just reads as a dropped tap.
    if (connectionStatus === "connecting") return "thinking";
    switch (agentState) {
      case "listening":
        return "listening";
      case "thinking":
        return "thinking";
      case "speaking":
        return "idle";
      default:
        return "idle";
    }
  };
  // The call, not the socket. A suspended session has no socket but is still a call, and the mute
  // button has to stay on screen — it's the control the user needs to bring her back.
  const hasLiveStarted = isSessionActive || connectionStatus !== "disconnected";
  // Parked to save Hume minutes. She's still in the call; the mic is just cold.
  const isVoiceSuspended = isSessionActive && connectionStatus === "disconnected";
  const displayedOutfit = interactionMode === "voice" ? currentOutfit : textModeOutfit;
  const activeDisplayedOutfit =
    isMultiOutfit && outfitGroups
      ? (outfitGroups[activeOutfitIndex]?.items ?? null)
      : displayedOutfit;

  // Build conversation from transcripts
  const conversation: Message[] = [];
  if (userTranscript) conversation.push({ role: "user", text: userTranscript });

  const VoiceWaveIcon = ({ color = "#F7F6F3" }: { color?: string }) => (
    <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 2 }}>
      <View
        style={{ width: 3, height: 8, borderRadius: 2, backgroundColor: color, opacity: 0.8 }}
      />
      <View style={{ width: 3, height: 14, borderRadius: 2, backgroundColor: color }} />
      <View
        style={{ width: 3, height: 10, borderRadius: 2, backgroundColor: color, opacity: 0.9 }}
      />
      <View
        style={{ width: 3, height: 6, borderRadius: 2, backgroundColor: color, opacity: 0.7 }}
      />
    </View>
  );
  if (agentTranscript) conversation.push({ role: "mira", text: agentTranscript });

  // --- Schedule/save state (extracted to hook) ---
  const dismissOutfitCore = useCallback(() => {
    // Track dismiss before clearing state (fire-and-forget)
    const outfitToTrack = activeDisplayedOutfit ?? displayedOutfit;
    if (outfitToTrack && outfitToTrack.length > 0) {
      trackOutfitDismissed(outfitToTrack.map((i) => i.item_id).filter(Boolean));
    }
    dismissOutfit();
    setTextModeOutfit(null);
    setVisualizedImage(null);
  }, [dismissOutfit, activeDisplayedOutfit, displayedOutfit]);

  const schedule = useScheduleState({
    isMultiOutfit,
    activeOutfitIndex,
    dismissDisplayedOutfit: dismissOutfitCore,
  });

  const dismissDisplayedOutfit = useCallback(() => {
    dismissOutfitCore();
    schedule.setPerOutfitState(new Map());
    schedule.resetSaveState();
  }, [dismissOutfitCore, schedule]);

  // Visualization state: merge per-outfit and shared
  const effectiveVisualizedImage = isMultiOutfit
    ? schedule.effectiveVisualizedImage
    : visualizedImage;

  // Clean up auto-dismiss timer on unmount
  useEffect(() => {
    return () => {
      if (schedule.autoDismissTimer.current) {
        clearTimeout(schedule.autoDismissTimer.current);
      }
    };
  }, []);

  // --- Effects ---
  useEffect(() => {
    setActiveScreen("Live");
    if (!bridgeParams.fromOnboarding) {
      (async () => {
        try {
          const hasSeenGreeting = await AsyncStorage.getItem("hasSeenMiraGreeting");
          if (!hasSeenGreeting) setShowGreeting(true);
        } catch (error) {
          console.error("Error loading greeting status:", error);
        }
      })();
    }
    // Camera permission is deliberately NOT requested here. Eura is voice-first and blind by
    // default — a user who never grants the camera should still get the whole coaching product.
    // We ask at the moment she's actually invited to look (handleOpenCamera).
  }, []);

  // Eura starts OFF. She used to pre-connect here on mount, which bought 2-3s on the orb tap and
  // cost the thing the product actually claims: "button-activated voice, no always-on mic". It also
  // fired the iOS mic-permission prompt at launch (NativeAudio.getPermissions() *asks*), before
  // she'd given anyone a reason to say yes — the same cold gate we deleted for the camera in #381 —
  // and it opened a billed Hume session on every app open, including through the whole onboarding
  // bridge, where a live mic sat listening to her own pre-rendered voice. The orb is the button.

  // The mic follows her to the screen. A live session survives a trip to Mart (she suggests a
  // jacket, you go look at it, you come back and she still remembers) — but capture does not, so
  // "not on screen" is never "still listening". Her voice still plays: you asked, you're owed the
  // answer. The user's own mute is honoured underneath this (see setMicPaused).
  const isEuraOnScreen = sidebarContext.activeScreen === "Live" && interactionMode === "voice";
  useEffect(() => {
    setMicPaused(!isEuraOnScreen);
  }, [isEuraOnScreen, setMicPaused]);

  // Eura goes blind whenever the user leaves the Live screen, switches to text, or drops the voice
  // session — the camera must never outlive the invocation that opened it.
  useEffect(() => {
    const canInvoke = isEuraOnScreen && connectionStatus === "connected";
    if (!canInvoke && isCameraOpen) {
      setIsCameraOpen(false);
    }
  }, [isEuraOnScreen, connectionStatus, isCameraOpen]);

  // --- Handlers ---
  // Ask for the camera only when Eura is actually being invited to look. Declining costs the user
  // this one photo, never the conversation.
  const handleOpenCamera = useCallback(async () => {
    const { status } = await Camera.requestCameraPermissionsAsync();
    if (status !== "granted") {
      Alert.alert(
        "Camera access needed",
        "Eura needs the camera to see what you're showing her. She'll keep working without it — you just won't be able to show her things.",
        [
          { text: "Not now", style: "cancel" },
          { text: "Open Settings", onPress: () => Linking.openSettings() },
        ],
      );
      return;
    }
    photoSentRef.current = false;
    setInvitedByEura(false);
    setIsCameraOpen(true);
    sendCameraFeedback({ open: true });
  }, [sendCameraFeedback]);

  // Closing the camera. If SHE asked to see and they closed it without showing her, that's the
  // silent no — she needs to hear it, or she'll cheerfully ask again two turns later.
  const handleCloseCamera = useCallback(() => {
    setIsCameraOpen(false);
    // The camera is down, and if SHE asked and they showed her nothing, that's the silent no.
    sendCameraFeedback({
      open: false,
      ...(invitedByEura && !photoSentRef.current ? { declined: true } : {}),
    });
    setInvitedByEura(false);
  }, [invitedByEura, sendCameraFeedback]);

  const handleConnect = async () => {
    // Keyed on the CALL, not the socket: while suspended there's no socket, but the user is still
    // in a conversation, so the orb must hang up — not cheerfully start a second one on top.
    if (isSessionActive) {
      await disconnect();
    } else if (connectionStatus === "connecting") {
      // Don't toggle during connection — just wait
      return;
    } else {
      await connect();
      try {
        await AsyncStorage.setItem("hasSeenMiraGreeting", "true");
      } catch {}
      setShowGreeting(false);
    }
  };

  const handleVisualizeOutfit = async () => {
    const items = activeDisplayedOutfit;
    if (!items || items.length === 0) return;
    setIsVisualizingOutfit(true);
    try {
      const itemIds = items.map((item) => item.item_id);
      const result = await outfitService.visualizeOutfit({ itemIds });
      if (result.success && result.image) {
        if (isMultiOutfit) {
          schedule.updatePerOutfitState(activeOutfitIndex, { visualizedImage: result.image });
        } else {
          setVisualizedImage(result.image);
        }
      } else {
        Alert.alert("Error", result.error || "Failed to visualize outfit");
      }
    } catch (error: any) {
      Alert.alert("Error", error.message || "Failed to visualize outfit");
    } finally {
      setIsVisualizingOutfit(false);
    }
  };

  const handleSaveOutfit = async () => {
    const items = activeDisplayedOutfit;
    if (!items || items.length === 0) return;
    setIsSavingOutfit(true);
    try {
      const itemIds = items.map((item) => item.item_id);
      const outfit = await outfitService.createOutfit({
        name: `Eura's ${items[0]?.display_name || "Outfit"}`,
        itemIds,
      });
      if (isMultiOutfit) {
        schedule.updatePerOutfitState(activeOutfitIndex, {
          saveState: "saved",
          savedOutfitId: outfit.id,
        });
      } else {
        schedule.setSavedOutfitId(outfit.id);
        schedule.setSaveState("saved");
      }
    } catch (error: any) {
      Alert.alert("Error", "Failed to save outfit");
    } finally {
      setIsSavingOutfit(false);
    }
  };

  // --- Mode switching ---
  const switchToTextMode = useCallback(async () => {
    setInteractionMode("text");
    if (!hasStartedConversation.current) {
      try {
        await startNewConversation();
        hasStartedConversation.current = true;
      } catch (err) {
        throw err;
      }
    }
  }, [startNewConversation]);

  const switchToVoiceMode = useCallback(async () => {
    setInteractionMode("voice");
  }, []);

  const modeSwipeGesture = Gesture.Pan()
    .activeOffsetX([-40, 40])
    .failOffsetY([-20, 20])
    .onEnd((event) => {
      if (
        event.translationX < -80 &&
        Math.abs(event.translationX) > Math.abs(event.translationY) * 2
      )
        runOnJS(switchToTextMode)();
      else if (
        event.translationX > 80 &&
        Math.abs(event.translationX) > Math.abs(event.translationY) * 2
      )
        runOnJS(switchToVoiceMode)();
    });

  // --- Text mode chat handlers ---
  const handleChatSend = useCallback(async () => {
    const text = chatInputText.trim();
    if (!text && !chatAttachment) return;
    const attachments = chatAttachment
      ? [{ type: "image" as const, data: chatAttachment.base64 }]
      : undefined;
    setChatInputText("");
    setChatAttachment(null);
    await sendChatMessage(text || "What do you think of this?", attachments);
  }, [chatInputText, chatAttachment, sendChatMessage]);

  const handleChatAttach = useCallback(async () => {
    try {
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ["images"],
        base64: true,
        quality: 0.8,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset?.base64) {
        setChatError("Selected image could not be processed. Try another photo.");
        return;
      }
      setChatAttachment({ uri: asset.uri, base64: asset.base64 });
    } catch {
      setChatError("Could not open photo library — check permissions");
    }
  }, [setChatError]);

  const handleSuggestionPress = useCallback(
    async (label: string) => {
      if (isChatSending) return;
      await sendChatMessage(label);
    },
    [sendChatMessage, isChatSending],
  );

  const handleActionPress = useCallback(
    async (action: { type: string; label: string; payload: any }) => {
      if (isChatSending) return;
      if (action.type === "outfit_preview" || action.type === "show_outfit") return;
      await sendChatMessage(action.label);
    },
    [sendChatMessage, isChatSending],
  );

  const handleOutfitAction = useCallback(
    async (action: "save" | "visualize", items: any[], messageId?: string) => {
      if (!items || items.length === 0) return;
      if (action === "save") {
        setIsSavingOutfit(true);
        if (messageId) setSavingMessageId(messageId);
        try {
          const itemIds = items.map((item: any) => item.item_id);
          const outfit = await outfitService.createOutfit({
            name: `Eura's ${items[0]?.display_name || "Outfit"}`,
            itemIds,
          });
          schedule.setSavedOutfitId(outfit.id);
          schedule.setSaveState("saved");
          if (messageId) {
            setSavedMessageIds((prev) => new Set(prev).add(messageId));
          }
        } catch {
          Alert.alert("Error", "Failed to save outfit");
        } finally {
          setIsSavingOutfit(false);
          setSavingMessageId(null);
        }
      } else if (action === "visualize") {
        setIsVisualizingOutfit(true);
        try {
          const itemIds = items.map((item: any) => item.item_id);
          const result = await outfitService.visualizeOutfit({ itemIds });
          if (result.success && result.image) {
            setVisualizedImage(result.image);
            setTextModeOutfit(items as OutfitItem[]);
          } else {
            Alert.alert("Error", result.error || "Failed to visualize outfit");
          }
        } catch (error: any) {
          Alert.alert("Error", error.message || "Failed to visualize outfit");
        } finally {
          setIsVisualizingOutfit(false);
        }
      }
    },
    [],
  );

  const renderChatMessage = useCallback(
    ({ item }: { item: ChatMessage }) => {
      const isSaved = savedMessageIds.has(item.id);
      const isSaving = savingMessageId === item.id;
      const saveState: "idle" | "saving" | "saved" = isSaved
        ? "saved"
        : isSaving
          ? "saving"
          : "idle";
      return (
        <MessageBubble
          message={item}
          onSuggestionPress={handleSuggestionPress}
          onActionPress={handleActionPress}
          onOutfitAction={handleOutfitAction}
          outfitSaveState={saveState}
          isVisualizingOutfit={isVisualizingOutfit}
        />
      );
    },
    [
      handleSuggestionPress,
      handleActionPress,
      handleOutfitAction,
      savedMessageIds,
      savingMessageId,
      isVisualizingOutfit,
    ],
  );

  const chatKeyExtractor = useCallback((item: ChatMessage) => item.id, []);

  // Chat scroll effects
  useEffect(() => {
    if (interactionMode === "text" && chatMessages.length > 0) {
      setTimeout(() => scrollChatToBottom(true), 100);
    }
  }, [chatMessages.length, interactionMode, scrollChatToBottom]);

  useEffect(() => {
    if (interactionMode !== "text") return;
    const showSub = Keyboard.addListener("keyboardDidShow", () => {
      setTimeout(() => scrollChatToBottom(false), 50);
    });
    return () => showSub.remove();
  }, [interactionMode, scrollChatToBottom]);

  // Clear stale text-mode outfit
  useEffect(() => {
    if (chatMessages.length === 0) return;
    for (let i = chatMessages.length - 1; i >= 0; i--) {
      const msg = chatMessages[i];
      if (msg.role !== "assistant") continue;
      const hasOutfit = msg.attachments?.some(
        (a: MessageAttachment) => a.type === "outfit" && typeof a.data === "string",
      );
      if (!hasOutfit) {
        setTextModeOutfit(null);
        schedule.resetSaveState();
      }
      return;
    }
  }, [chatMessages]);

  // No camera-permission gate here on purpose — voice must work whether or not she can ever see.

  return (
    <View style={{ flex: 1 }}>
      <View
        style={{
          flex: 1,
          backgroundColor: interactionMode === "text" ? colors.background : "#1C1C20",
        }}
      >
        {/* Voice mode has no camera preview — Eura is blind until she's invited to look. */}

        <GestureDetector gesture={modeSwipeGesture}>
          <SafeAreaView
            className="flex-1"
            pointerEvents={interactionMode === "text" ? "auto" : "box-none"}
            style={{
              backgroundColor: interactionMode === "text" ? colors.background : "transparent",
            }}
          >
            {/* Nav buttons */}
            {!isBridgeActive && (
              <View
                style={{ position: "absolute", top: 60, left: 16, zIndex: 9999 }}
                pointerEvents="box-none"
              >
                <TouchableOpacity
                  style={{
                    width: 48,
                    height: 48,
                    borderRadius: 24,
                    backgroundColor:
                      interactionMode === "text" ? colors.secondary : "rgba(13, 13, 15, 0.4)",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                  onPress={() => setSidebarVisible(true)}
                  accessibilityRole="button"
                  accessibilityLabel="Open navigation menu"
                >
                  <Menu
                    color={interactionMode === "text" ? colors.foreground : "#F7F6F3"}
                    size={24}
                  />
                </TouchableOpacity>
              </View>
            )}

            {/* Mode Toggle — Voice / Text + Auto lightning (top right) */}
            {!isBridgeActive && (
              <View
                style={{
                  position: "absolute",
                  top: 60,
                  right: 16,
                  zIndex: 9999,
                  flexDirection: "row",
                  gap: 8,
                  alignItems: "center",
                }}
                pointerEvents="box-none"
              >
                {interactionMode === "text" && (
                  <TouchableOpacity
                    accessibilityRole="button"
                    accessibilityLabel="Restart conversation"
                    onPress={() => {
                      Alert.alert(
                        "Restart chat?",
                        "This will clear your current conversation and start a new one.",
                        [
                          { text: "Cancel", style: "cancel" },
                          {
                            text: "Restart",
                            style: "destructive",
                            onPress: () => {
                              hasStartedConversation.current = true;
                              setTextModeOutfit(null);
                              setVisualizedImage(null);
                              schedule.resetSaveState();
                              startNewConversation();
                            },
                          },
                        ],
                      );
                    }}
                    style={{
                      width: 40,
                      height: 40,
                      borderRadius: 20,
                      backgroundColor:
                        interactionMode === "text" ? colors.secondary : "rgba(13, 13, 15, 0.4)",
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <RotateCcw
                      color={interactionMode === "text" ? colors.foreground : "#F7F6F3"}
                      size={18}
                    />
                  </TouchableOpacity>
                )}
                <View
                  style={{
                    flexDirection: "row",
                    backgroundColor:
                      interactionMode === "text" ? colors.secondary : "rgba(13, 13, 15, 0.4)",
                    borderRadius: 20,
                    padding: 2,
                  }}
                >
                  <TouchableOpacity
                    onPress={switchToVoiceMode}
                    style={{
                      paddingHorizontal: 12,
                      paddingVertical: 8,
                      borderRadius: 18,
                      backgroundColor:
                        interactionMode === "voice" ? "rgba(162, 167, 242, 0.3)" : "transparent",
                    }}
                    accessibilityRole="tab"
                    accessibilityLabel="Voice mode"
                    accessibilityState={{ selected: interactionMode === "voice" }}
                  >
                    <VoiceWaveIcon
                      color={interactionMode === "text" ? colors.foreground : "#F7F6F3"}
                    />
                  </TouchableOpacity>
                  <TouchableOpacity
                    onPress={switchToTextMode}
                    style={{
                      paddingHorizontal: 12,
                      paddingVertical: 8,
                      borderRadius: 18,
                      backgroundColor:
                        interactionMode === "text" ? "rgba(162, 167, 242, 0.3)" : "transparent",
                    }}
                    accessibilityRole="tab"
                    accessibilityLabel="Text mode"
                    accessibilityState={{ selected: interactionMode === "text" }}
                  >
                    <MessageCircle
                      size={18}
                      color={interactionMode === "text" ? colors.foreground : "#F7F6F3"}
                    />
                  </TouchableOpacity>
                </View>
              </View>
            )}

            {/* ===== TEXT MODE UI ===== */}
            {interactionMode === "text" && (
              <View style={{ flex: 1, backgroundColor: colors.background }}>
                <View style={{ height: 110, backgroundColor: colors.background }} />
                {conversationError && (
                  <TouchableOpacity
                    onPress={clearConversationError}
                    style={{
                      backgroundColor: colors.destructive,
                      paddingHorizontal: 16,
                      paddingVertical: 10,
                    }}
                    accessibilityRole="button"
                    accessibilityLabel="Dismiss error"
                  >
                    <Text style={{ color: "#fff", fontSize: 13 }}>
                      {conversationError} — tap to dismiss
                    </Text>
                  </TouchableOpacity>
                )}
                <KeyboardAvoidingView
                  style={{ flex: 1, backgroundColor: colors.background }}
                  behavior={Platform.OS === "ios" ? "padding" : "height"}
                  keyboardVerticalOffset={Platform.OS === "ios" ? 10 : 0}
                >
                  <FlatList
                    ref={chatListRef}
                    data={chatMessages}
                    renderItem={renderChatMessage}
                    keyExtractor={chatKeyExtractor}
                    contentContainerStyle={{ paddingTop: 8, paddingBottom: 16 }}
                    keyboardShouldPersistTaps="handled"
                    showsVerticalScrollIndicator={false}
                    ListEmptyComponent={
                      isChatLoading ? (
                        <View style={{ alignItems: "center", paddingTop: 40 }}>
                          <Text style={{ color: colors.mutedForeground, fontSize: 14 }}>
                            Starting conversation...
                          </Text>
                        </View>
                      ) : null
                    }
                    ListFooterComponent={isChatSending ? <TypingIndicator /> : null}
                    onContentSizeChange={() => {
                      // Only auto-scroll when new messages are added, not on re-renders (e.g. save state change)
                      if (chatMessages.length > prevMessageCount.current) {
                        prevMessageCount.current = chatMessages.length;
                        scrollChatToBottom(false);
                      }
                    }}
                  />
                  <MessageInput
                    value={chatInputText}
                    onChangeText={setChatInputText}
                    onSend={handleChatSend}
                    onAttach={handleChatAttach}
                    attachment={chatAttachment}
                    onRemoveAttachment={() => setChatAttachment(null)}
                    isSending={isChatSending}
                    bottomInset={insets.bottom}
                    onFocusInput={() => scrollChatToBottom(false)}
                  />
                </KeyboardAvoidingView>
              </View>
            )}

            {/* ===== VOICE MODE UI ===== */}
            {/* Post-Onboarding Bridge UI */}
            {isBridgeActive && (
              <Animated.View
                entering={FadeIn.duration(400)}
                className="absolute inset-0 z-50"
                style={{ backgroundColor: colors.background }}
              >
                <SafeAreaView className="flex-1">
                  {bridge.phase === "style_read" && bridge.styleRead && (
                    <BridgeStyleRead text={bridge.styleRead} />
                  )}
                  {(bridge.phase === "first_outfit" || bridge.phase === "iterating") &&
                    bridge.currentOutfit && (
                      <View className="flex-1 justify-center">
                        {bridge.showCollage ? (
                          <View className="flex-1 justify-center">
                            <BridgeCollage
                              itemIds={bridge.currentOutfit.items.map((i) => i.id)}
                              gender={bridgeParams.gender || "menswear"}
                            />
                            <Animated.View
                              entering={FadeIn.delay(1500).duration(400)}
                              className="items-center mt-4"
                            >
                              <TouchableOpacity
                                onPress={bridge.dismissCollage}
                                className="rounded-full px-8 py-3"
                                style={{ backgroundColor: colors.primary }}
                                accessibilityRole="button"
                                accessibilityLabel="Continue"
                              >
                                <Text
                                  className="text-base font-semibold"
                                  style={{ color: colors.primaryForeground }}
                                >
                                  Continue
                                </Text>
                              </TouchableOpacity>
                            </Animated.View>
                          </View>
                        ) : (
                          <BridgeOutfitCard
                            items={bridge.currentOutfit.items}
                            euraComment={bridge.euraComment}
                            swappingItemId={bridge.swappingItemId}
                            isRegenerating={bridge.isRegenerating}
                            currentOccasion={bridge.currentOccasion}
                            interactionCount={bridge.interactionCount}
                            onSwapItem={bridge.handleSwapItem}
                            onChangeScenario={bridge.handleChangeScenario}
                            onCommitLook={bridge.handleCommitLook}
                          />
                        )}
                      </View>
                    )}
                  {bridge.phase === "handoff" && (
                    <BridgeHandoff onAddClothes={bridge.enterAddMode} onSkip={bridge.skipToLater} />
                  )}
                  {bridge.phase === "real_outfit" && bridge.realOutfit && (
                    <View className="flex-1 justify-center px-6">
                      <Text
                        className="text-lg text-center mb-4"
                        style={{ color: colors.foreground }}
                      >
                        Here's your first outfit from your own closet
                      </Text>
                      {bridge.realOutfitScore !== null && bridge.realOutfitScore >= 60 && (
                        <BridgeOutcomePrompt
                          matchScore={bridge.realOutfitScore}
                          onOutcome={bridge.recordOutfitOutcome}
                        />
                      )}
                    </View>
                  )}
                  {bridge.phase === "outfit_outcome" && (
                    <View className="flex-1 items-center justify-center px-6">
                      <Text
                        className="text-xl text-center mb-4"
                        style={{ color: colors.foreground }}
                      >
                        This is what I do — anytime you need to get dressed, just ask.
                      </Text>
                      <TouchableOpacity
                        onPress={bridge.advance}
                        className="rounded-full px-6 py-3 mt-4"
                        style={{ backgroundColor: colors.primary }}
                        accessibilityRole="button"
                        accessibilityLabel="Got it"
                      >
                        <Text
                          className="text-base font-semibold"
                          style={{ color: colors.primaryForeground }}
                        >
                          Got it
                        </Text>
                      </TouchableOpacity>
                    </View>
                  )}
                  <View className="items-center pb-6 pt-2">
                    <MiraOrb state={bridge.isTTSSpeaking ? "listening" : "idle"} size="sm" />
                  </View>
                </SafeAreaView>
              </Animated.View>
            )}

            {/* Bridge toast */}
            {bridge.phase === "adding" && bridge.latestItemComment && (
              <BridgeItemComment comment={bridge.latestItemComment} />
            )}

            {/* Greeting Overlay */}
            {interactionMode === "voice" &&
              showGreeting &&
              !isBridgeInProgress &&
              !bridgeParams.fromOnboarding && (
                <Animated.View
                  entering={FadeIn}
                  exiting={FadeOut}
                  className="absolute inset-0 z-40 items-center justify-center px-6 bg-charcoal/60"
                >
                  <Pressable
                    className="absolute inset-0"
                    onPress={() => setShowGreeting(false)}
                    accessibilityRole="button"
                    accessibilityLabel="Dismiss greeting"
                  />
                  <Animated.View
                    entering={SlideInDown.springify()}
                    className="rounded-3xl p-10 shadow-2xl mx-6"
                    style={{
                      backgroundColor: colors.background,
                      borderWidth: 1,
                      borderColor: colors.border,
                    }}
                  >
                    <Text
                      style={{ color: colors.foreground }}
                      className="text-2xl font-semibold mb-3 text-center"
                    >
                      Hi, I'm Eura
                    </Text>
                    <Text style={{ color: colors.foreground }} className="mb-8 text-center">
                      Your AI fashion stylist, ready to help you look amazing every day
                    </Text>
                    <View className="items-center gap-5">
                      <View
                        className="flex-row items-center gap-2 px-5 py-3 rounded-full"
                        style={{
                          backgroundColor: withAlpha(colors.primary, 0.1),
                          borderWidth: 1,
                          borderColor: withAlpha(colors.primary, 0.3),
                        }}
                      >
                        <Mic color={colors.primary} size={16} />
                        <Text style={{ color: colors.foreground }}>Tap the orb to start</Text>
                      </View>
                      <TouchableOpacity
                        onPress={async () => {
                          try {
                            await AsyncStorage.setItem("hasSeenMiraGreeting", "true");
                          } catch {}
                          setShowGreeting(false);
                        }}
                        className="w-full rounded-full h-12 items-center justify-center shadow-lg"
                        style={{ backgroundColor: colors.primary }}
                        accessibilityRole="button"
                        accessibilityLabel="Get Started"
                      >
                        <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                          Get Started
                        </Text>
                      </TouchableOpacity>
                    </View>
                  </Animated.View>
                </Animated.View>
              )}

            {/* Conversation Bubbles (voice mode transcript) */}
            {interactionMode === "voice" && conversation.length > 0 && (
              <ScrollView
                className="absolute top-24 left-0 right-0 px-6 z-10"
                contentContainerStyle={{ gap: 12 }}
              >
                {conversation.map((message, index) => (
                  <Animated.View
                    key={index}
                    entering={FadeIn.delay(index * 200)}
                    className={`flex-row ${message.role === "user" ? "justify-end" : "justify-start"}`}
                  >
                    <View
                      className={`max-w-[80%] p-5 rounded-2xl shadow-lg ${message.role === "user" ? "rounded-tr-sm" : "rounded-tl-sm"}`}
                      style={{
                        backgroundColor:
                          message.role === "user" ? colors.secondary : colors.primary,
                      }}
                    >
                      <Text
                        style={{
                          color:
                            message.role === "user" ? colors.foreground : colors.primaryForeground,
                        }}
                      >
                        {message.text}
                      </Text>
                    </View>
                  </Animated.View>
                ))}
              </ScrollView>
            )}

            {/* Connection/Video Errors */}
            {interactionMode === "voice" && error && (
              <Animated.View entering={FadeIn} className="absolute top-24 left-6 right-6 z-10">
                <View className="bg-red-500/90 rounded-xl p-4">
                  <Text className="text-white text-center">{error}</Text>
                </View>
              </Animated.View>
            )}
            {/* Bottom Controls — voice mode only */}
            {interactionMode === "voice" && (
              <View className="absolute bottom-0 left-0 right-0 pb-12 pt-24 z-10">
                <LinearGradient
                  colors={["rgba(13, 13, 15, 0)", "rgba(13, 13, 15, 0.8)"]}
                  style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0 }}
                />
                {connectionStatus === "connecting" && (
                  <View className="items-center mb-4">
                    <ActivityIndicator color="#A2A7F2" />
                    <Text className="text-[#E6E5E1]/70 mt-2">Connecting to Eura...</Text>
                  </View>
                )}
                {connectionStatus === "disconnected" && !isSessionActive && !showGreeting && (
                  <Text className="text-center text-[#E6E5E1]/70 mb-6 px-6">
                    Tap the orb to connect with Eura
                  </Text>
                )}
                {/* Parked, not hung up. Says what's true — she isn't listening — and what brings
                    her back, without implying the conversation is gone. It isn't.
                    Gated on the MUTE specifically: that's the only suspended state the user has to
                    act on. Suspended-because-away resumes itself the moment they're back, and
                    would otherwise flash this copy for a frame on the way in. */}
                {isVoiceSuspended && !isAudioEnabled && !showGreeting && (
                  <Text className="text-center text-[#E6E5E1]/50 mb-6 px-6">
                    Mic off — unmute and she picks up where you left off
                  </Text>
                )}
                {isShowingEura && (
                  <Animated.View entering={FadeIn} exiting={FadeOut} className="items-center mb-4">
                    <View
                      className="flex-row items-center gap-2 px-4 py-2 rounded-full"
                      style={{ backgroundColor: withAlpha(colors.primary, 0.25) }}
                    >
                      <ActivityIndicator color="#A2A7F2" size="small" />
                      <Text className="text-[#F7F6F3] text-sm">Eura's looking...</Text>
                    </View>
                  </Animated.View>
                )}
                {connectionStatus === "connected" && !isShowingEura && (
                  <Text className="text-center text-[#E6E5E1]/50 mb-4 px-6">
                    {agentState === "listening"
                      ? "I'm listening..."
                      : agentState === "thinking"
                        ? "Let me think..."
                        : agentState === "speaking"
                          ? "Speaking..."
                          : "Tap the orb to disconnect"}
                  </Text>
                )}
                {/* Call controls row */}
                <View
                  style={{
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: 24,
                  }}
                >
                  {hasLiveStarted ? (
                    <TouchableOpacity
                      onPress={toggleAudio}
                      style={{
                        width: 48,
                        height: 48,
                        borderRadius: 24,
                        backgroundColor: isAudioEnabled
                          ? "rgba(255, 255, 255, 0.15)"
                          : "rgba(239, 68, 68, 0.25)",
                        alignItems: "center",
                        justifyContent: "center",
                      }}
                      accessibilityRole="button"
                      accessibilityLabel={isAudioEnabled ? "Mute microphone" : "Unmute microphone"}
                    >
                      {isAudioEnabled ? (
                        <Mic color="#F7F6F3" size={22} />
                      ) : (
                        <MicOff color="#EF4444" size={22} />
                      )}
                    </TouchableOpacity>
                  ) : (
                    <View style={{ width: 48, height: 48 }} />
                  )}
                  <MiraOrb
                    state={getOrbState()}
                    size="md"
                    onPress={handleConnect}
                    audioLevel={audioLevel}
                  />
                  {/* Both sockets, not just voice: the photo rides the sidecar, so offering a
                      camera before the sidecar is up would hand her a photo with nowhere to go. */}
                  {connectionStatus === "connected" && isSidecarConnected ? (
                    <TouchableOpacity
                      onPress={handleOpenCamera}
                      style={{
                        width: 48,
                        height: 48,
                        borderRadius: 24,
                        backgroundColor: "rgba(255, 255, 255, 0.15)",
                        alignItems: "center",
                        justifyContent: "center",
                      }}
                      accessibilityRole="button"
                      accessibilityLabel="Show Eura something"
                      accessibilityHint="Opens the camera so you can take a photo for Eura"
                    >
                      <CameraIcon color="#F7F6F3" size={22} />
                    </TouchableOpacity>
                  ) : (
                    <View style={{ width: 48, height: 48 }} />
                  )}
                </View>
              </View>
            )}

            {/* Outfit Carousel (loading + preview + save/schedule) */}
            <OutfitCarousel
              displayedOutfit={displayedOutfit}
              activeDisplayedOutfit={activeDisplayedOutfit}
              isOutfitLoading={isOutfitLoading}
              outfitLoadingTimedOut={outfitLoadingTimedOut}
              currentOutfit={currentOutfit}
              interactionMode={interactionMode}
              isMultiOutfit={isMultiOutfit}
              outfitGroups={outfitGroups}
              activeOutfitIndex={activeOutfitIndex}
              setActiveOutfitIndex={setActiveOutfitIndex}
              effectiveSaveState={schedule.effectiveSaveState}
              effectiveSavedOutfitId={schedule.effectiveSavedOutfitId}
              effectiveVisualizedImage={effectiveVisualizedImage}
              effectiveScheduledDate={schedule.effectiveScheduledDate}
              effectiveOutcomeRecorded={schedule.effectiveOutcomeRecorded}
              isSavingOutfit={isSavingOutfit}
              isScheduling={schedule.isScheduling}
              isVisualizingOutfit={isVisualizingOutfit}
              onSaveOutfit={handleSaveOutfit}
              onScheduleToday={schedule.handleScheduleToday}
              onScheduleDate={schedule.handleScheduleDate}
              onOutcome={schedule.handleOutcome}
              onDismiss={dismissDisplayedOutfit}
              onRetryGeneration={() => {
                // Track regeneration as implicit rejection of current outfit
                const outfitToTrack = activeDisplayedOutfit ?? displayedOutfit;
                if (outfitToTrack && outfitToTrack.length > 0) {
                  trackOutfitRegenerated(outfitToTrack.map((i) => i.item_id).filter(Boolean));
                }
                sendChatMessage("Generate another outfit");
              }}
              showDatePicker={schedule.showDatePicker}
              setShowDatePicker={schedule.setShowDatePicker}
              datePickerMonth={schedule.datePickerMonth}
              setDatePickerMonth={schedule.setDatePickerMonth}
              clearAutoDismissTimer={schedule.clearAutoDismissTimer}
            />

            {/* Fit Preference Prompt Cards */}
            {interactionMode === "voice" &&
              fitPreferencePrompt &&
              fitPreferencePrompt.options.length > 0 && (
                <Animated.View
                  entering={SlideInDown.duration(400)}
                  exiting={SlideOutDown.duration(300)}
                  style={{
                    position: "absolute",
                    bottom: 0,
                    left: 0,
                    right: 0,
                    backgroundColor: colors.card,
                    borderTopLeftRadius: 24,
                    borderTopRightRadius: 24,
                    paddingTop: 20,
                    paddingBottom: 40,
                    paddingHorizontal: 20,
                    zIndex: 30,
                    shadowColor: "#000",
                    shadowOffset: { width: 0, height: -4 },
                    shadowOpacity: 0.3,
                    shadowRadius: 12,
                    elevation: 10,
                  }}
                >
                  <Text
                    style={{
                      color: colors.foreground,
                      fontSize: 18,
                      fontWeight: "600",
                      marginBottom: 16,
                    }}
                  >
                    How do you like your clothes to fit?
                  </Text>
                  <View style={{ gap: 10 }}>
                    {fitPreferencePrompt.options.map((option) => (
                      <TouchableOpacity
                        key={option.value}
                        onPress={() => dismissFitPreference()}
                        style={{
                          backgroundColor: colors.secondary,
                          paddingVertical: 14,
                          paddingHorizontal: 16,
                          borderRadius: 12,
                        }}
                        accessibilityRole="button"
                        accessibilityLabel={`${option.label}, ${option.description}`}
                      >
                        <Text style={{ color: colors.foreground, fontWeight: "600", fontSize: 15 }}>
                          {option.label}
                        </Text>
                        <Text style={{ color: colors.mutedForeground, fontSize: 13, marginTop: 2 }}>
                          {option.description}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                </Animated.View>
              )}
          </SafeAreaView>
        </GestureDetector>

        {/* The camera — the only time it exists. On screen means on. */}
        {interactionMode === "voice" && isCameraOpen && (
          <CameraInvocationSheet
            onShowEura={handleShowEuraPhoto}
            onClose={handleCloseCamera}
            invitedByEura={invitedByEura}
            agentState={agentState}
            isAudioEnabled={isAudioEnabled}
            onToggleAudio={toggleAudio}
          />
        )}
      </View>
    </View>
  );
}
