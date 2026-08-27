import { AppText as Text } from "../components/ui/AppText";
import React, { useState, useEffect, useRef, useCallback, useMemo } from "react";
import {
  View,
  Pressable,
  ScrollView,
  TouchableOpacity,
  Alert,
  FlatList,
  Platform,
  Keyboard,
  type KeyboardEvent,
  Linking,
} from "react-native";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";
import { HangerLoader } from "../components/ui/HangerLoader";
import { Camera } from "expo-camera";
import { Mic, MicOff, RotateCcw, MessageCircle, Camera as CameraIcon } from "lucide-react-native";
import Animated, { FadeIn, FadeOut, SlideInDown, SlideOutDown } from "react-native-reanimated";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import { useRoute } from "@react-navigation/native";
import * as ImagePicker from "expo-image-picker";
import { MiraOrb } from "../components/MiraOrb";
import { useTheme } from "../theme/ThemeContext";
import { LinearGradient } from "expo-linear-gradient";
import { useSidebar } from "../contexts/SidebarContext";
import { useHumeEVI } from "../hooks/useHumeEVI";
import { useEuraSidecar, type CameraFeedback } from "../hooks/useEuraSidecar";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { trackOutfitDismissed, trackOutfitRegenerated } from "../services/api/tracking.service";
import { CameraInvocationSheet } from "../components/live/CameraInvocationSheet";
import { ConstellationBackdrop } from "../components/ui/ConstellationBackdrop";
import { withAlpha } from "../utils/withAlpha";
import { useConversation } from "../hooks/useConversation";
import { MessageBubble } from "../components/chat/MessageBubble";
import { MessageInput } from "../components/chat/MessageInput";
import { TypingIndicator } from "../components/chat/TypingIndicator";
import type { Message as ChatMessage } from "../services/api/types";
import type { LiveScreenParams } from "../types/navigation";
import { useOnboardingBeats } from "../hooks/useOnboardingBeats";
import { ONBOARDING_KEYS } from "../services/api/config";
import { OnboardingBeats } from "../components/onboarding/OnboardingBeats";
import { FirstSessionStage } from "../components/onboarding/FirstSessionStage";
import { OutfitCarousel } from "../components/live/OutfitCarousel";
import { ShopProductStrip } from "../components/live/ShopProductStrip";
import { ReferenceCard } from "../components/ui/ReferenceCard";
import * as Haptics from "expo-haptics";
import { EURA_AUDIO } from "../assets/euraAudio";

interface Message {
  role: "user" | "mira";
  text: string;
}

/**
 * The turn we inject when the user hands Eura a photo. Hume treats it as a user turn, so it shows
 * in the transcript as the user's line — which is honest, since they did just show her something.
 */
const SHOW_EURA_PROMPT = "Here — take a look at this.";
const FIRST_SESSION_OPENER =
  "Let's get to know your style a little better. What do you usually throw on most days?";
const FIRST_SESSION_OPENER_MS = 4_400;

export function LiveScreen() {
  const { colors, colorScheme } = useTheme();
  const insets = useSafeAreaInsets();
  const sidebarContext = useSidebar();
  const { setActiveScreen } = sidebarContext;
  const [showGreeting, setShowGreeting] = useState(false);

  // Onboarding beats: extract nav params
  const route = useRoute();
  const liveParams = (route.params as LiveScreenParams | undefined) ?? {};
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
    agentAudioLevel,
    isAudioEnabled,
    toggleAudio,
    setMicPaused,
    setAudioOutputSuppressed,
    isMicPermissionDenied,
    isSessionActive,
    connect: connectVoice,
    disconnect: disconnectVoice,
    sendUserInput,
    sendAssistantInput,
    prepareBundledPcmWav,
    playBundledPcmWav,
    chatId,
  } = useHumeEVI();

  // Onboarding Beats 2-5. Mounted HERE, above the overlay, because Beat 5
  // pre-connects Hume and useHumeEVI drops its socket on unmount — a hook in the
  // onboarding stack would throw the handshake away on the way to this screen.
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
  // Starts behind the beats, then remains as their full-screen live handoff.
  // Unlike BEATS_COMPLETED, this flag is created only by the new flow, so an
  // existing onboarded user cannot be swept into a first-session stage.
  const [firstSessionStageActive, setFirstSessionStageActive] = useState(
    !!liveParams.onboardingBeats,
  );
  const firstSessionOpenerSentRef = useRef(false);
  const [firstSessionOpenerState, setFirstSessionOpenerState] = useState<
    "pending" | "playing" | "done"
  >("pending");
  const openerDoneTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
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
        setFirstSessionStageActive(eligible || hasFirstSessionPending);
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

  useEffect(() => {
    const asset = EURA_AUDIO.onboarding.sessionOpenerPcm();
    if (beatsEligible && asset != null) void prepareBundledPcmWav(asset);
  }, [beatsEligible, prepareBundledPcmWav]);

  // Prewarm the connect cue on mount. Decoding it at play time would land the chime
  // after the moment it is meant to mark.
  useEffect(() => {
    const asset = EURA_AUDIO.cues.sessionReadyPcm();
    if (asset != null) void prepareBundledPcmWav(asset);
  }, [prepareBundledPcmWav]);

  const beats = useOnboardingBeats({
    active: beatsEligible,
    setMicPaused,
    connectVoice,
  });
  const areBeatsActive = beatsEligible && !beats.isDone;
  const isOnboardingExperienceActive = areBeatsActive || firstSessionStageActive;
  const isFirstSessionOpenerHoldingMic =
    firstSessionStageActive && !areBeatsActive && firstSessionOpenerState !== "done";
  // Mirror into SidebarContext so the tab bar (outside this screen's bounds —
  // it's a Tab.Navigator sibling, not covered by the beats overlay) can hide
  // itself while beats run. Board first-session-coaching #1 issue 4.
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
    setActiveOutfitIndex,
    isMultiOutfit,
    shopProducts,
    referenceCards,
    dismissReferenceCards,
    dismissShopProducts,
    sendInvocationFrame,
  } = useEuraSidecar(sidecarOptions);

  // The photo is in flight (sending → backend camera read → her turn). The sheet is already gone,
  // so the voice screen has to be the one that says "she's looking at it".
  const [isShowingEura, setIsShowingEura] = useState(false);
  const audioLevel = agentAudioLevel;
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
  const getOrbState = (): "idle" | "listening" | "thinking" | "speaking" => {
    // The connect costs 2-3s now that she no longer pre-connects. The orb carries it: "thinking"
    // is her waking up. An idle orb for three seconds after a tap just reads as a dropped tap.
    if (connectionStatus === "connecting") return "thinking";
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
  // The call, not the socket. A suspended session has no socket but is still a call, and the mute
  // button has to stay on screen — it's the control the user needs to bring her back.
  const hasLiveStarted = isSessionActive || connectionStatus !== "disconnected";
  // Parked to save Hume minutes. She's still in the call; the mic is just cold.
  const isVoiceSuspended = isSessionActive && connectionStatus === "disconnected";
  const displayedOutfit = interactionMode === "voice" ? currentOutfit : null;
  const activeDisplayedOutfit =
    isMultiOutfit && outfitGroups
      ? (outfitGroups[activeOutfitIndex]?.items ?? null)
      : displayedOutfit;
  // Shop cards ride the voice CLM path only (the text door doesn't push over the sidecar), and
  // they share the outfit sheet's slot at the bottom of the screen — so the outfit sheet wins if
  // both are somehow up rather than the two stacking on top of each other.
  const displayedShopProducts =
    interactionMode === "voice" && !activeDisplayedOutfit && !isOutfitLoading ? shopProducts : null;

  // The reference card shares that same bottom slot and loses to BOTH the outfit sheet and the
  // shop strip — it is the lightest of the three and the only one that is decoration rather than
  // the answer itself.
  const displayedReferenceCards =
    interactionMode === "voice" &&
    !activeDisplayedOutfit &&
    !isOutfitLoading &&
    !displayedShopProducts
      ? referenceCards
      : null;

  // Reference cards belong to the turn that produced them. The backend pushes them only on the
  // turns that card, so without this a card from four turns ago sits on screen while she talks
  // about something else — a picture of the wrong thing is worse than no picture. The user
  // starting a new turn is the expiry signal; a fresh card for the new turn simply replaces it.
  const lastClearedTranscript = useRef("");
  useEffect(() => {
    if (userTranscript && userTranscript !== lastClearedTranscript.current) {
      lastClearedTranscript.current = userTranscript;
      dismissReferenceCards();
    }
  }, [userTranscript, dismissReferenceCards]);

  // Build conversation from transcripts
  const conversation: Message[] = [];
  if (userTranscript) conversation.push({ role: "user", text: userTranscript });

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
  if (agentTranscript) conversation.push({ role: "mira", text: agentTranscript });

  // --- Schedule/save state (extracted to hook) ---
  const dismissOutfitCore = useCallback(() => {
    // Track dismiss before clearing state (fire-and-forget)
    const outfitToTrack = activeDisplayedOutfit ?? displayedOutfit;
    if (outfitToTrack && outfitToTrack.length > 0) {
      trackOutfitDismissed(outfitToTrack.map((i) => i.item_id).filter(Boolean));
    }
    dismissOutfit();
  }, [dismissOutfit, activeDisplayedOutfit, displayedOutfit]);

  const dismissDisplayedOutfit = useCallback(() => {
    dismissOutfitCore();
  }, [dismissOutfitCore]);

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
    // The beats hold the mic down through Beats 4-5 while Eura's pre-recorded
    // clips play. Eura IS on screen then, so without this clause the effect
    // would immediately undo that suppression and the mic would listen to her
    // own voice — with AEC treating it as far-end speech.
    setMicPaused(!isEuraOnScreen || areBeatsActive || isFirstSessionOpenerHoldingMic);
  }, [isEuraOnScreen, areBeatsActive, isFirstSessionOpenerHoldingMic, setMicPaused]);

  // The beats own the speaker for exactly as long as their overlay is up. Hume's
  // automatic greeting stays suppressed; once this releases, the private opener
  // turn below delivers Q1 through Hume's reliable native live-audio path.
  useEffect(() => {
    setAudioOutputSuppressed(areBeatsActive);
  }, [areBeatsActive, setAudioOutputSuppressed]);

  useEffect(() => {
    if (areBeatsActive) {
      firstSessionOpenerSentRef.current = false;
      setFirstSessionOpenerState("pending");
      return;
    }
    if (
      !firstSessionStageActive ||
      connectionStatus !== "connected" ||
      !chatId ||
      firstSessionOpenerSentRef.current
    ) {
      return;
    }

    firstSessionOpenerSentRef.current = true;
    setFirstSessionOpenerState("playing");
    void (async () => {
      const asset = EURA_AUDIO.onboarding.sessionOpenerPcm();
      const recorded = asset != null && (await playBundledPcmWav(asset));
      // assistant_input cannot be sent while Hume is still closing its automatic
      // greeting turn. Native recorded playback has no such restriction and can
      // begin immediately; only its emergency fallback waits for listening.
      const liveFallback =
        recorded || agentState !== "listening" ? false : sendAssistantInput(FIRST_SESSION_OPENER);
      if (!recorded && !liveFallback) {
        firstSessionOpenerSentRef.current = false;
        setFirstSessionOpenerState("pending");
        return;
      }
      console.log(
        `[onboarding] first_session_opener_sent=true source=${recorded ? "recorded_native" : "hume_fallback"}`,
      );
      if (openerDoneTimerRef.current) clearTimeout(openerDoneTimerRef.current);
      openerDoneTimerRef.current = setTimeout(() => {
        openerDoneTimerRef.current = null;
        setFirstSessionOpenerState("done");
        console.log("[onboarding] first_session_mic_released=true");
      }, FIRST_SESSION_OPENER_MS);
    })();
  }, [
    areBeatsActive,
    firstSessionStageActive,
    connectionStatus,
    chatId,
    agentState,
    sendAssistantInput,
    playBundledPcmWav,
  ]);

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
    // Wrapped in try/catch, not just .catch(). If the native module is missing from
    // the running binary, impactAsync throws SYNCHRONOUSLY — there is no promise to
    // attach a rejection handler to, and the throw would take the rest of this
    // effect (the chime) down with it.
    try {
      void Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium)?.catch(() => {});
    } catch {
      // No haptics engine on this build or device. The chime still carries the signal.
    }
    // The CHIME is skipped during onboarding and the first session, which play their
    // own authored spoken opener — two sounds on one beat. The HAPTIC above is not
    // skipped: it is silent, so it cannot collide, and a first-time user is exactly
    // who most needs telling that the microphone is live.
    if (areBeatsActive || firstSessionStageActive) return;
    const asset = EURA_AUDIO.cues.sessionReadyPcm();
    // Native enqueue, not expo-audio — expo-audio is released before Hume takes the
    // audio graph, so it cannot play anything while a session is live.
    if (asset != null) void playBundledPcmWav(asset);
  }, [connectionStatus, chatId, areBeatsActive, firstSessionStageActive, playBundledPcmWav]);

  useEffect(
    () => () => {
      if (openerDoneTimerRef.current) clearTimeout(openerDoneTimerRef.current);
    },
    [],
  );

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
      if (firstSessionStageActive) {
        // The user's hang-up is the intentionally simple first-session boundary.
        // Reveal Home immediately; persistence only decides whether a killed app
        // needs to restore the stage on its next launch.
        setFirstSessionStageActive(false);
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
      } catch {}
      setShowGreeting(false);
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

  const renderChatMessage = useCallback(
    ({ item }: { item: ChatMessage }) => {
      return (
        <MessageBubble
          message={item}
          onSuggestionPress={handleSuggestionPress}
          onActionPress={handleActionPress}
        />
      );
    },
    [handleSuggestionPress, handleActionPress],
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
            {interactionMode === "voice" && <ConstellationBackdrop variant="live" />}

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
                  }}
                >
                  <TouchableOpacity
                    onPress={switchToVoiceMode}
                    style={{
                      paddingHorizontal: 12,
                      paddingVertical: 8,
                      borderRadius: 18,
                      backgroundColor:
                        interactionMode === "voice"
                          ? withAlpha(colors.primary, 0.3)
                          : "transparent",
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
                      paddingHorizontal: 12,
                      paddingVertical: 8,
                      borderRadius: 18,
                      backgroundColor:
                        interactionMode === "text" ? withAlpha(colors.primary, 0.3) : "transparent",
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
              <View style={{ flex: 1, backgroundColor: colors.background }}>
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
                    onAttach={handleChatAttach}
                    attachment={chatAttachment}
                    onRemoveAttachment={() => setChatAttachment(null)}
                    isSending={isChatSending}
                    /*
                      The tab bar normally supplies the home-indicator clearance, but
                      RootNavigator hides it whenever the onboarding experience is
                      active. With a hardcoded 0 the input row sat flush on the
                      indicator during the beats and the first session stage.
                    */
                    bottomInset={isOnboardingExperienceActive ? insets.bottom : 0}
                    onFocusInput={() => scrollChatToBottom(false)}
                  />
                </View>
              </View>
            )}

            {/* ===== VOICE MODE UI ===== */}
            {/* Onboarding Beats 2-5 — full-bleed above everything. Unmounts
                after the opener, leaving the connected socket inside the
                dedicated first-session stage. */}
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

            {/* The pre-recorded opener and live conversation share the same orb
                stage. Home is revealed only when the user intentionally ends
                this first call; the Hume and sidecar hooks never remount. */}
            {firstSessionStageActive && !areBeatsActive && (
              <FirstSessionStage
                connectionStatus={connectionStatus}
                agentState={agentState}
                agentTranscript={agentTranscript}
                audioLevel={audioLevel}
                isSessionActive={isSessionActive}
                isAudioEnabled={isAudioEnabled}
                isSidecarConnected={isSidecarConnected}
                isMicPermissionDenied={isMicPermissionDenied}
                error={error}
                isShowingEura={isShowingEura}
                openerState={firstSessionOpenerState}
                openerText={FIRST_SESSION_OPENER}
                onOrbPress={handleConnect}
                onToggleAudio={toggleAudio}
                onOpenCamera={handleOpenCamera}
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
                            await AsyncStorage.setItem(ONBOARDING_KEYS.GREETING_SEEN, "true");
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
            {/* Bottom Controls — voice mode only */}
            {interactionMode === "voice" && (
              <View className="absolute bottom-0 left-0 right-0 pb-12 pt-24 z-10">
                {colorScheme === "dark" && (
                  <LinearGradient
                    colors={["transparent", "rgba(13, 13, 15, 0.84)"]}
                    style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0 }}
                  />
                )}
                {connectionStatus === "connecting" && (
                  <View className="items-center mb-4">
                    <HangerLoader size={20} color={colors.primary} />
                    <Text style={{ color: colors.mutedForeground, marginTop: 8 }}>
                      Connecting to Eura...
                    </Text>
                  </View>
                )}
                {connectionStatus === "disconnected" && !isSessionActive && !showGreeting && (
                  <Text
                    style={{
                      color: colors.mutedForeground,
                      textAlign: "center",
                      marginBottom: 24,
                      paddingHorizontal: 24,
                    }}
                  >
                    Tap the orb to connect with Eura
                  </Text>
                )}
                {/* Parked, not hung up. Says what's true — she isn't listening — and what brings
                    her back, without implying the conversation is gone. It isn't.
                    Gated on the MUTE specifically: that's the only suspended state the user has to
                    act on. Suspended-because-away resumes itself the moment they're back, and
                    would otherwise flash this copy for a frame on the way in. */}
                {isVoiceSuspended && !isAudioEnabled && !showGreeting && (
                  <Text
                    style={{
                      color: colors.mutedForeground,
                      opacity: 0.7,
                      textAlign: "center",
                      marginBottom: 24,
                      paddingHorizontal: 24,
                    }}
                  >
                    Mic off — unmute and she picks up where you left off
                  </Text>
                )}
                {isShowingEura && (
                  <Animated.View entering={FadeIn} exiting={FadeOut} className="items-center mb-4">
                    <View
                      className="flex-row items-center gap-2 px-4 py-2 rounded-full"
                      style={{ backgroundColor: withAlpha(colors.primary, 0.25) }}
                    >
                      <HangerLoader size={20} color={colors.primary} />
                      <Text style={{ color: colors.foreground, fontSize: 14 }}>
                        Eura's looking...
                      </Text>
                    </View>
                  </Animated.View>
                )}
                {connectionStatus === "connected" && !isShowingEura && (
                  <Text
                    style={{
                      color: colors.mutedForeground,
                      opacity: 0.7,
                      textAlign: "center",
                      marginBottom: 16,
                      paddingHorizontal: 24,
                    }}
                  >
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
                        backgroundColor: withAlpha(colors.foreground, 0.15),
                        alignItems: "center",
                        justifyContent: "center",
                      }}
                      accessibilityRole="button"
                      accessibilityLabel="Show Eura something"
                      accessibilityHint="Opens the camera so you can take a photo for Eura"
                    >
                      <CameraIcon color={colors.foreground} size={22} />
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
              onDismiss={dismissDisplayedOutfit}
              onRetryGeneration={() => {
                // Track regeneration as implicit rejection of current outfit
                const outfitToTrack = activeDisplayedOutfit ?? displayedOutfit;
                if (outfitToTrack && outfitToTrack.length > 0) {
                  trackOutfitRegenerated(outfitToTrack.map((i) => i.item_id).filter(Boolean));
                }
                sendChatMessage("Generate another outfit");
              }}
            />

            {/* Shop picks from a shop turn — on screen while she names them. Renders nothing
                when there are none, which is also what commerce-off looks like. */}
            <ShopProductStrip products={displayedShopProducts} onDismiss={dismissShopProducts} />

            {/* The pieces she just NAMED — a light strip along the bottom, out of the orb's way.
                Renders nothing when there are none, which is also what the flag off looks like. */}
            {displayedReferenceCards && displayedReferenceCards.length > 0 && (
              <Animated.View
                entering={SlideInDown.duration(400)}
                exiting={SlideOutDown.duration(300)}
                style={{ position: "absolute", bottom: 24, left: 0, right: 0, zIndex: 25 }}
              >
                <ScrollView
                  horizontal
                  showsHorizontalScrollIndicator={false}
                  contentContainerStyle={{ paddingHorizontal: 20, gap: 10 }}
                >
                  {displayedReferenceCards.map((card, index) => (
                    // Backend order is head-to-toe with alternatives adjacent — render as given.
                    <ReferenceCard
                      key={`${card.image_url || card.item_name}-${index}`}
                      card={card}
                    />
                  ))}
                </ScrollView>
              </Animated.View>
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
