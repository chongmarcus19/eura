import React, { useState, useEffect, useRef, useCallback, useMemo } from "react";
import {
  View,
  Text,
  Pressable,
  ScrollView,
  TouchableOpacity,
  ActivityIndicator,
  StyleSheet,
  Alert,
  Animated as RNAnimated,
  FlatList,
  KeyboardAvoidingView,
  Platform,
  Keyboard,
  useWindowDimensions,
  Linking,
} from "react-native";
import { Image } from "expo-image";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";
import { Camera, CameraView } from "expo-camera";
import {
  Menu,
  Mic,
  MicOff,
  Video,
  VideoOff,
  X,
  Phone,
  SwitchCamera,
  RotateCcw,
  Calendar,
  MessageCircle,
  ImagePlus,
  Aperture,
  Zap,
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
import { useEuraSidecar, type OutfitItem, type OutfitGroup } from "../hooks/useEuraSidecar";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { outfitService } from "../services/api/outfit.service";
import { trackOutfitDismissed, trackOutfitRegenerated } from "../services/api/tracking.service";
import { useAddMode } from "../hooks/useAddMode";
import { PhotoFilmstrip } from "../components/PhotoFilmstrip";
import { AddModePill } from "../components/AddModePill";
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
import { DailySnapOverlay } from "../components/live/DailySnapOverlay";
import { useScheduleState } from "../components/live/SchedulePanel";

interface Message {
  role: "user" | "mira";
  text: string;
}

export function LiveScreen() {
  const { colors, colorScheme } = useTheme();
  const { width: screenWidth } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const sidebarContext = useSidebar();
  const { setSidebarVisible, setActiveScreen } = sidebarContext;
  const [showGreeting, setShowGreeting] = useState(false);
  const [showAutoModeInfo, setShowAutoModeInfo] = useState(false);

  // Bridge: extract nav params
  const route = useRoute();
  const bridgeParams = (route.params as BridgeParams | undefined) ?? {};
  const [hasPermission, setHasPermission] = useState<boolean | null>(null);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [viewScale, setViewScale] = useState(1.0);
  const viewScaleBaseRef = useRef(1.0);
  const [dailySnapVisible, setDailySnapVisible] = useState(false);
  const [dailySnapCanSnap, setDailySnapCanSnap] = useState(false);
  const [dailySnapStreak, setDailySnapStreak] = useState(0);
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

  // Add Mode
  const addMode = useAddMode({ onItemsAdded: bridge.onItemsAdded });
  const cameraRef = useRef<CameraView>(null);
  const flashOpacity = useRef(new RNAnimated.Value(0)).current;
  const isCapturingRef = useRef(false);
  const wasVoiceLiveVisibleRef = useRef(false);

  // Hume EVI (voice) + Eura Sidecar (data channel)
  const {
    connectionStatus,
    error,
    agentState,
    agentTranscript,
    userTranscript,
    isAudioEnabled,
    toggleAudio,
    connect: connectVoice,
    disconnect: disconnectVoice,
    chatId,
  } = useHumeEVI();

  // Capture a frame from the camera, return base64 JPEG
  const captureFrame = useCallback(async (_captureId: string): Promise<string | null> => {
    if (!cameraRef.current) return null;
    try {
      const photo = await cameraRef.current.takePictureAsync({
        quality: 0.5,
        base64: true,
        skipProcessing: true,
      });
      if (!photo?.base64) return null;
      return photo.base64;
    } catch (err) {
      console.warn("[LiveScreen] Frame capture failed:", err);
      return null;
    }
  }, []);

  const sidecarOptions = useMemo(
    () => ({
      onAutoSnapRequest: captureFrame,
    }),
    [captureFrame],
  );

  const {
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
    isMultiOutfit,
    isAutoMode,
    toggleAutoMode,
    autoCapturedItems,
    isAutoStable,
    autoStableCount,
    sendCameraFrame,
  } = useEuraSidecar(sidecarOptions);

  // Camera state (now managed locally via expo-camera, not LiveKit)
  const [isVideoEnabled, setIsVideoEnabled] = useState(true);
  const [isFrontCamera, setIsFrontCamera] = useState(true);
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

  // Connect sidecar — use Hume chatId when available. Only fall back to a
  // local ID when Hume is fully disconnected (not "connecting") to avoid
  // the noisy connect→disconnect→reconnect cycle in the logs.
  const localSessionIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (chatId && connectionStatus === "connected") {
      // Hume connected + chat started → sidecar uses Hume's session ID
      connectSidecar(chatId);
    } else if (connectionStatus === "disconnected" && interactionMode === "voice") {
      // Hume fully disconnected — connect sidecar independently for data-only
      // (e.g. auto-capture without voice). Skip during "connecting" state to
      // avoid a premature local-ID connection that gets immediately replaced.
      if (!localSessionIdRef.current) {
        localSessionIdRef.current = `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      connectSidecar(localSessionIdRef.current);
    }
  }, [chatId, connectionStatus, connectSidecar, interactionMode]);

  // Stream camera frames to backend when auto-mode is on (every 3s)
  const autoFrameIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  useEffect(() => {
    if (isAutoMode && isVideoEnabled) {
      console.log("[AutoFrame] Starting periodic capture (every 3s)");
      autoFrameIntervalRef.current = setInterval(async () => {
        console.log("[AutoFrame] Tick — cameraRef:", !!cameraRef.current);
        const base64 = await captureFrame("auto-frame");
        console.log("[AutoFrame] Capture result:", base64 ? `${base64.length} chars` : "null");
        if (base64) {
          const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
          console.log("[AutoFrame] Sending", bytes.length, "bytes");
          sendCameraFrame(bytes);
        }
      }, 3000);
    }
    return () => {
      if (autoFrameIntervalRef.current) {
        clearInterval(autoFrameIntervalRef.current);
        autoFrameIntervalRef.current = null;
      }
    };
  }, [isAutoMode, isVideoEnabled, captureFrame, sendCameraFrame]);

  const toggleVideo = useCallback(async () => {
    setIsVideoEnabled((prev) => !prev);
  }, []);

  const flipCamera = useCallback(async () => {
    setIsFrontCamera((prev) => !prev);
  }, []);

  // Bridge VP8 frames from agent into the filmstrip
  const autoBridgedIdsRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    for (const item of autoCapturedItems) {
      if (!item.image || autoBridgedIdsRef.current.has(item.item_id)) continue;
      autoBridgedIdsRef.current.add(item.item_id);
      console.log(`[AutoCapture] Adding to filmstrip: ${item.item_id}`);
      addMode.addPhotoFromBase64(item.image, undefined, item.item_id);
    }
  }, [autoCapturedItems, addMode.addPhotoFromBase64]);

  // Clear tracking when auto mode resets
  useEffect(() => {
    if (isAutoMode && autoCapturedItems.length === 0) {
      autoBridgedIdsRef.current.clear();
    }
  }, [isAutoMode, autoCapturedItems.length]);

  // Derived state
  const getOrbState = (): "idle" | "listening" | "thinking" => {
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
  const hasLiveStarted = connectionStatus !== "disconnected";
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
    (async () => {
      const { status } = await Camera.requestCameraPermissionsAsync();
      setHasPermission(status === "granted");
    })();
  }, []);

  // Pre-connect Hume when the Live screen mounts so the voice connection
  // is ready by the time the user taps the orb. This burns a small amount
  // of Hume EVI minutes (~idle connection cost) but eliminates the 2-3s
  // connection delay on orb tap.
  useEffect(() => {
    if (interactionMode === "voice" && connectionStatus === "disconnected") {
      connect();
    }
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps — mount-only

  // Camera visibility is now purely local state
  // Camera stays on in voice mode regardless of voice connection (needed for frame capture)
  useEffect(() => {
    const isOnLiveScreen = sidebarContext.activeScreen === "Live";
    const shouldHaveCamera = isOnLiveScreen && interactionMode === "voice";
    if (!shouldHaveCamera && isVideoEnabled) {
      setIsVideoEnabled(false);
    } else if (shouldHaveCamera && !isVideoEnabled) {
      setIsVideoEnabled(true);
    }
    wasVoiceLiveVisibleRef.current = shouldHaveCamera;
  }, [sidebarContext.activeScreen, interactionMode]);

  useEffect(() => {
    const isOnLiveScreen = sidebarContext.activeScreen === "Live";
    const shouldHaveCamera = isOnLiveScreen && interactionMode === "voice" && isVideoEnabled;
    wasVoiceLiveVisibleRef.current = shouldHaveCamera;
  }, [sidebarContext.activeScreen, interactionMode, isVideoEnabled]);

  // --- Handlers ---
  const handleConnect = async () => {
    if (connectionStatus === "connected") {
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

  const handleCapture = useCallback(async () => {
    if (!addMode.canCapture || !cameraRef.current || isCapturingRef.current) return;
    isCapturingRef.current = true;
    let needsResume = false;
    try {
      await new Promise<void>((resolve) => {
        RNAnimated.timing(flashOpacity, {
          toValue: 0.8,
          duration: 75,
          useNativeDriver: true,
        }).start(() => resolve());
      });
      const result = await cameraRef.current!.takePictureAsync({ quality: 0.85 });
      if (result) addMode.addPhoto(result.uri);
    } catch (err) {
      console.error("Capture failed:", err);
    } finally {
      RNAnimated.timing(flashOpacity, { toValue: 0, duration: 200, useNativeDriver: true }).start(
        () => {
          isCapturingRef.current = false;
        },
      );
    }
  }, [addMode.canCapture, connectionStatus, flashOpacity]);

  const handleCommitPhotos = useCallback(() => {
    addMode.commitPhotos();
  }, [addMode.commitPhotos]);

  const handleShowEura = useCallback(async () => {
    const { photos: photosData, skipped } = await addMode.getPhotosBase64();
    if (photosData.length === 0) {
      if (skipped > 0)
        setChatError(
          `${skipped} photo${skipped > 1 ? "s" : ""} couldn't be attached (too large or unreadable)`,
        );
      return;
    }
    if (skipped > 0)
      setChatError(`${skipped} photo${skipped > 1 ? "s" : ""} skipped (too large or unreadable)`);
    if (interactionMode !== "text") {
      setInteractionMode("text");
    }
    if (!hasStartedConversation.current) {
      try {
        await startNewConversation();
        hasStartedConversation.current = true;
      } catch (err) {
        throw err;
      }
    }
    const attachments = photosData.map((photo) => ({ type: "image" as const, data: photo.base64 }));
    await sendChatMessage(
      photosData.length === 1
        ? "What do you think of this?"
        : `What do you think of these ${photosData.length} items?`,
      attachments,
    );
  }, [
    addMode.getPhotosBase64,
    interactionMode,
    connectionStatus,
    isVideoEnabled,
    startNewConversation,
    sendChatMessage,
    setChatError,
  ]);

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

  const handlePickFromGallery = useCallback(async () => {
    if (!addMode.canCapture) return;
    try {
      const remaining = addMode.remainingSlots;
      if (remaining <= 0) return;
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ["images"],
        quality: 0.8,
        allowsMultipleSelection: true,
        selectionLimit: remaining,
      });
      if (result.canceled) return;
      const assets = result.assets ?? [];
      for (const asset of assets) {
        if (asset?.uri) addMode.addPhoto(asset.uri, { skipGrading: true });
      }
    } catch {
      setChatError("Could not open photo library — check permissions");
    }
  }, [addMode.canCapture, addMode.remainingSlots, addMode.addPhoto, setChatError]);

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

  // Camera is now via expo-camera CameraView, not LiveKit video track

  // Camera gestures
  const doubleTap = Gesture.Tap()
    .numberOfTaps(2)
    .maxDuration(300)
    .maxDelay(200)
    .maxDeltaX(20)
    .maxDeltaY(20)
    .onStart(() => {})
    .onEnd(() => {
      if (!(displayedOutfit && displayedOutfit.length > 0)) {
        if (connectionStatus === "connected" && isVideoEnabled) runOnJS(flipCamera)();
      }
    })
    .onFinalize(() => {});

  const pinchToZoom = Gesture.Pinch()
    .onStart(() => {
      viewScaleBaseRef.current = viewScale;
    })
    .onUpdate((event) => {
      if (!event || typeof event.scale !== "number" || !isFinite(event.scale)) return;
      const newScale = Math.min(2.0, Math.max(0.5, viewScaleBaseRef.current * event.scale));
      if (isFinite(newScale)) runOnJS(setViewScale)(newScale);
    })
    .onFinalize(() => {
      viewScaleBaseRef.current = viewScale;
    });

  const cameraGestures = Gesture.Simultaneous(doubleTap, pinchToZoom);

  // Permission checks
  if (hasPermission === null) {
    return (
      <View className="flex-1 bg-[#1C1C20] items-center justify-center">
        <ActivityIndicator color="#A2A7F2" size="large" />
        <Text className="text-[#E6E5E1] mt-4">Requesting camera permission...</Text>
      </View>
    );
  }

  if (hasPermission === false) {
    return (
      <View className="flex-1 bg-[#1C1C20] items-center justify-center px-6">
        <Text className="text-[#E6E5E1] text-center mb-4">
          Camera access is required for Eura to see your outfits
        </Text>
        <TouchableOpacity
          onPress={async () => {
            const { status } = await Camera.requestCameraPermissionsAsync();
            setHasPermission(status === "granted");
          }}
          className="bg-[#A2A7F2] px-6 py-3 rounded-full"
          accessibilityRole="button"
          accessibilityLabel="Grant camera permission"
        >
          <Text className="text-[#F7F6F3] font-semibold">Grant Permission</Text>
        </TouchableOpacity>
        <TouchableOpacity
          onPress={() => Linking.openSettings()}
          className="mt-3 px-6 py-2"
          accessibilityRole="button"
          accessibilityLabel="Open device settings"
        >
          <Text className="text-[#A2A7F2] text-sm">Open Settings</Text>
        </TouchableOpacity>
      </View>
    );
  }

  return (
    <View style={{ flex: 1 }}>
      <View
        style={{
          flex: 1,
          backgroundColor: interactionMode === "text" ? colors.background : "#1C1C20",
        }}
      >
        {/* Camera Background - only shown in voice mode */}
        {interactionMode === "voice" && (
          <GestureDetector gesture={cameraGestures}>
            <View
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                right: 0,
                height: "100%",
              }}
            >
              {(isVideoEnabled || addMode.canCapture) && (
                <CameraView
                  ref={cameraRef}
                  style={[StyleSheet.absoluteFill, { transform: [{ scale: viewScale }] }]}
                  facing={isFrontCamera ? "front" : "back"}
                />
              )}
              <RNAnimated.View
                style={{
                  ...StyleSheet.absoluteFillObject,
                  backgroundColor: "#FFFFFF",
                  opacity: flashOpacity,
                }}
                pointerEvents="none"
              />
            </View>
          </GestureDetector>
        )}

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

            {/* Daily Snap button (always visible — DailySnapScreen handles cooldown messaging) */}
            <View
              style={{ position: "absolute", top: 60, left: 76, zIndex: 9999 }}
              pointerEvents="box-none"
            >
              <TouchableOpacity
                style={{
                  width: 40,
                  height: 40,
                  borderRadius: 20,
                  backgroundColor:
                    interactionMode === "text" ? colors.secondary : "rgba(13, 13, 15, 0.4)",
                  alignItems: "center",
                  justifyContent: "center",
                  opacity: dailySnapCanSnap ? 1 : 0.5,
                }}
                onPress={() => setDailySnapVisible(true)}
              >
                <Aperture
                  color={interactionMode === "text" ? colors.foreground : "#F7F6F3"}
                  size={20}
                />
              </TouchableOpacity>
            </View>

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
                  {/* Auto Mode lightning — inside capsule, shown when connected */}
                  {interactionMode === "voice" &&
                    (connectionStatus === "connected" || isAgentReady) && (
                      <>
                        <View
                          style={{
                            width: 1,
                            height: 20,
                            backgroundColor: "rgba(255, 255, 255, 0.15)",
                            marginHorizontal: 2,
                          }}
                        />
                        <TouchableOpacity
                          onPress={async () => {
                            // If turning OFF, just toggle immediately
                            if (isAutoMode) {
                              toggleAutoMode();
                              return;
                            }
                            // If turning ON, check if user has seen the info modal
                            try {
                              const hasSeen = await AsyncStorage.getItem("eura_auto_mode_info_v1");
                              if (!hasSeen) {
                                setShowAutoModeInfo(true);
                                return;
                              }
                            } catch {}
                            const result = toggleAutoMode();
                            console.log(
                              "[AutoMode] toggle result:",
                              result,
                              "isVideoEnabled:",
                              isVideoEnabled,
                            );
                            if (result === "not_connected") {
                              Alert.alert(
                                "Not Connected",
                                "Connect to Eura first before enabling auto mode.",
                              );
                            } else if (result === "not_ready") {
                              Alert.alert(
                                "Hold On",
                                "Eura is still loading. Try again in a moment.",
                              );
                            }
                          }}
                          style={{
                            paddingHorizontal: 10,
                            paddingVertical: 8,
                            borderRadius: 18,
                            backgroundColor: isAutoMode
                              ? "rgba(162, 167, 242, 0.35)"
                              : "transparent",
                          }}
                        >
                          <Zap
                            size={16}
                            color={isAutoMode ? "#A2A7F2" : "#F7F6F3"}
                            fill={isAutoMode ? "#A2A7F2" : "none"}
                          />
                        </TouchableOpacity>
                      </>
                    )}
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
            {addMode.backgroundProcessing.isActive && (
              <AddModePill
                processing={addMode.backgroundProcessing}
                onViewPress={() =>
                  sidebarContext.navigation.navigate("Closet", { sortBy: "newest" })
                }
                onDismiss={addMode.dismissPill}
              />
            )}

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

            {/* Auto Mode Info Overlay — shown once before first activation */}
            {showAutoModeInfo && (
              <Animated.View
                entering={FadeIn}
                exiting={FadeOut}
                className="absolute inset-0 z-50 items-center justify-center px-6 bg-charcoal/60"
              >
                <Pressable
                  className="absolute inset-0"
                  onPress={() => setShowAutoModeInfo(false)}
                  accessibilityRole="button"
                  accessibilityLabel="Dismiss auto mode info"
                />
                <Animated.View
                  entering={SlideInDown.springify()}
                  className="rounded-3xl p-8 shadow-2xl mx-6"
                  style={{
                    backgroundColor: colors.background,
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                >
                  <View className="flex-row items-center gap-2 mb-3 justify-center">
                    <Zap size={20} color={colors.primary} />
                    <Text style={{ color: colors.foreground }} className="text-xl font-semibold">
                      Auto Mode
                    </Text>
                  </View>
                  <Text style={{ color: colors.foreground }} className="mb-5 text-center leading-5">
                    When auto mode is on, Eura uses your camera to detect and photograph clothing
                    items you hold up. Photos are only saved when you choose to add them to your
                    closet.
                  </Text>
                  <View className="gap-3 mb-6">
                    <View className="flex-row items-start gap-3">
                      <Text style={{ color: colors.primary }} className="text-base">
                        {"•"}
                      </Text>
                      <Text style={{ color: colors.foreground }} className="flex-1 text-sm">
                        Your camera feed is analyzed to detect new items
                      </Text>
                    </View>
                    <View className="flex-row items-start gap-3">
                      <Text style={{ color: colors.primary }} className="text-base">
                        {"•"}
                      </Text>
                      <Text style={{ color: colors.foreground }} className="flex-1 text-sm">
                        Nothing is stored unless you add it to your closet
                      </Text>
                    </View>
                    <View className="flex-row items-start gap-3">
                      <Text style={{ color: colors.primary }} className="text-base">
                        {"•"}
                      </Text>
                      <Text style={{ color: colors.foreground }} className="flex-1 text-sm">
                        Tap the lightning bolt again to stop at any time
                      </Text>
                    </View>
                  </View>
                  <View className="items-center">
                    <TouchableOpacity
                      onPress={async () => {
                        try {
                          await AsyncStorage.setItem("eura_auto_mode_info_v1", "true");
                        } catch {}
                        setShowAutoModeInfo(false);
                        const result = toggleAutoMode();
                        if (result === "not_connected") {
                          Alert.alert(
                            "Not Connected",
                            "Connect to Eura first before enabling auto mode.",
                          );
                        } else if (result === "not_ready") {
                          Alert.alert("Hold On", "Eura is still loading. Try again in a moment.");
                        }
                      }}
                      className="w-full rounded-full h-12 items-center justify-center shadow-lg"
                      style={{ backgroundColor: colors.primary }}
                      accessibilityRole="button"
                      accessibilityLabel="Got it, enable auto mode"
                    >
                      <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                        Got It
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
            {interactionMode === "voice" && videoError && (
              <Animated.View entering={FadeIn} className="absolute top-36 left-6 right-6 z-10">
                <View className="bg-orange-500/90 rounded-xl p-4">
                  <Text className="text-white text-center">Video: {videoError}</Text>
                  <TouchableOpacity
                    onPress={() => setVideoError(null)}
                    className="mt-2 bg-white/20 rounded px-3 py-1"
                    accessibilityRole="button"
                    accessibilityLabel="Retry video"
                  >
                    <Text className="text-white text-center text-sm">Retry</Text>
                  </TouchableOpacity>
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
                {connectionStatus === "disconnected" && !showGreeting && (
                  <Text className="text-center text-[#E6E5E1]/70 mb-6 px-6">
                    Tap the orb to connect with Eura
                  </Text>
                )}
                {connectionStatus === "connected" && (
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
                  {hasLiveStarted ? (
                    <TouchableOpacity
                      onPress={toggleVideo}
                      style={{
                        width: 48,
                        height: 48,
                        borderRadius: 24,
                        backgroundColor: isVideoEnabled
                          ? "rgba(255, 255, 255, 0.15)"
                          : "rgba(239, 68, 68, 0.25)",
                        alignItems: "center",
                        justifyContent: "center",
                      }}
                      accessibilityRole="button"
                      accessibilityLabel={isVideoEnabled ? "Turn off camera" : "Turn on camera"}
                    >
                      {isVideoEnabled ? (
                        <Video color="#F7F6F3" size={22} />
                      ) : (
                        <VideoOff color="#EF4444" size={22} />
                      )}
                    </TouchableOpacity>
                  ) : (
                    <View style={{ width: 48, height: 48 }} />
                  )}
                </View>
                {/* Capture row */}
                <View
                  style={{
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "center",
                    marginTop: 24,
                    paddingHorizontal: 40,
                  }}
                >
                  <TouchableOpacity
                    onPress={handlePickFromGallery}
                    disabled={!addMode.canCapture || !isVideoEnabled}
                    style={{
                      width: 48,
                      height: 48,
                      borderRadius: 12,
                      backgroundColor: "rgba(255, 255, 255, 0.12)",
                      alignItems: "center",
                      justifyContent: "center",
                      opacity: addMode.canCapture && isVideoEnabled ? 1 : 0.4,
                    }}
                    accessibilityRole="button"
                    accessibilityLabel="Pick photo from gallery"
                  >
                    <ImagePlus color="#F7F6F3" size={22} />
                  </TouchableOpacity>
                  <View style={{ flex: 1 }} />
                  <TouchableOpacity
                    onPress={handleCapture}
                    disabled={!addMode.canCapture || !isVideoEnabled}
                    style={{
                      width: 72,
                      height: 72,
                      borderRadius: 36,
                      backgroundColor: "#F7F6F3",
                      alignItems: "center",
                      justifyContent: "center",
                      borderWidth: 3,
                      borderColor: "rgba(255, 255, 255, 0.3)",
                      opacity: addMode.canCapture && isVideoEnabled ? 1 : 0.4,
                    }}
                    accessibilityRole="button"
                    accessibilityLabel="Capture photo"
                    accessibilityHint="Take a photo to add to your closet"
                  >
                    <View
                      style={{
                        width: 60,
                        height: 60,
                        borderRadius: 30,
                        backgroundColor: "#F7F6F3",
                        borderWidth: 2,
                        borderColor: "rgba(13, 13, 15, 0.15)",
                      }}
                    />
                  </TouchableOpacity>
                  <View style={{ flex: 1 }} />
                  <TouchableOpacity
                    onPress={() => flipCamera()}
                    disabled={!isVideoEnabled}
                    style={{
                      width: 48,
                      height: 48,
                      borderRadius: 24,
                      backgroundColor: "rgba(255, 255, 255, 0.12)",
                      alignItems: "center",
                      justifyContent: "center",
                      opacity: isVideoEnabled ? 1 : 0.4,
                    }}
                    accessibilityRole="button"
                    accessibilityLabel="Flip camera"
                  >
                    <SwitchCamera color="#F7F6F3" size={22} />
                  </TouchableOpacity>
                </View>
              </View>
            )}

            {/* Photo Filmstrip - shows captured thumbnails (both modes, including auto-capture) */}
            {addMode.photos.length > 0 && (
              <PhotoFilmstrip
                photos={addMode.photos}
                onRemovePhoto={addMode.removePhoto}
                onCommit={handleCommitPhotos}
                onShowEura={handleShowEura}
                onClear={addMode.clearPhotos}
                isAutoStable={isAutoStable}
              />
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
      </View>

      {/* Daily Snap Overlay */}
      <DailySnapOverlay
        isBridgeInProgress={isBridgeInProgress}
        dailySnapVisible={dailySnapVisible}
        setDailySnapVisible={setDailySnapVisible}
        dailySnapStreak={dailySnapStreak}
        onStatusLoaded={(canSnap, streak) => {
          setDailySnapCanSnap(canSnap);
          setDailySnapStreak(streak);
        }}
      />
    </View>
  );
}
