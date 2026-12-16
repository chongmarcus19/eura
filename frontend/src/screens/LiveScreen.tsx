import { AppText as Text } from "../components/ui/AppText";
import { PmfSurvey } from "../components/pmf/PmfSurvey";
import { usePmfSurvey } from "../hooks/usePmfSurvey";
import React, { useState, useEffect, useRef, useCallback, useMemo } from "react";
import {
  View,
  Pressable,
  TouchableOpacity,
  Alert,
  FlatList,
  ScrollView,
  Keyboard,
  type KeyboardEvent,
  Linking,
} from "react-native";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";
import { Camera } from "expo-camera";
import {
  Layers3,
  Mic,
  MicOff,
  RotateCcw,
  MessageCircle,
  Camera as CameraIcon,
  Images,
} from "lucide-react-native";
import Animated, {
  Easing,
  FadeIn,
  FadeOut,
  FadeOutLeft,
  FadeOutRight,
  LinearTransition,
  SlideInDown,
  SlideOutDown,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import { useRoute } from "@react-navigation/native";
import * as ImagePicker from "expo-image-picker";
import { EURA_ORB_SIZES, EuraOrb } from "../components/EuraOrb";
import { useTheme } from "../theme/ThemeContext";
import { useSidebar } from "../contexts/SidebarContext";
import { useHumeEVI } from "../hooks/useHumeEVI";
import { useEuraSidecar, type CameraFeedback } from "../hooks/useEuraSidecar";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { trackOutfitDismissed, trackOutfitRegenerated } from "../services/api/tracking.service";
import { CameraInvocationSheet } from "../components/live/CameraInvocationSheet";
import { PhotoReviewSheet } from "../components/live/PhotoReviewSheet";
import { SessionPhotoTray } from "../components/live/SessionPhotoTray";
import { prepareInvocationPhoto, type InvocationPhoto } from "../components/live/invocationPhoto";
import { shareSessionPhoto } from "../components/live/sessionPhotos";
import { WeatherGlance } from "../components/live/WeatherGlance";
import { AtelierBackdrop, ConstellationBackdrop } from "../components/ui/ConstellationBackdrop";
import { withAlpha } from "../utils/withAlpha";
import { useConversation } from "../hooks/useConversation";
import { MessageBubble } from "../components/chat/MessageBubble";
import { MessageInput } from "../components/chat/MessageInput";
import { TypingIndicator } from "../components/chat/TypingIndicator";
import {
  CHAT_PROGRESS_STAGES,
  VOICE_IMAGE_PROGRESS_STAGES,
  useProgressText,
} from "../components/chat/progressStages";
import type { Message as ChatMessage } from "../services/api/types";
import type { LiveScreenParams } from "../types/navigation";
import { useOnboardingBeats } from "../hooks/useOnboardingBeats";
import { ONBOARDING_KEYS } from "../services/api/config";
import { OnboardingBeats } from "../components/onboarding/OnboardingBeats";
import { LiveArtifactStage } from "../components/live/LiveArtifactStage";
import {
  appendSessionArtifact,
  patchShopArtifactProducts,
  shopArtifactSignature,
  type SessionArtifact,
} from "../components/live/sessionArtifacts";
import { getVoiceStatus } from "../components/live/voiceStatus";
import { canSpeakBeat, BEAT_DELAY_MS } from "../components/live/spokenBeat";
import { ACK_KEYS, EURA_AUDIO, ackSubtitleForKey } from "../assets/euraAudio";
import { ackKeysForIntent, canPlayAck, nextAckKey } from "../components/live/thinkingAck";
import { MAIN_TAB_BAR_HEIGHT } from "../navigation/layout";
import { mediumImpactHaptic, selectionHaptic } from "../utils/haptics";

const IDLE_VOICE_PROMPTS = [
  "Tap Eura to talk",
  "Shop with Eura",
  "Create an outfit",
  "Get fashion advice",
  "Plan what to wear",
] as const;
const IDLE_VOICE_PROMPT_HOLD_MS = 5500;
const ARTIFACT_ORB_OPEN_MS = 280;
const ARTIFACT_ORB_CLOSE_MS = 220;
const IDLE_VOICE_PROMPT_FADE_MS = 900;

// Roughly three lines at 16px on a phone — the height the subtitle may occupy before it starts
// pushing the artifact stage down the screen. Sentences are dropped from the FRONT to stay under
// it, so this bounds the caption without ever cutting a word.
const SUBTITLE_MAX_CHARS = 180;
// Longest active ack is 1.35s. Let its exact caption linger briefly, matching regular subtitles.
const ACK_SUBTITLE_DURATION_MS = 1_700;

// Sentence boundaries, scanned rather than regexed, because the two things that must NOT split are
// both things Eura says constantly:
//
//   "J. Press Oxford Cloth shirt"     an initial — a lone capital before the period
//   "the UNTUCKit version is $99.50"  a decimal — no space after the period
//
// A regex that split on every ".!?" produced "…$185. 50 and cuts cleaner for that." from a real
// reply. So a period ends a sentence only when whitespace and a new sentence follow it, and the
// word it attaches to is not a single letter.
function splitSentences(text: string): string[] {
  const out: string[] = [];
  let start = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (!".!?".includes(text[i])) continue;
    // Run past "?!" and "..." so the whole cluster stays with the sentence it closes.
    let end = i;
    while (end + 1 < text.length && ".!?".includes(text[end + 1])) end += 1;
    const after = text.slice(end + 1);
    // End of string is a boundary; otherwise require whitespace then something that opens a
    // sentence. A lowercase continuation ("e.g. this") is not a boundary.
    if (after.length && !/^\s+["'\u201c\u2018([]?[A-Z0-9]/.test(after)) {
      i = end;
      continue;
    }
    // "J." / "U." — an initial, not a full stop.
    const before = text.slice(start, i).trimEnd();
    if (/(?:^|\s)[A-Za-z]$/.test(before)) {
      i = end;
      continue;
    }
    out.push(text.slice(start, end + 1));
    start = end + 1;
    i = end;
  }
  const tail = text.slice(start);
  if (tail.trim()) out.push(tail);
  return out.length ? out : [text];
}

export function LiveScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const sidebarContext = useSidebar();
  const { setActiveScreen } = sidebarContext;
  const [showGreeting, setShowGreeting] = useState(false);

  // Onboarding beats: extract nav params
  const route = useRoute();
  const liveParams = (route.params as LiveScreenParams | undefined) ?? {};
  // Interaction mode: voice (camera + Hume EVI) or text (chat)
  const [interactionMode, setInteractionMode] = useState<"voice" | "text">("voice");
  const reduceMotion = useReducedMotion();
  const modeProgress = useSharedValue(0);
  useEffect(() => {
    modeProgress.value = withTiming(interactionMode === "text" ? 1 : 0, {
      duration: reduceMotion ? 1 : 190,
      easing: Easing.out(Easing.cubic),
    });
  }, [interactionMode, modeProgress, reduceMotion]);
  const modeIndicatorStyle = useAnimatedStyle(() => ({
    transform: [{ translateX: modeProgress.value * 44 }],
  }));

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
  const [isChatCameraOpen, setIsChatCameraOpen] = useState(false);
  const chatListRef = useRef<FlatList>(null);
  const hasStartedConversation = useRef(false);
  const prevMessageCount = useRef(0);
  // History should render settled. Once the first payload has been observed,
  // only IDs appended afterward receive conversational entrance motion.
  const messageEntranceRef = useRef({ initialized: false, seen: new Set<string>() });
  const scrollChatToBottom = useCallback((animated = true) => {
    requestAnimationFrame(() => {
      chatListRef.current?.scrollToEnd({ animated });
    });
  }, []);

  // Camera invocation state. `invitedByEura` matters for the SILENT no: if SHE asked and the user
  // closes the camera without showing her, that's a decline she needs to hear about. A user who
  // opened the camera themselves and thought better of it has declined nothing.
  const [isCameraOpen, setIsCameraOpen] = useState(false);
  const [invitedByEura, setInvitedByEura] = useState(false);
  const [libraryPhoto, setLibraryPhoto] = useState<InvocationPhoto | null>(null);
  const [isPickingVoicePhoto, setIsPickingVoicePhoto] = useState(false);
  const [sessionPhotos, setSessionPhotos] = useState<InvocationPhoto[]>([]);
  const photoSentRef = useRef(false);
  // Mirrors isCameraOpen for the invoke guard, which is memoised with no deps (it's an option to
  // useEuraSidecar, so it must be stable) and would otherwise read a stale `false` forever.
  const isCameraOpenRef = useRef(false);
  // The invoke handler is defined before useEuraSidecar (it's an option to it), so it reaches the
  // sender through a ref rather than a use-before-declare.
  const sendCameraFeedbackRef = useRef<((fb: CameraFeedback) => void) | null>(null);

  // Camera and photo review are immersive conversation surfaces. They live inside the Live tab,
  // so tell the parent pager to remove its tab bar and sideways navigation while either is open.
  const { setLiveOverlayActive } = sidebarContext;
  useEffect(() => {
    setLiveOverlayActive(isCameraOpen || isChatCameraOpen || libraryPhoto !== null);
    return () => setLiveOverlayActive(false);
  }, [isCameraOpen, isChatCameraOpen, libraryPhoto, setLiveOverlayActive]);

  // Hume EVI (voice) + Eura Sidecar (data channel)
  const {
    connectionStatus,
    error,
    agentState,
    agentTranscript,
    userTranscript,
    agentAudioLevel,
    userAudioLevel,
    isAudioEnabled,
    toggleAudio,
    setMicPaused,
    setAudioOutputSuppressed,
    isMicPermissionDenied,
    isSessionActive,
    connect: connectVoice,
    disconnect: disconnectVoice,
    sendAssistantInput,
    restoreMicAfterInterruption,
    prepareBundledPcmWav,
    playBundledPcmWav,
    chatId,
  } = useHumeEVI();

  // Onboarding Beats 2-5. Mounted HERE so the authored overlay can hand off to
  // the regular Live stage without a navigation seam. Voice stays disconnected
  // through that handoff; the user's first orb tap starts the first session.
  //
  // Seeded OPTIMISTICALLY from the nav param and only revoked if storage says the
  // beats already played. Seeding false and waiting for the read would render the
  // bare Live screen for a frame before the overlay slams over it — a flash of
  // the app's interior on the one screen where the whole point is that a person
  // showed up, not that an app loaded.
  //
  // The storage check exists because the auth screen flips hasCompletedOnboarding
  // before the beats have played, so a cold kill mid-Beat-3 would otherwise strand
  // the user past them forever.
  const [beatsEligible, setBeatsEligible] = useState(!!liveParams.onboardingBeats);
  // Starts behind the beats, then keeps the regular Live screen in first-session
  // conversational mode until that call ends. Unlike BEATS_COMPLETED, this flag
  // is created only by the new flow, so an existing user cannot be swept into it.
  const [isFirstSessionActive, setIsFirstSessionActive] = useState(!!liveParams.onboardingBeats);
  useEffect(() => {
    (async () => {
      try {
        const [pending, played, firstSessionPending] = await AsyncStorage.multiGet([
          ONBOARDING_KEYS.BEATS_PENDING,
          ONBOARDING_KEYS.BEATS_COMPLETED,
          ONBOARDING_KEYS.FIRST_SESSION_PENDING,
        ]);
        const isPending = pending[1] === "true";
        const hasPlayed = played[1] === "true";
        const hasFirstSessionPending = firstSessionPending[1] === "true";
        // The nav param is a fast path, not the gate: params handed to a nested
        // tab navigator via replace() were not arriving here, which sent every
        // new user straight past the beats onto a bare Live screen.
        const eligible = (isPending || !!liveParams.onboardingBeats) && !hasPlayed;
        setBeatsEligible(eligible);
        setIsFirstSessionActive(eligible || hasFirstSessionPending);
        if (__DEV__) {
          console.log(
            `[beats] eligible=${eligible} (pending=${isPending} played=${hasPlayed} navParam=${!!liveParams.onboardingBeats})`,
          );
        }
      } catch {
        // Storage unreadable — fall back to the param. A second viewing of the
        // beats beats a missed first one.
        setBeatsEligible(!!liveParams.onboardingBeats);
      }
    })();
  }, [liveParams.onboardingBeats]);

  // Prewarm the connect cue on mount. Decoding it at play time would land the chime
  // after the moment it is meant to mark.
  useEffect(() => {
    const asset = EURA_AUDIO.cues.sessionReadyPcm();
    if (asset != null) void prepareBundledPcmWav(asset);
  }, [prepareBundledPcmWav]);

  const beats = useOnboardingBeats({
    active: beatsEligible,
    setMicPaused,
  });
  const areBeatsActive = beatsEligible && !beats.isDone;
  const isHandoffBeatActive = areBeatsActive && beats.beat === 5;
  // The first conversation uses the regular Eura screen. Only the authored
  // onboarding beats still own the entire viewport and navigation gesture.
  const isOnboardingExperienceActive = areBeatsActive;
  // Mirror into SidebarContext so the tab bar (outside this screen's bounds —
  // it's a Tab.Navigator sibling, not covered by the beats overlay) can hide
  // itself while the authored beats run.
  const { setBeatsActive } = sidebarContext;
  useEffect(() => {
    setBeatsActive(isOnboardingExperienceActive);
    return () => setBeatsActive(false);
  }, [isOnboardingExperienceActive, setBeatsActive]);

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
    isMultiOutfit,
    shopProducts,
    shopProductsResolved,
    shopProductsLabel,
    shopPending,
    thinkingAck,
    shopDoneBeat,
    referenceCards,
    dismissReferenceCards,
    lookBoard,
    dismissLookBoard,
    dismissShopProducts,
    sendInvocationFrame,
    settlePhotoContext,
  } = useEuraSidecar(sidecarOptions);

  // The photo is in flight (sending → backend camera read → her turn). The sheet is already gone,
  // so the voice screen has to be the one that says "she's looking at it".
  const [isShowingEura, setIsShowingEura] = useState(false);
  const [isPhotoReady, setIsPhotoReady] = useState(false);
  // Hume labels the transcript `interim` until its answer is ready, so that flag cannot tell us
  // when speech ended. The sidecar thinking ack is emitted only after the backend has accepted the
  // turn; use it as the honest handoff from listening to processing.
  const [activeThinkingAckId, setActiveThinkingAckId] = useState<string | null>(null);
  const transcriptAtThinkingAckRef = useRef("");
  const photoReadyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const previousAgentStateRef = useRef(agentState);
  const [sessionArtifacts, setSessionArtifacts] = useState<SessionArtifact[]>([]);
  const [activeArtifactId, setActiveArtifactId] = useState<string | null>(null);
  const artifactSequenceRef = useRef(0);
  const lastArtifactSignatureRef = useRef<string | null>(null);
  const wasSessionActiveRef = useRef(false);
  const audioLevel = agentState === "listening" ? userAudioLevel : agentAudioLevel;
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

  // Hand a photo to Eura, then return to the live conversation. The acknowledgement means the
  // backend owns this exact frame; the user's next natural photo question joins its definitive read.
  // This runs in the background after the camera sheet closes and owns its failure surfacing.
  const handleShowEuraPhoto = useCallback(
    async (photo: InvocationPhoto, cameraSheetWasOpen = false) => {
      setIsShowingEura(true);
      setIsPhotoReady(false);
      if (photoReadyTimerRef.current) clearTimeout(photoReadyTimerRef.current);
      photoSentRef.current = true; // they showed her — closing the sheet now is not a decline
      try {
        const bytes = Uint8Array.from(atob(photo.base64), (c) => c.charCodeAt(0));

        // The user has completed the explicit share action, so reflect it in the conversation
        // immediately. The camera should collapse back into Live with the exact photo visible,
        // while the slower vision acknowledgement continues in the background.
        setSessionPhotos((current) => shareSessionPhoto(current, photo));

        const ackPromise = sendInvocationFrame(bytes);
        if (!cameraSheetWasOpen) {
          // `0x03` deliberately enters the backend's transient Camera Mode before set_frame so
          // speculative vision can start. A real camera sheet reports `open:false` as it closes;
          // a library/history photo has no sheet, so settle that same mode without inventing a
          // physical-camera "closed" event. Both messages use one WebSocket and therefore arrive
          // frame-first, settle-second.
          settlePhotoContext();
        }
        const ack = await ackPromise;
        if (ack === "superseded") return; // a newer photo owns the turn now
        if (ack === "not_connected") {
          Alert.alert("Couldn't reach Eura", "The photo didn't send. Try showing her again.");
          return;
        }
        setIsPhotoReady(true);
        photoReadyTimerRef.current = setTimeout(() => setIsPhotoReady(false), 1800);
      } catch (err) {
        console.warn("[LiveScreen] Show Eura failed:", err);
        Alert.alert("Couldn't reach Eura", "The photo didn't send. Try showing her again.");
      } finally {
        setIsShowingEura(false);
      }
    },
    [sendInvocationFrame, settlePhotoContext],
  );

  useEffect(
    () => () => {
      if (photoReadyTimerRef.current) clearTimeout(photoReadyTimerRef.current);
    },
    [],
  );

  useEffect(() => {
    const startedSpeaking =
      previousAgentStateRef.current !== "speaking" && agentState === "speaking";
    previousAgentStateRef.current = agentState;

    if (!isShowingEura) return;
    if (startedSpeaking || connectionStatus !== "connected") {
      setIsShowingEura(false);
    }
  }, [agentState, connectionStatus, isShowingEura]);

  useEffect(() => {
    if (!thinkingAck) return;
    // A very fast answer can beat its sidecar frame to the phone. Never resurrect processing once
    // her response has already started.
    if (agentState === "speaking" || connectionStatus !== "connected") return;
    transcriptAtThinkingAckRef.current = userTranscript;
    setActiveThinkingAckId(thinkingAck.turnId);
    // Deliberately keyed only by the ack. Returning to listening after playback must not reactivate
    // the ack from the completed turn.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [thinkingAck]);

  useEffect(() => {
    // If the user resumes or revises their utterance after the backend ack, listening wins again.
    // This preserves the original "don't cut me off on a pause" behavior during a real barge-in.
    setActiveThinkingAckId((current) =>
      current && userTranscript !== transcriptAtThinkingAckRef.current ? null : current,
    );
  }, [userTranscript]);

  useEffect(() => {
    if (agentState === "speaking" || connectionStatus !== "connected") {
      setActiveThinkingAckId(null);
    }
  }, [agentState, connectionStatus]);

  const hasConfirmedBackendThinking = activeThinkingAckId !== null;

  // Derived state
  const getOrbState = (): "idle" | "listening" | "thinking" | "speaking" => {
    // The connect costs 2-3s now that she no longer pre-connects. The orb carries it: "thinking"
    // is her waking up. An idle orb for three seconds after a tap just reads as a dropped tap.
    if (connectionStatus === "connecting") return "thinking";
    if (hasConfirmedBackendThinking) return "thinking";
    switch (agentState) {
      case "listening":
        return "listening";
      case "thinking":
        return "thinking";
      case "speaking":
        return "speaking";
      default:
        return "idle";
    }
  };
  // Parked to save Hume minutes. She's still in the call; the mic is just cold.
  const isVoiceSuspended = isSessionActive && connectionStatus === "disconnected";
  const displayedOutfit = interactionMode === "voice" ? currentOutfit : null;
  const activeDisplayedOutfit =
    isMultiOutfit && outfitGroups
      ? (outfitGroups[activeOutfitIndex]?.items ?? null)
      : displayedOutfit;
  const activeArtifact =
    interactionMode === "voice"
      ? (sessionArtifacts.find((artifact) => artifact.id === activeArtifactId) ?? null)
      : null;
  const hasActiveArtifact = activeArtifact != null;
  const voiceStageScrollRef = useRef<ScrollView>(null);
  const artifactOrbProgress = useSharedValue(hasActiveArtifact ? 1 : 0);

  useEffect(() => {
    // A newly surfaced artifact should always begin with Eura and its title in view. Without
    // resetting this, a scroll position from a taller previous artifact can strand the next one
    // halfway down the screen.
    voiceStageScrollRef.current?.scrollTo({ y: 0, animated: false });
  }, [activeArtifact?.id]);

  useEffect(() => {
    artifactOrbProgress.value = withTiming(hasActiveArtifact ? 1 : 0, {
      duration: reduceMotion ? 1 : hasActiveArtifact ? ARTIFACT_ORB_OPEN_MS : ARTIFACT_ORB_CLOSE_MS,
      easing: Easing.out(Easing.cubic),
    });
  }, [artifactOrbProgress, hasActiveArtifact, reduceMotion]);

  const artifactOrbStyle = useAnimatedStyle(() => ({
    // Scale from the top-centre so the orb's upper edge stays coupled to its
    // animated layout position rather than appearing to sink as it shrinks.
    transform: [
      {
        scale: 1 - (1 - EURA_ORB_SIZES.md / EURA_ORB_SIZES.lg) * artifactOrbProgress.value,
      },
    ],
  }));

  const artifactLayoutTransition = useMemo(
    () =>
      reduceMotion
        ? undefined
        : LinearTransition.duration(
            hasActiveArtifact ? ARTIFACT_ORB_OPEN_MS : ARTIFACT_ORB_CLOSE_MS,
          ).easing(Easing.out(Easing.cubic)),
    [hasActiveArtifact, reduceMotion],
  );

  // Product, reference, and outfit artifacts all contain horizontal scrollers.
  // Disable the surrounding tab pager while one is visible so overscrolling a
  // carousel edge cannot transfer the same drag to Mart or Profile.
  const hasHorizontalArtifact = activeArtifact != null && activeArtifact.kind !== "visualization";
  const { setHorizontalArtifactActive } = sidebarContext;
  useEffect(() => {
    setHorizontalArtifactActive(hasHorizontalArtifact);
    return () => setHorizontalArtifactActive(false);
  }, [hasHorizontalArtifact, setHorizontalArtifactActive]);

  const recordArtifact = useCallback((artifact: SessionArtifact) => {
    if (lastArtifactSignatureRef.current === artifact.signature) return;
    lastArtifactSignatureRef.current = artifact.signature;
    setSessionArtifacts((current) => appendSessionArtifact(current, artifact));
    setActiveArtifactId(artifact.id);
  }, []);

  const nextArtifactId = useCallback((kind: SessionArtifact["kind"]) => {
    artifactSequenceRef.current += 1;
    return `${kind}-${artifactSequenceRef.current}`;
  }, []);

  useEffect(() => {
    if (!currentOutfit?.length || isOutfitLoading) return;
    const groups = outfitGroups?.length ? outfitGroups : null;
    const signature = groups
      ? `outfit:${groups
          .map((group) => group.items.map((item) => item.item_id || item.display_name).join(","))
          .join("|")}`
      : `outfit:${currentOutfit.map((item) => item.item_id || item.display_name).join(",")}`;
    recordArtifact({
      id: nextArtifactId("outfit"),
      signature,
      kind: "outfit",
      title: groups && groups.length > 1 ? `${groups.length} outfit options` : "Your outfit",
      items: [...currentOutfit],
      groups,
      createdAt: Date.now(),
    });
  }, [currentOutfit, isOutfitLoading, nextArtifactId, outfitGroups, recordArtifact]);

  useEffect(() => {
    if (!shopProducts?.length) return;
    recordArtifact({
      id: nextArtifactId("shop"),
      // Brand + title, NOT product_url — deferred link resolution rewrites the URLs a second
      // later and a URL-keyed signature made that update a duplicate strip.
      signature: shopArtifactSignature(shopProducts),
      kind: "shop",
      // NAME THE PILE. "5 I'd look at" says how many she picked and nothing about what they are,
      // and once two shop turns stack in the artifact history the control offers "2" and "3" with
      // no way to tell which is which. The backend sends the normalised search ("Uniqlo shirts");
      // the count line stays as the fallback for an older backend that sends no label.
      // Sentence case only — never title case. The label carries brand casing the backend
      // resolved ("H&M shirts", "UNTUCKit shirts"), and capitalising every word would break it.
      title: shopProductsLabel
        ? shopProductsLabel.charAt(0).toUpperCase() + shopProductsLabel.slice(1)
        : shopProducts.length === 1
          ? "What I found"
          : `${shopProducts.length} I'd look at`,
      products: [...shopProducts],
      createdAt: Date.now(),
    });
  }, [nextArtifactId, recordArtifact, shopProducts, shopProductsLabel]);

  // The resolved retailer links for a strip that is already on screen. Patched in place: the
  // signature deliberately does not move when a URL does, so the append path would refuse this.
  useEffect(() => {
    if (!shopProductsResolved?.length) return;
    setSessionArtifacts((current) =>
      patchShopArtifactProducts(
        current,
        shopArtifactSignature(shopProductsResolved),
        shopProductsResolved,
      ),
    );
  }, [shopProductsResolved]);

  useEffect(() => {
    if (!referenceCards?.length) return;
    recordArtifact({
      id: nextArtifactId("reference"),
      signature: `reference:${referenceCards
        .map((card) => card.image_url || card.item_name)
        .join("|")}`,
      kind: "reference",
      title: referenceCards.length === 1 ? "What I mean" : "Visual references",
      cards: [...referenceCards],
      createdAt: Date.now(),
    });
  }, [nextArtifactId, recordArtifact, referenceCards]);

  useEffect(() => {
    if (!lookBoard?.slots.length) return;
    recordArtifact({
      id: nextArtifactId("look_board"),
      signature: "look_board:" + lookBoard.board_id,
      kind: "look_board",
      title: lookBoard.title,
      board: lookBoard,
      createdAt: Date.now(),
    });
  }, [lookBoard, nextArtifactId, recordArtifact]);

  // Session artifacts are a live-call workspace. A parked socket does not clear
  // them because isSessionActive remains true; an intentional hang-up does.
  // The PMF survey rides THIS transition, not a mount or a focus: a parked socket keeps
  // isSessionActive true, so this is the one place that knows the viewer actually hung
  // up. Everything else about whether to ask lives in usePmfSurvey.
  const {
    visible: pmfVisible,
    onDone: pmfOnDone,
    notifySessionEnded: pmfNotifySessionEnded,
  } = usePmfSurvey(isSessionActive);

  useEffect(() => {
    if (wasSessionActiveRef.current && !isSessionActive) {
      setSessionArtifacts([]);
      setSessionPhotos([]);
      setLibraryPhoto(null);
      setActiveArtifactId(null);
      artifactSequenceRef.current = 0;
      lastArtifactSignatureRef.current = null;
      pmfNotifySessionEnded();
    }
    wasSessionActiveRef.current = isSessionActive;
  }, [isSessionActive, pmfNotifySessionEnded]);

  const [voiceSubtitle, setVoiceSubtitle] = useState<string | null>(null);
  const [ackSubtitle, setAckSubtitle] = useState<string | null>(null);
  const ackSubtitleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [idleVoicePromptIndex, setIdleVoicePromptIndex] = useState(0);
  const idleVoicePromptOpacity = useSharedValue(1);
  useEffect(() => {
    if (agentState === "speaking" && agentTranscript) {
      if (ackSubtitleTimerRef.current) clearTimeout(ackSubtitleTimerRef.current);
      ackSubtitleTimerRef.current = null;
      setAckSubtitle(null);
      setVoiceSubtitle(agentTranscript);
      return;
    }
    if (!voiceSubtitle) return;
    const timer = setTimeout(() => setVoiceSubtitle(null), 350);
    return () => clearTimeout(timer);
  }, [agentState, agentTranscript, voiceSubtitle]);

  useEffect(
    () => () => {
      if (ackSubtitleTimerRef.current) clearTimeout(ackSubtitleTimerRef.current);
    },
    [],
  );

  // Hume's assistant transcript grows for the entire turn. A subtitle should
  // follow the words being spoken, not quietly become a transcript card that
  // pushes the artifact stage down the screen.
  //
  // WINDOWED BY SENTENCE, NOT BY CHARACTER. The previous version kept the last 100 characters and
  // prefixed "…", so the moment a reply passed 100 chars the subtitle jumped to a mid-word tail:
  //
  //   "…you want. $23, breathable, and the oversized cut fits the minimalist direction"
  //   "…untucked and a bit more relaxed, the UNTUCKit Performance version is $99"
  //
  // Both of those are real screenshots. The reader never saw the opening of the thought and the
  // clause boundaries were arbitrary, which reads as broken rather than as a caption. Keeping the
  // last two COMPLETE sentences bounds the height just as well — that was the whole point of the
  // cap — while every window starts where Eura started a sentence, so her phrasing survives.
  const rollingVoiceSubtitle = useMemo(() => {
    if (!voiceSubtitle) return voiceSubtitle;
    const text = voiceSubtitle.trim();
    if (text.length <= SUBTITLE_MAX_CHARS) return text;

    const sentences = splitSentences(text);
    for (let start = Math.max(0, sentences.length - 2); start < sentences.length; start += 1) {
      const window = sentences.slice(start).join("").trim();
      if (window.length <= SUBTITLE_MAX_CHARS) return window;
    }

    // A single sentence longer than the cap — rare, but a caption still cannot run off the
    // screen. Trim to a WORD boundary and mark it, so the ellipsis means "mid-sentence" rather
    // than being the default state.
    const last = sentences[sentences.length - 1].trim();
    const tail = last.slice(-SUBTITLE_MAX_CHARS);
    const firstSpace = tail.indexOf(" ");
    return `…${firstSpace >= 0 ? tail.slice(firstSpace + 1) : tail}`;
  }, [voiceSubtitle]);

  const isIdleVoicePrompt =
    connectionStatus === "disconnected" && !isSessionActive && !isShowingEura;
  useEffect(() => {
    if (!isIdleVoicePrompt) {
      setIdleVoicePromptIndex(0);
      idleVoicePromptOpacity.value = 1;
      return;
    }

    const fadeDuration = reduceMotion ? 1 : IDLE_VOICE_PROMPT_FADE_MS;
    const easing = Easing.inOut(Easing.cubic);
    let cancelled = false;
    let holdTimer: ReturnType<typeof setTimeout> | undefined;
    let swapTimer: ReturnType<typeof setTimeout> | undefined;
    let settleTimer: ReturnType<typeof setTimeout> | undefined;

    const scheduleNextPrompt = () => {
      holdTimer = setTimeout(() => {
        if (cancelled) return;
        idleVoicePromptOpacity.value = withTiming(0, { duration: fadeDuration, easing });

        swapTimer = setTimeout(() => {
          if (cancelled) return;
          setIdleVoicePromptIndex((current) => (current + 1) % IDLE_VOICE_PROMPTS.length);
          idleVoicePromptOpacity.value = withTiming(1, { duration: fadeDuration, easing });
          settleTimer = setTimeout(scheduleNextPrompt, fadeDuration);
        }, fadeDuration);
      }, IDLE_VOICE_PROMPT_HOLD_MS);
    };

    scheduleNextPrompt();
    return () => {
      cancelled = true;
      if (holdTimer) clearTimeout(holdTimer);
      if (swapTimer) clearTimeout(swapTimer);
      if (settleTimer) clearTimeout(settleTimer);
    };
  }, [idleVoicePromptOpacity, isIdleVoicePrompt, reduceMotion]);
  const idleVoicePromptStyle = useAnimatedStyle(() => ({
    opacity: idleVoicePromptOpacity.value,
  }));

  // Hume's `listening` state only describes its audio turn. Sidecar work can continue after Hume
  // has finished a bridge line and gone back to listening, so pending commerce/outfit work must
  // take precedence or the screen falsely tells the user Eura is waiting for more speech.
  const voiceImageProgressText = useProgressText(VOICE_IMAGE_PROGRESS_STAGES, isShowingEura);
  const { text: baseVoiceStatusText, isProcessing: isVoiceProcessing } = getVoiceStatus({
    connectionStatus,
    agentState,
    isSessionActive,
    isShowingEura,
    isVoiceSuspended,
    isAudioEnabled,
    isOutfitLoading,
    hasShopPending: !!shopPending,
    hasThinkingAck: hasConfirmedBackendThinking,
    idlePrompt: IDLE_VOICE_PROMPTS[idleVoicePromptIndex],
  });
  const voiceThinkingProgressText = useProgressText(CHAT_PROGRESS_STAGES, isVoiceProcessing);
  const voiceStatusText = isShowingEura
    ? voiceImageProgressText
    : isPhotoReady && agentState === "listening"
      ? "Photo ready"
      : (agentState === "thinking" || hasConfirmedBackendThinking) &&
          !isOutfitLoading &&
          !shopPending
        ? voiceThinkingProgressText
        : baseVoiceStatusText;

  const VoiceWaveIcon = ({ color = colors.foreground }: { color?: string }) => (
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
  // --- Schedule/save state (extracted to hook) ---
  const dismissOutfitCore = useCallback(() => {
    // Track dismiss before clearing state (fire-and-forget)
    const outfitToTrack = activeDisplayedOutfit ?? displayedOutfit;
    if (outfitToTrack && outfitToTrack.length > 0) {
      trackOutfitDismissed(outfitToTrack.map((i) => i.item_id).filter(Boolean));
    }
    dismissOutfit();
  }, [dismissOutfit, activeDisplayedOutfit, displayedOutfit]);

  // --- Effects ---
  useEffect(() => {
    setActiveScreen("Live");
    // The "Hi, I'm Eura" welcome card is retired (was resurfacing on every login because
    // logout() wipes ONBOARDING_KEYS.GREETING_SEEN via clearOnboardingState() and nothing
    // ever restored it for a returning user — see AuthContext.syncOnboardingFromServer,
    // which only reconciles the COMPLETED flag). Rather than patch that persistence gap,
    // the card itself is cut: showGreeting is intentionally never set to true.
    //
    // Camera permission is deliberately NOT requested here. Eura is voice-first and blind by
    // default — a user who never grants the camera should still get the whole coaching product.
    // We ask at the moment she's actually invited to look (handleOpenCamera).
  }, [setActiveScreen]);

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
    // The beats hold the mic down through Beats 4-5 while Eura's pre-recorded
    // clips play. Eura IS on screen then, so without this clause the effect
    // would immediately undo that suppression and the mic would listen to her
    // own voice — with AEC treating it as far-end speech.
    setMicPaused(!isEuraOnScreen || areBeatsActive);
  }, [isEuraOnScreen, areBeatsActive, setMicPaused]);

  // The beats own the speaker for exactly as long as their overlay is up. Hume's
  // automatic greeting stays suppressed until the authored beats are finished.
  // The first live session then has one voice source: Hume.
  useEffect(() => {
    setAudioOutputSuppressed(areBeatsActive);
  }, [areBeatsActive, setAudioOutputSuppressed]);

  // SHE KEEPS TALKING WHILE THE SEARCH RUNS.
  //
  // A cold SerpAPI query is 7-9s. She says her bridge line and then goes quiet until the results
  // land, which reads as a freeze rather than a search. The backend cannot fill that gap — Hume
  // concatenates a whole CLM stream into one utterance — so the phone speaks HER authored copy
  // (carried on the shop_pending frame) through sendAssistantInput, which is the only frame that
  // speaks our text without a CLM round-trip.
  //
  // ONE beat, not a loop: every beat is another chance to talk over the user, and repeated filler
  // reads as nervous. See components/live/spokenBeat for what each gate condition protects.
  const lastUserSpokeAtRef = useRef(0);
  useEffect(() => {
    lastUserSpokeAtRef.current = Date.now();
  }, [userTranscript]);

  const spokenBeatForRef = useRef<number>(0);
  //: Which ack frame has already played. Revised Hume transcripts can create distinct frames
  //: for one logical utterance, so the session-level cooldown below is the second guard.
  const ackPlayedForRef = useRef<string | null>(null);
  const lastAckPlayedAtRef = useRef<number>(0);
  //: Clips used this session, so rotation never repeats until the set is exhausted. One clip
  //: heard six times turns a considered pause into a verbal tic.
  const ackUsedKeysRef = useRef<string[]>([]);
  useEffect(() => {
    if (!shopPending?.beat) return;
    if (spokenBeatForRef.current === shopPending.at) return;

    const timer = setTimeout(() => {
      const ok = canSpeakBeat({
        agentState,
        isConnected: connectionStatus === "connected",
        // Suspension drops the Hume socket, so connectionStatus already covers it; passing it
        // explicitly keeps the gate readable next to its own documentation.
        isSuspended: connectionStatus !== "connected",
        // `areBeatsActive` IS the suppression flag: setAudioOutputSuppressed(areBeatsActive)
        // below is its only writer, and useHumeEVI exposes the setter but not the value. A beat
        // sent while suppressed is dropped on the floor, not queued.
        audioSuppressed: areBeatsActive,
        msSinceUserSpoke: Date.now() - lastUserSpokeAtRef.current,
        alreadySpoken: spokenBeatForRef.current === shopPending.at,
      });
      if (!ok) return;
      spokenBeatForRef.current = shopPending.at;
      sendAssistantInput(shopPending.beat);
    }, BEAT_DELAY_MS);

    return () => clearTimeout(timer);
    // agentState is deliberately NOT a dependency: re-arming the timer every time she starts or
    // stops speaking would push the beat further and further out and it would never fire. It is
    // read inside the timeout, which is the moment that matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shopPending, areBeatsActive, connectionStatus, sendAssistantInput]);

  // THINKING ACK — cover the wait while she answers.
  //
  // A coaching turn is ~5.2s median and ~94% of it is model time, so the wait cannot be
  // shortened, only covered. The backend fires `thinking_ack` the moment the intent is known
  // (~1s in) and has already decided the turn deserves one; this only decides whether the
  // phone can make a sound right now, and which clip.
  //
  // NOT sendAssistantInput. This plays a BUNDLED clip through the native module, so Hume is
  // not involved: no send to be refused, no turn state to collide with, and the audio hub's
  // .videoChat mode means iOS voice processing cancels it out of the mic rather than hearing
  // it as a barge-in. That is the same path the session-ready cue uses.
  useEffect(() => {
    if (!thinkingAck) return;
    if (!thinkingAck.audible) return;
    const ok = canPlayAck({
      agentState,
      isConnected: connectionStatus === "connected",
      isSuspended: connectionStatus !== "connected",
      // Beats own the audio surface while they run; a clip enqueued during suppression is
      // dropped on the floor, not queued — same hazard the shop beat guards against.
      audioSuppressed: areBeatsActive,
      alreadyPlayedThisTurn: ackPlayedForRef.current === thinkingAck.turnId,
      msSinceLastAck:
        lastAckPlayedAtRef.current === 0
          ? Number.POSITIVE_INFINITY
          : Date.now() - lastAckPlayedAtRef.current,
    });
    if (!ok) return;
    const eligibleKeys = ackKeysForIntent(thinkingAck.intent, ACK_KEYS);
    const key = nextAckKey(eligibleKeys, ackUsedKeysRef.current);
    if (!key) return;
    const asset = EURA_AUDIO.acks.byKey(key);
    if (asset == null) return;
    ackPlayedForRef.current = thinkingAck.turnId;
    lastAckPlayedAtRef.current = Date.now();
    ackUsedKeysRef.current = [...ackUsedKeysRef.current, key];
    if (ackUsedKeysRef.current.length >= ACK_KEYS.length) ackUsedKeysRef.current = [];
    setAckSubtitle(ackSubtitleForKey(key));
    if (ackSubtitleTimerRef.current) clearTimeout(ackSubtitleTimerRef.current);
    ackSubtitleTimerRef.current = setTimeout(() => {
      ackSubtitleTimerRef.current = null;
      setAckSubtitle(null);
    }, ACK_SUBTITLE_DURATION_MS);
    void playBundledPcmWav(asset);
    // agentState is read at fire time and is deliberately not a dependency — the frame arrives
    // once and is acted on once; re-running as she moves through states would replay the clip.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [thinkingAck, areBeatsActive, connectionStatus, playBundledPcmWav]);

  // Prewarm every ack the way the connect cue is prewarmed. Decoding at play time would land
  // the sound after the moment it exists to cover, which is the whole feature failing quietly.
  useEffect(() => {
    for (const key of ACK_KEYS) {
      const asset = EURA_AUDIO.acks.byKey(key);
      if (asset != null) void prepareBundledPcmWav(asset);
    }
  }, [prepareBundledPcmWav]);

  // AND LAND THE PAYOFF OUT LOUD. Without this both spoken beats are about waiting and nothing
  // lands on the result — the cards appear in silence and she stays mute until spoken to, which
  // for a voice-first stylist reduces her to a search panel with a voice wrapper.
  const spokenDoneAtRef = useRef<number>(0);
  useEffect(() => {
    if (!shopDoneBeat?.beat) return;
    if (spokenDoneAtRef.current === shopDoneBeat.at) return;
    if (
      !canSpeakBeat({
        agentState,
        isConnected: connectionStatus === "connected",
        isSuspended: connectionStatus !== "connected",
        audioSuppressed: areBeatsActive,
        msSinceUserSpoke: Date.now() - lastUserSpokeAtRef.current,
        alreadySpoken: false,
      })
    ) {
      return;
    }
    spokenDoneAtRef.current = shopDoneBeat.at;
    sendAssistantInput(shopDoneBeat.beat);
  }, [shopDoneBeat, agentState, areBeatsActive, connectionStatus, sendAssistantInput]);

  /**
   * "The mic is live now" — a haptic and a short chime the instant the session connects.
   *
   * Until this, a returning user tapping the orb got two to three seconds of
   * "Connecting to Eura…", then the word "listening", then silence. There was no
   * greeting on any axis: the frontend's "Hi, I'm Eura" card is dead code
   * (showGreeting is never set true) and the backend deliberately answers Hume's
   * chat-start instruction with an empty chunk. So nothing marked the moment the
   * microphone actually opened.
   *
   * READ THIS BEFORE ADDING A SPOKEN OPENER. The chime is a TRANSPORT signal, not a
   * relationship one. It says the socket is up; it says nothing about Eura
   * remembering you, and it should never be mistaken for having answered that
   * question. If a memory-grounded spoken opener ships, both would fire on this same
   * event — and the chime is the one that yields.
   *
   * Keyed on chatId rather than a boolean ref. connectionStatus returns to
   * "connected" after any reconnect on a flaky network: a ref that never resets
   * would leave a reconnected user with no cue at all (reading as a dead mic), and
   * one that resets on disconnect would chime repeatedly through a bad connection.
   * One chatId is one real session, so this is exactly one cue per session.
   */
  const connectCuePlayedForChatRef = useRef<string | null>(null);
  useEffect(() => {
    if (connectionStatus !== "connected" || !chatId) return;
    if (connectCuePlayedForChatRef.current === chatId) return;

    connectCuePlayedForChatRef.current = chatId;
    mediumImpactHaptic();
    // Skip the chime during onboarding and the first session so it cannot collide
    // with authored beat audio or Hume's live greeting. The haptic above is silent
    // and still marks that the microphone is ready.
    if (areBeatsActive || isFirstSessionActive) return;
    const asset = EURA_AUDIO.cues.sessionReadyPcm();
    // Native enqueue, not expo-audio — expo-audio is released before Hume takes the
    // audio graph, so it cannot play anything while a session is live.
    if (asset != null) void playBundledPcmWav(asset);
  }, [connectionStatus, chatId, areBeatsActive, isFirstSessionActive, playBundledPcmWav]);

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

  const handleOpenVoiceLibrary = useCallback(async () => {
    if (isPickingVoicePhoto || isShowingEura) return;
    setIsPickingVoicePhoto(true);
    try {
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ["images"],
        quality: 1,
        selectionLimit: 1,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset?.uri) {
        Alert.alert("Couldn't use that photo", "Choose another photo and try again.");
        return;
      }
      setLibraryPhoto(await prepareInvocationPhoto(asset.uri, "library"));
    } catch (err) {
      console.warn("[LiveScreen] Photo library failed:", err);
      Alert.alert("Couldn't open Photos", "Check photo access in Settings and try again.", [
        { text: "Not now", style: "cancel" },
        { text: "Open Settings", onPress: () => Linking.openSettings() },
      ]);
    } finally {
      setIsPickingVoicePhoto(false);
      // PHPicker can invalidate iOS microphone capture while leaving Hume's socket connected.
      // The photo prompt is text-injected and would still work, masking the dead mic until the
      // user answers Eura. Rebuild capture as the picker closes; the hook reapplies their mute.
      await restoreMicAfterInterruption();
    }
  }, [isPickingVoicePhoto, isShowingEura, restoreMicAfterInterruption]);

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
      if (isFirstSessionActive) {
        // The user's hang-up is the intentionally simple first-session boundary.
        // End first-session conversational mode immediately; persistence only
        // decides whether a killed app needs to restore it on the next launch.
        setIsFirstSessionActive(false);
        AsyncStorage.removeItem(ONBOARDING_KEYS.FIRST_SESSION_PENDING).catch((err) => {
          console.warn("[onboarding] could not persist first-session completion", err);
        });
      }
    } else if (connectionStatus === "connecting") {
      // Don't toggle during connection — just wait
      return;
    } else {
      await connect();
      try {
        await AsyncStorage.setItem(ONBOARDING_KEYS.GREETING_SEEN, "true");
      } catch {
        // A failed convenience flag must never block the voice connection.
      }
      setShowGreeting(false);
    }
  };

  // --- Mode switching ---
  const switchToTextMode = useCallback(async () => {
    if (interactionMode !== "text") selectionHaptic();
    setInteractionMode("text");
    if (!hasStartedConversation.current) {
      await startNewConversation();
      hasStartedConversation.current = true;
    }
  }, [interactionMode, startNewConversation]);

  const switchToVoiceMode = useCallback(async () => {
    if (interactionMode !== "voice") selectionHaptic();
    setIsChatCameraOpen(false);
    setInteractionMode("voice");
  }, [interactionMode]);

  const handleToggleAudio = useCallback(() => {
    selectionHaptic();
    toggleAudio();
  }, [toggleAudio]);

  // --- Text mode chat handlers ---
  const handleChatSend = useCallback(async () => {
    const text = chatInputText.trim();
    if (!text && !chatAttachment) return;
    const attachments = chatAttachment
      ? [{ type: "image" as const, data: chatAttachment.base64 }]
      : undefined;
    setChatInputText("");
    setChatAttachment(null);
    // A photo is already a complete turn. Preserve an empty caption so Eura can read it
    // against the conversation as-is instead of inventing intent on the user's behalf.
    await sendChatMessage(text, attachments);
  }, [chatInputText, chatAttachment, sendChatMessage]);

  const handleChatChoosePhoto = useCallback(async () => {
    try {
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ["images"],
        quality: 1,
        selectionLimit: 1,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset?.uri) {
        setChatError("Selected image could not be processed. Try another photo.");
        return;
      }
      const prepared = await prepareInvocationPhoto(asset.uri, "library");
      setChatAttachment({ uri: prepared.uri, base64: prepared.base64 });
    } catch {
      setChatError("Could not open photo library — check permissions");
    }
  }, [setChatError]);

  const handleOpenChatCamera = useCallback(async () => {
    const { status } = await Camera.requestCameraPermissionsAsync();
    if (status !== "granted") {
      Alert.alert("Camera access needed", "Allow camera access to attach a new photo.", [
        { text: "Not now", style: "cancel" },
        { text: "Open Settings", onPress: () => Linking.openSettings() },
      ]);
      return;
    }
    Keyboard.dismiss();
    setIsChatCameraOpen(true);
  }, []);

  const handleConfirmChatCameraPhoto = useCallback((photo: InvocationPhoto) => {
    // A checkmark confirms the capture into the draft. The composer remains the only place that
    // can send it, so the user can add context before Eura receives anything.
    setChatAttachment({ uri: photo.uri, base64: photo.base64 });
  }, []);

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

  const renderChatMessage = useCallback(
    ({ item }: { item: ChatMessage }) => {
      const entrance = messageEntranceRef.current;
      const animateEntrance = entrance.initialized && !entrance.seen.has(item.id);
      entrance.seen.add(item.id);
      return (
        <MessageBubble
          message={item}
          onSuggestionPress={handleSuggestionPress}
          onActionPress={handleActionPress}
          animateEntrance={animateEntrance}
        />
      );
    },
    [handleSuggestionPress, handleActionPress],
  );

  const chatKeyExtractor = useCallback((item: ChatMessage) => item.id, []);

  useEffect(() => {
    if (isChatLoading) {
      messageEntranceRef.current.initialized = false;
      messageEntranceRef.current.seen.clear();
      return;
    }
    if (messageEntranceRef.current.initialized) return;
    for (const message of chatMessages) messageEntranceRef.current.seen.add(message.id);
    messageEntranceRef.current.initialized = true;
  }, [chatMessages, isChatLoading]);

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

  /**
   * Keyboard clearance, measured rather than derived.
   *
   * This used to be a KeyboardAvoidingView. RN's implementation stores its own
   * frame from onLayout — which is PARENT-relative — and subtracts a
   * WINDOW-absolute keyboard Y, so anything between it and the window (here: a
   * SafeAreaView's paddingTop, and the tab bar below) silently skews the result.
   * keyboardVerticalOffset then becomes a fudge factor you have to keep re-guessing
   * per device.
   *
   * measureInWindow gives the container's true bottom in the same coordinate space
   * the keyboard reports, so the padding is just the overlap between the two. No
   * inset arithmetic, no tab-bar constant, nothing to re-tune on a new screen size.
   *
   * Measuring is stable under its own padding: the container is flex:1, so
   * paddingBottom insets its children without changing its own frame.
   */
  const chatContainerRef = useRef<View>(null);
  const [keyboardClearance, setKeyboardClearance] = useState(0);

  useEffect(() => {
    if (interactionMode !== "text") {
      setKeyboardClearance(0);
      return;
    }

    const applyFrame = (event: KeyboardEvent) => {
      const keyboardTop = event.endCoordinates.screenY;
      const node = chatContainerRef.current;
      if (!node) return;
      node.measureInWindow((_x, y, _width, height) => {
        const containerBottom = y + height;
        setKeyboardClearance(Math.max(0, containerBottom - keyboardTop));
      });
    };
    const clear = () => setKeyboardClearance(0);

    // willShow/willChangeFrame so the padding moves with the keyboard animation
    // rather than snapping after it. didShow is the Android-safe backstop.
    const subs = [
      Keyboard.addListener("keyboardWillShow", applyFrame),
      Keyboard.addListener("keyboardWillChangeFrame", applyFrame),
      Keyboard.addListener("keyboardDidShow", applyFrame),
      Keyboard.addListener("keyboardWillHide", clear),
      Keyboard.addListener("keyboardDidHide", clear),
    ];
    return () => subs.forEach((sub) => sub.remove());
  }, [interactionMode]);

  // No camera-permission gate here on purpose — voice must work whether or not she can ever see.

  return (
    <View style={{ flex: 1 }}>
      <PmfSurvey visible={pmfVisible} onDone={pmfOnDone} />
      <View
        style={{
          flex: 1,
          backgroundColor: colors.background,
        }}
      >
        {/* Voice mode has no camera preview — Eura is blind until she's invited to look. */}

        <GestureDetector gesture={Gesture.Native()}>
          <SafeAreaView
            edges={["top"]}
            className="flex-1"
            pointerEvents={interactionMode === "text" ? "auto" : "box-none"}
            style={{
              backgroundColor: colors.background,
            }}
          >
            {interactionMode === "voice" && <AtelierBackdrop />}

            {/* Ambient weather — one emoji + temperature (top left).
                Same gate as the mode toggle opposite it: onboarding is full-bleed
                and owns the whole screen, so nothing floats over it. */}
            {!isOnboardingExperienceActive && <WeatherGlance />}

            {/* Mode Toggle — Voice / Text + Auto lightning (top right) */}
            {!isOnboardingExperienceActive && (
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
                      backgroundColor: colors.secondary,
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <RotateCcw color={colors.foreground} size={18} />
                  </TouchableOpacity>
                )}
                <View
                  style={{
                    flexDirection: "row",
                    backgroundColor: colors.secondary,
                    borderRadius: 20,
                    padding: 2,
                    width: 92,
                    height: 40,
                  }}
                >
                  <Animated.View
                    pointerEvents="none"
                    style={[
                      {
                        position: "absolute",
                        top: 2,
                        left: 2,
                        width: 44,
                        height: 36,
                        borderRadius: 18,
                        backgroundColor: withAlpha(colors.primary, 0.3),
                      },
                      modeIndicatorStyle,
                    ]}
                  />
                  <TouchableOpacity
                    onPress={switchToVoiceMode}
                    style={{
                      width: 44,
                      height: 36,
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                    accessibilityRole="tab"
                    accessibilityLabel="Voice mode"
                    accessibilityState={{ selected: interactionMode === "voice" }}
                  >
                    <VoiceWaveIcon color={colors.foreground} />
                  </TouchableOpacity>
                  <TouchableOpacity
                    onPress={switchToTextMode}
                    style={{
                      width: 44,
                      height: 36,
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                    accessibilityRole="tab"
                    accessibilityLabel="Text mode"
                    accessibilityState={{ selected: interactionMode === "text" }}
                  >
                    <MessageCircle size={18} color={colors.foreground} />
                  </TouchableOpacity>
                </View>
              </View>
            )}

            {/* ===== TEXT MODE UI ===== */}
            {interactionMode === "text" && (
              <Animated.View
                entering={
                  reduceMotion
                    ? FadeIn.duration(120)
                    : FadeIn.duration(190).withInitialValues({
                        opacity: 0,
                        transform: [{ translateX: 8 }],
                      })
                }
                exiting={reduceMotion ? FadeOut.duration(1) : FadeOutRight.duration(150)}
                style={{ flex: 1, backgroundColor: colors.background }}
              >
                <ConstellationBackdrop variant="textChat" />
                <View style={{ height: 62, backgroundColor: colors.background }} />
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
                <View ref={chatContainerRef} style={{ flex: 1, paddingBottom: keyboardClearance }}>
                  <FlatList
                    ref={chatListRef}
                    data={chatMessages}
                    renderItem={renderChatMessage}
                    keyExtractor={chatKeyExtractor}
                    contentContainerStyle={{ paddingTop: 8, paddingBottom: 16 }}
                    keyboardShouldPersistTaps="handled"
                    keyboardDismissMode="interactive"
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
                    onTakePhoto={handleOpenChatCamera}
                    onChoosePhoto={handleChatChoosePhoto}
                    attachment={chatAttachment}
                    onRemoveAttachment={() => setChatAttachment(null)}
                    isSending={isChatSending}
                    /*
                      The tab bar normally supplies the home-indicator clearance, but
                      RootNavigator hides it whenever the onboarding beats are
                      active. Preserve the home-indicator clearance during that
                      full-screen handoff.
                    */
                    bottomInset={isOnboardingExperienceActive ? insets.bottom : 0}
                    onFocusInput={() => scrollChatToBottom(false)}
                  />
                </View>
              </Animated.View>
            )}

            {/* ===== VOICE MODE UI ===== */}
            {/* Onboarding Beats 2-5 — full-bleed above everything. Once they
                finish, the connected socket continues on the regular Eura page. */}
            {areBeatsActive && (
              <OnboardingBeats
                beat={beats.beat}
                isSpeaking={beats.isSpeaking}
                audioLevel={beats.audioLevel}
                arrivalReady={beats.arrivalReady}
                subtitle={beats.subtitle}
                gender={beats.gender}
                chips={beats.chips}
                laneConfirmed={beats.laneConfirmed}
                onSelectGender={beats.selectGender}
                onToggleChip={beats.toggleChip}
                onConfirmLane={beats.confirmLane}
                onLeaveLocation={beats.leaveLocation}
                onLeavePinterest={beats.leavePinterest}
                onArrivalStart={beats.startArrival}
                onArrivalComplete={beats.markArrivalComplete}
              />
            )}

            {/* Greeting Overlay */}
            {interactionMode === "voice" &&
              showGreeting &&
              !areBeatsActive &&
              !liveParams.onboardingBeats && (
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
                      className="font-display text-2xl mb-3 text-center"
                    >
                      Hi, I&apos;m Eura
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
                            await AsyncStorage.setItem(ONBOARDING_KEYS.GREETING_SEEN, "true");
                          } catch {
                            // This retired fallback remains dismissible if storage is unavailable.
                          }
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

            {/* One shared voice stage for first and returning sessions. The orb
                owns the empty state; artifacts reflow beneath Eura instead of
                covering her and the call controls with a bottom sheet. */}
            {interactionMode === "voice" && (!areBeatsActive || isHandoffBeatActive) && (
              <Animated.ScrollView
                ref={voiceStageScrollRef}
                entering={
                  isHandoffBeatActive
                    ? FadeIn.duration(350)
                    : reduceMotion
                      ? FadeIn.duration(120)
                      : FadeIn.duration(190).withInitialValues({
                          opacity: 0,
                          transform: [{ translateX: -8 }],
                        })
                }
                exiting={reduceMotion ? FadeOut.duration(1) : FadeOutLeft.duration(150)}
                style={{ flex: 1, width: "100%" }}
                contentContainerStyle={{
                  flexGrow: 1,
                  alignItems: "center",
                  justifyContent: activeArtifact ? "flex-start" : "center",
                  // Pull Eura into the unused upper space when an artifact is
                  // present, then spend that room on separation below her.
                  paddingTop: activeArtifact ? 40 : 24,
                  // While onboarding hides the tab bar, reserve the same space
                  // it will occupy afterward. Key this to the shared context so
                  // the reservation disappears in the exact render that brings
                  // the tab bar back—no one-frame vertical jump.
                  paddingBottom:
                    (sidebarContext.beatsActive ? MAIN_TAB_BAR_HEIGHT + insets.bottom : 0) +
                    // The session buttons are absolutely positioned in the
                    // large empty area below this stage. Artifacts use that
                    // lower space as scroll clearance, so large Dynamic Type
                    // content can move fully above the controls instead of
                    // being clipped behind them.
                    (isSessionActive && activeArtifact
                      ? sessionPhotos.length > 0
                        ? 132
                        : 88
                      : 28),
                }}
                scrollEnabled={hasActiveArtifact}
                showsVerticalScrollIndicator={hasActiveArtifact}
                directionalLockEnabled
                alwaysBounceVertical={false}
                contentInsetAdjustmentBehavior="never"
              >
                <Animated.View
                  layout={artifactLayoutTransition}
                  style={{
                    width: EURA_ORB_SIZES.lg,
                    // The layout footprint contracts with the visual while the
                    // rendered orb stays large enough to scale as one intact mark.
                    height: hasActiveArtifact ? EURA_ORB_SIZES.md : EURA_ORB_SIZES.lg,
                    alignItems: "center",
                  }}
                >
                  <Animated.View
                    style={[
                      {
                        width: EURA_ORB_SIZES.lg,
                        height: EURA_ORB_SIZES.lg,
                        transformOrigin: "top center",
                      },
                      artifactOrbStyle,
                    ]}
                  >
                    <EuraOrb
                      state={
                        isHandoffBeatActive
                          ? beats.isSpeaking
                            ? "speaking"
                            : "idle"
                          : getOrbState()
                      }
                      size="lg"
                      onPress={isHandoffBeatActive ? undefined : handleConnect}
                      audioLevel={isHandoffBeatActive ? beats.audioLevel : audioLevel}
                    />
                  </Animated.View>
                </Animated.View>

                <Animated.View
                  layout={artifactLayoutTransition}
                  style={{
                    width: "100%",
                    minHeight: activeArtifact ? 66 : 88,
                    alignItems: "center",
                    justifyContent: "center",
                    paddingHorizontal: 28,
                    marginTop: activeArtifact ? 18 : 22,
                  }}
                  pointerEvents="none"
                  accessibilityLiveRegion={isIdleVoicePrompt ? "none" : "polite"}
                >
                  {!isHandoffBeatActive &&
                    !isIdleVoicePrompt &&
                    !rollingVoiceSubtitle &&
                    voiceStatusText &&
                    (isVoiceProcessing || agentState === "listening") && (
                      <Animated.View
                        key={voiceStatusText}
                        entering={FadeIn.duration(reduceMotion ? 1 : 180)}
                        exiting={FadeOut.duration(reduceMotion ? 1 : 140)}
                        style={{
                          flexDirection: "row",
                          alignItems: "center",
                          gap: 7,
                          paddingHorizontal: 4,
                          paddingVertical: 6,
                        }}
                        accessibilityLabel={voiceStatusText}
                      >
                        <View
                          style={{
                            width: 7,
                            height: 7,
                            borderRadius: 3.5,
                            // Green means the microphone is live. Processing uses the same quiet
                            // plum shift as the orb, so the two states no longer look identical.
                            backgroundColor: isVoiceProcessing ? colors.cosmicPlum : colors.primary,
                            opacity: isVoiceProcessing ? 0.78 : 1,
                          }}
                        />
                        <Text
                          style={{
                            color: colors.mutedForeground,
                            fontSize: 14,
                            lineHeight: 20,
                            fontWeight: "500",
                            textAlign: "center",
                          }}
                        >
                          {voiceStatusText}
                        </Text>
                      </Animated.View>
                    )}

                  {(
                    isHandoffBeatActive
                      ? beats.subtitle
                      : rollingVoiceSubtitle || (!isVoiceProcessing ? ackSubtitle : null)
                  ) ? (
                    <Animated.View
                      key={
                        isHandoffBeatActive
                          ? beats.subtitle
                          : rollingVoiceSubtitle || (!isVoiceProcessing ? ackSubtitle : null)
                      }
                      entering={FadeIn.duration(150)}
                      exiting={FadeOut.duration(120)}
                      style={{
                        maxWidth: 560,
                        borderRadius: 14,
                        paddingHorizontal: 16,
                        paddingVertical: 10,
                        backgroundColor: withAlpha(colors.secondary, 0.9),
                      }}
                    >
                      <Text
                        style={{
                          color: colors.foreground,
                          fontSize: 16,
                          lineHeight: 23,
                          textAlign: "center",
                        }}
                      >
                        {isHandoffBeatActive
                          ? beats.subtitle
                          : rollingVoiceSubtitle || (!isVoiceProcessing ? ackSubtitle : null)}
                      </Text>
                    </Animated.View>
                  ) : !isHandoffBeatActive && isIdleVoicePrompt ? (
                    <View
                      style={{
                        width: 300,
                        height: 20,
                        justifyContent: "center",
                        opacity: 0.8,
                      }}
                      accessibilityLabel={voiceStatusText}
                    >
                      <Animated.View
                        style={[
                          {
                            position: "absolute",
                            left: 0,
                            right: 0,
                            alignItems: "center",
                          },
                          idleVoicePromptStyle,
                        ]}
                      >
                        <Text
                          numberOfLines={1}
                          style={{
                            color: colors.mutedForeground,
                            fontSize: 14,
                            textAlign: "center",
                          }}
                        >
                          {IDLE_VOICE_PROMPTS[idleVoicePromptIndex]}
                        </Text>
                      </Animated.View>
                    </View>
                  ) : null}
                </Animated.View>

                {outfitLoadingTimedOut && !activeArtifact && (
                  <Animated.View entering={FadeIn} style={{ alignItems: "center", marginTop: 12 }}>
                    <Text style={{ color: colors.mutedForeground, fontSize: 13 }}>
                      Outfit generation timed out
                    </Text>
                    <TouchableOpacity
                      onPress={() => {
                        const outfitToTrack = activeDisplayedOutfit ?? displayedOutfit;
                        if (outfitToTrack?.length) {
                          trackOutfitRegenerated(
                            outfitToTrack.map((item) => item.item_id).filter(Boolean),
                          );
                        }
                        sendChatMessage("Generate another outfit");
                      }}
                      style={{
                        marginTop: 10,
                        borderRadius: 18,
                        paddingHorizontal: 16,
                        paddingVertical: 9,
                        backgroundColor: colors.primary,
                      }}
                      accessibilityRole="button"
                      accessibilityLabel="Try generating the outfit again"
                    >
                      <Text style={{ color: colors.primaryForeground, fontWeight: "600" }}>
                        Try Again
                      </Text>
                    </TouchableOpacity>
                  </Animated.View>
                )}

                {!activeArtifact && sessionArtifacts.length > 0 && (
                  <TouchableOpacity
                    onPress={() => setActiveArtifactId(sessionArtifacts.at(-1)?.id ?? null)}
                    style={{
                      flexDirection: "row",
                      alignItems: "center",
                      gap: 7,
                      marginTop: 14,
                      borderRadius: 18,
                      paddingHorizontal: 13,
                      paddingVertical: 9,
                      backgroundColor: withAlpha(colors.secondary, 0.9),
                    }}
                    accessibilityRole="button"
                    accessibilityLabel={`Show ${sessionArtifacts.length} session artifacts`}
                  >
                    <Layers3 size={15} color={colors.foreground} />
                    <Text style={{ color: colors.foreground, fontSize: 13 }}>
                      {sessionArtifacts.length === 1
                        ? "Show artifact"
                        : `Show ${sessionArtifacts.length} artifacts`}
                    </Text>
                  </TouchableOpacity>
                )}

                <LiveArtifactStage
                  artifact={activeArtifact}
                  artifacts={sessionArtifacts}
                  onSelectArtifact={setActiveArtifactId}
                  onDismissArtifact={() => {
                    if (activeArtifact?.kind === "outfit") dismissOutfitCore();
                    if (activeArtifact?.kind === "shop") dismissShopProducts();
                    if (activeArtifact?.kind === "reference") dismissReferenceCards();
                    if (activeArtifact?.kind === "look_board") dismissLookBoard();
                    setActiveArtifactId(null);
                  }}
                />
              </Animated.ScrollView>
            )}

            {/* A denied microphone is not a connection error — it's a settled OS decision, and the
                only thing that changes it lives in Settings. So it gets its own card with the trip
                there attached, and it takes precedence over the red banner below (which would
                otherwise say the same thing with no way to act on it). Deliberately not a modal:
                text mode still works, and she can still be read. */}
            {interactionMode === "voice" && isMicPermissionDenied && (
              // Lower than the error banner below it: this card is three rows tall, and at the
              // banner's top-24 it sits on top of the menu button — locking the user out of the
              // sidebar for as long as their mic is denied.
              <Animated.View entering={FadeIn} className="absolute top-36 left-6 right-6 z-10">
                <View
                  className="rounded-xl p-4"
                  style={{ backgroundColor: withAlpha(colors.card, 0.95) }}
                >
                  <View className="flex-row items-center justify-center gap-2 mb-2">
                    <MicOff size={18} color={colors.cardForeground} />
                    <Text className="font-medium" style={{ color: colors.cardForeground }}>
                      Eura needs the microphone to talk
                    </Text>
                  </View>
                  <Text
                    className="text-center mb-3"
                    style={{ color: withAlpha(colors.cardForeground, 0.7) }}
                  >
                    Enable it in Settings and tap the orb again. You can keep typing to her in the
                    meantime.
                  </Text>
                  <TouchableOpacity
                    onPress={() => Linking.openSettings()}
                    accessibilityRole="button"
                    accessibilityLabel="Open Settings to enable the microphone"
                    className="rounded-lg py-2.5"
                    style={{ backgroundColor: colors.primary }}
                  >
                    <Text
                      className="text-center font-medium"
                      style={{ color: colors.primaryForeground }}
                    >
                      Open Settings
                    </Text>
                  </TouchableOpacity>
                </View>
              </Animated.View>
            )}

            {/* Connection/Video Errors */}
            {interactionMode === "voice" && error && !isMicPermissionDenied && (
              <Animated.View entering={FadeIn} className="absolute top-24 left-6 right-6 z-10">
                <View className="bg-red-500/90 rounded-xl p-4">
                  <Text className="text-white text-center">{error}</Text>
                </View>
              </Animated.View>
            )}
            {/* Mute and camera appear only after the orb has started a call. */}
            {interactionMode === "voice" && isSessionActive && !areBeatsActive && (
              <View className="absolute bottom-0 left-0 right-0 pb-8 pt-3 z-10">
                <SessionPhotoTray
                  photos={sessionPhotos}
                  disabled={
                    connectionStatus !== "connected" || !isSidecarConnected || isShowingEura
                  }
                  onReshare={(photo) => void handleShowEuraPhoto(photo, false)}
                />
                <View
                  style={{
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: 24,
                  }}
                >
                  <TouchableOpacity
                    onPress={handleOpenVoiceLibrary}
                    disabled={
                      connectionStatus !== "connected" ||
                      !isSidecarConnected ||
                      isShowingEura ||
                      isPickingVoicePhoto
                    }
                    style={{
                      width: 48,
                      height: 48,
                      borderRadius: 24,
                      backgroundColor: withAlpha(colors.foreground, 0.15),
                      alignItems: "center",
                      justifyContent: "center",
                      opacity:
                        connectionStatus === "connected" &&
                        isSidecarConnected &&
                        !isShowingEura &&
                        !isPickingVoicePhoto
                          ? 1
                          : 0.45,
                    }}
                    accessibilityRole="button"
                    accessibilityLabel="Choose a photo for Eura"
                    accessibilityHint="Opens your photo library"
                    accessibilityState={{
                      disabled:
                        connectionStatus !== "connected" ||
                        !isSidecarConnected ||
                        isShowingEura ||
                        isPickingVoicePhoto,
                    }}
                  >
                    <Images color={colors.foreground} size={22} />
                  </TouchableOpacity>
                  <TouchableOpacity
                    onPress={handleToggleAudio}
                    style={{
                      width: 48,
                      height: 48,
                      borderRadius: 24,
                      backgroundColor: isAudioEnabled
                        ? withAlpha(colors.foreground, 0.15)
                        : "rgba(239, 68, 68, 0.25)",
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                    accessibilityRole="button"
                    accessibilityLabel={isAudioEnabled ? "Mute microphone" : "Unmute microphone"}
                  >
                    {isAudioEnabled ? (
                      <Mic color={colors.foreground} size={22} />
                    ) : (
                      <MicOff color="#EF4444" size={22} />
                    )}
                  </TouchableOpacity>
                  {/* Render with the mic immediately so the controls arrive as one unit. The
                      photo still rides the sidecar, so keep the button disabled until both
                      sockets are ready rather than accepting a photo with nowhere to go. */}
                  <TouchableOpacity
                    onPress={handleOpenCamera}
                    disabled={
                      connectionStatus !== "connected" || !isSidecarConnected || isShowingEura
                    }
                    style={{
                      width: 48,
                      height: 48,
                      borderRadius: 24,
                      backgroundColor: withAlpha(colors.foreground, 0.15),
                      alignItems: "center",
                      justifyContent: "center",
                      opacity:
                        connectionStatus === "connected" && isSidecarConnected && !isShowingEura
                          ? 1
                          : 0.45,
                    }}
                    accessibilityRole="button"
                    accessibilityLabel="Show Eura something"
                    accessibilityHint="Opens the camera so you can take a photo for Eura"
                    accessibilityState={{
                      disabled:
                        connectionStatus !== "connected" || !isSidecarConnected || isShowingEura,
                    }}
                  >
                    <CameraIcon color={colors.foreground} size={22} />
                  </TouchableOpacity>
                </View>
              </View>
            )}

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
            onConfirm={(photo) => handleShowEuraPhoto(photo, true)}
            onClose={handleCloseCamera}
            invitedByEura={invitedByEura}
            isAudioEnabled={isAudioEnabled}
            onToggleAudio={handleToggleAudio}
          />
        )}
        {interactionMode === "text" && isChatCameraOpen && (
          <CameraInvocationSheet
            purpose="attachment"
            onConfirm={handleConfirmChatCameraPhoto}
            onClose={() => setIsChatCameraOpen(false)}
          />
        )}
        {interactionMode === "voice" && libraryPhoto && (
          <PhotoReviewSheet
            photo={libraryPhoto}
            onShowEura={(photo) => handleShowEuraPhoto(photo, false)}
            onChooseAnother={() => void handleOpenVoiceLibrary()}
            onClose={() => setLibraryPhoto(null)}
          />
        )}
      </View>
    </View>
  );
}
