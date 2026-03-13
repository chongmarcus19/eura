import React, { useState, useEffect, useRef, useCallback } from 'react';
import { View, Text, Pressable, ScrollView, TouchableOpacity, ActivityIndicator, StyleSheet, Alert, Animated as RNAnimated, FlatList, KeyboardAvoidingView, Platform, Keyboard, useWindowDimensions } from 'react-native';
import { Image } from 'expo-image';
import { SafeAreaView, useSafeAreaInsets } from 'react-native-safe-area-context';
import { Camera, CameraView } from 'expo-camera';
import { Track } from 'livekit-client';
import { Menu, Mic, MicOff, Video, VideoOff, X, Phone, SwitchCamera, RotateCcw, Calendar, MessageCircle, ImagePlus, Aperture } from 'lucide-react-native';
import Animated, { FadeIn, FadeOut, SlideInDown, SlideOutDown, runOnJS } from 'react-native-reanimated';
import { GestureDetector, Gesture } from 'react-native-gesture-handler';
import { useRoute } from '@react-navigation/native';
import { format } from 'date-fns';
import { FeatureFlags } from '../config/featureFlags';
import * as ImagePicker from 'expo-image-picker';
import { MiraOrb } from '../components/MiraOrb';
import { CalendarGrid } from '../components/CalendarGrid';
import { Button } from '../components/ui/Button';
import { useTheme } from '../theme/ThemeContext';
import { LinearGradient } from 'expo-linear-gradient';
import { useSidebar } from '../navigation/RootNavigator';
import { useLiveKit, ConnectionStatus, AgentState, OutfitItem, OutfitGroup } from '../hooks/useLiveKit';
import { VideoView } from '@livekit/react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { outfitService } from '../services/api/outfit.service';
import { useAddMode } from '../hooks/useAddMode';
import { PhotoFilmstrip } from '../components/PhotoFilmstrip';
import { AddModePill } from '../components/AddModePill';
import { withAlpha } from '../utils/withAlpha';
import { useConversation } from '../hooks/useConversation';
import { MessageBubble } from '../components/chat/MessageBubble';
import { MessageInput } from '../components/chat/MessageInput';
import { TypingIndicator } from '../components/chat/TypingIndicator';
import type { Message as ChatMessage, MessageAttachment } from '../services/api/types';
import type { BridgeParams } from '../types/navigation';
import { DailySnapPill } from '../components/DailySnapPrompt';
import { DailySnapScreen } from './DailySnapScreen';
import { usePostOnboardingBridge } from '../hooks/usePostOnboardingBridge';
import { BridgeStyleRead } from '../components/BridgeStyleRead';
import { BridgeOutfitCard } from '../components/BridgeOutfitCard';
import { BridgeHandoff } from '../components/BridgeHandoff';
import { BridgeItemComment } from '../components/BridgeItemComment';
import { BridgeOutcomePrompt } from '../components/BridgeOutcomePrompt';
import { BridgeCollage } from '../components/BridgeCollage';

interface Message {
  role: 'user' | 'mira';
  text: string;
}

export function LiveScreen() {
  const { colors, colorScheme } = useTheme();
  const { width: screenWidth } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const sidebarContext = useSidebar();
  const { setSidebarVisible, setActiveScreen } = sidebarContext;
  const [showGreeting, setShowGreeting] = useState(false);

  // Bridge: extract nav params
  const route = useRoute();
  console.log('[LiveScreen] route.params:', JSON.stringify(route.params));
  const bridgeParams = (route.params as BridgeParams | undefined) ?? {};
  const [hasPermission, setHasPermission] = useState<boolean | null>(null);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [cameraZoom, setCameraZoom] = useState(0);
  const zoomBaseRef = useRef(0);
  const [dailySnapVisible, setDailySnapVisible] = useState(false);
  const [dailySnapCanSnap, setDailySnapCanSnap] = useState(false);
  const [dailySnapStreak, setDailySnapStreak] = useState(0);
  const [isVisualizingOutfit, setIsVisualizingOutfit] = useState(false);
  const [isSavingOutfit, setIsSavingOutfit] = useState(false);
  const [visualizedImage, setVisualizedImage] = useState<string | null>(null);

  // Post-save scheduling state (idle → saved → scheduled)
  const [saveState, setSaveState] = useState<'idle' | 'saved' | 'scheduled'>('idle');
  const [savedOutfitId, setSavedOutfitId] = useState<string | null>(null);
  const [showDatePicker, setShowDatePicker] = useState(false);
  const [scheduledDate, setScheduledDate] = useState<string | null>(null);
  const [scheduleEntryId, setScheduleEntryId] = useState<string | null>(null);
  const [datePickerMonth, setDatePickerMonth] = useState<Date>(new Date());
  const [isScheduling, setIsScheduling] = useState(false);
  const autoDismissTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [outcomeRecorded, setOutcomeRecorded] = useState<string | null>(null);

  // Per-outfit save state for multi-outfit mode
  const [perOutfitState, setPerOutfitState] = useState<Map<number, {
    saveState: 'idle' | 'saved' | 'scheduled';
    savedOutfitId: string | null;
    visualizedImage: string | null;
    scheduledDate: string | null;
    scheduleEntryId: string | null;
    outcomeRecorded: string | null;
  }>>(new Map());

  // Interaction mode: voice (camera + LiveKit) or text (chat)
  const [interactionMode, setInteractionMode] = useState<'voice' | 'text'>('voice');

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
  const [chatInputText, setChatInputText] = useState('');
  const [chatAttachment, setChatAttachment] = useState<{ uri: string; base64: string } | null>(null);
  const chatListRef = useRef<FlatList>(null);
  const hasStartedConversation = useRef(false);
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

  // Bridge overlay is active for style_read, outfit display, and handoff phases.
  // 'adding' dismisses the overlay so the real LiveScreen camera/add mode is usable.
  const isBridgeActive = !['inactive', 'complete', 'dormant', 'loading', 'adding'].includes(bridge.phase);
  // Bridge in progress — true for ALL bridge phases except inactive/complete.
  // Used to suppress greeting, daily snap, etc. even during 'adding' phase.
  const isBridgeInProgress = !['inactive', 'complete'].includes(bridge.phase);

  // Add Mode — wire bridge onItemsAdded callback
  const addMode = useAddMode({ onItemsAdded: bridge.onItemsAdded });
  const cameraRef = useRef<CameraView>(null);
  const flashOpacity = useRef(new RNAnimated.Value(0)).current;
  const isCapturingRef = useRef(false);
  const wasVoiceLiveVisibleRef = useRef(false);
  // Camera facing derived from LiveKit's isFrontCamera (single source of truth)

  // Feature flag: disable VideoView if it causes issues
  const USE_LIVEKIT_VIDEO = FeatureFlags.USE_LIVEKIT_VIDEO;

  // LiveKit integration
  const {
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
    dismissOutfit,
    outfitGroups,
    activeOutfitIndex,
    setActiveOutfitIndex,
    isMultiOutfit,
    fitPreferencePrompt,
    dismissFitPreference,
  } = useLiveKit();

  // Map agent state to orb state
  const getOrbState = (): 'idle' | 'listening' | 'thinking' => {
    switch (agentState) {
      case 'listening':
        return 'listening';
      case 'thinking':
        return 'thinking';
      case 'speaking':
        return 'idle'; // Orb pulses during speaking
      default:
        return 'idle';
    }
  };
  const hasLiveStarted = connectionStatus !== 'disconnected';

  // Build conversation from transcripts
  const conversation: Message[] = [];
  if (userTranscript) {
    conversation.push({ role: 'user', text: userTranscript });
  }

  const VoiceWaveIcon = ({ color = '#F7F6F3' }: { color?: string }) => (
    <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 2 }}>
      <View style={{ width: 3, height: 8, borderRadius: 2, backgroundColor: color, opacity: 0.8 }} />
      <View style={{ width: 3, height: 14, borderRadius: 2, backgroundColor: color }} />
      <View style={{ width: 3, height: 10, borderRadius: 2, backgroundColor: color, opacity: 0.9 }} />
      <View style={{ width: 3, height: 6, borderRadius: 2, backgroundColor: color, opacity: 0.7 }} />
    </View>
  );
  if (agentTranscript) {
    conversation.push({ role: 'mira', text: agentTranscript });
  }
  const displayedOutfit = interactionMode === 'voice' ? currentOutfit : textModeOutfit;

  // For multi-outfit: items from the active outfit page; for single: displayedOutfit as-is
  const activeDisplayedOutfit = isMultiOutfit && outfitGroups
    ? outfitGroups[activeOutfitIndex]?.items ?? null
    : displayedOutfit;

  // Per-outfit state helpers for multi-outfit mode
  const activePerOutfitState = isMultiOutfit
    ? perOutfitState.get(activeOutfitIndex) ?? { saveState: 'idle' as const, savedOutfitId: null, visualizedImage: null, scheduledDate: null, scheduleEntryId: null, outcomeRecorded: null }
    : null;

  // The effective save state: per-outfit if multi, shared if single
  const effectiveSaveState = isMultiOutfit ? (activePerOutfitState?.saveState ?? 'idle') : saveState;
  const effectiveSavedOutfitId = isMultiOutfit ? (activePerOutfitState?.savedOutfitId ?? null) : savedOutfitId;
  const effectiveVisualizedImage = isMultiOutfit ? (activePerOutfitState?.visualizedImage ?? null) : visualizedImage;
  const effectiveScheduledDate = isMultiOutfit ? (activePerOutfitState?.scheduledDate ?? null) : scheduledDate;
  const effectiveOutcomeRecorded = isMultiOutfit ? (activePerOutfitState?.outcomeRecorded ?? null) : outcomeRecorded;

  const updatePerOutfitState = useCallback((index: number, update: Partial<{ saveState: 'idle' | 'saved' | 'scheduled'; savedOutfitId: string | null; visualizedImage: string | null; scheduledDate: string | null; scheduleEntryId: string | null; outcomeRecorded: string | null }>) => {
    setPerOutfitState(prev => {
      const next = new Map(prev);
      const current = next.get(index) ?? { saveState: 'idle' as const, savedOutfitId: null, visualizedImage: null, scheduledDate: null, scheduleEntryId: null, outcomeRecorded: null };
      next.set(index, { ...current, ...update });
      return next;
    });
  }, []);

  useEffect(() => {
    setActiveScreen('Live');
    
    // Check if user has seen greeting before (skip if bridge is active)
    if (!bridgeParams.fromOnboarding) {
      (async () => {
        try {
          const hasSeenGreeting = await AsyncStorage.getItem('hasSeenMiraGreeting');
          if (!hasSeenGreeting) {
            setShowGreeting(true);
          }
        } catch (error) {
          console.error('Error loading greeting status:', error);
        }
      })();
    }
    
    // Request camera permissions
    (async () => {
      const { status } = await Camera.requestCameraPermissionsAsync();
      setHasPermission(status === 'granted');
    })();
  }, []);

  // Manage camera state based on active screen
  useEffect(() => {
    const manageCameraState = async () => {
      // Only manage camera if we're connected to LiveKit
      if (connectionStatus !== 'connected' || !room?.localParticipant) {
        wasVoiceLiveVisibleRef.current = false;
        return;
      }

      const isOnLiveScreen = sidebarContext.activeScreen === 'Live';
      const shouldHaveCamera = isOnLiveScreen && interactionMode === 'voice';
      const wasVisible = wasVoiceLiveVisibleRef.current;

      // Only sync when visibility context changes (screen/mode), not on every video toggle.
      if (!wasVisible && shouldHaveCamera && isVideoEnabled) {
        await room.localParticipant.setCameraEnabled(true);
      } else if (wasVisible && !shouldHaveCamera && isVideoEnabled) {
        await room.localParticipant.setCameraEnabled(false);
      }

      wasVoiceLiveVisibleRef.current = shouldHaveCamera;
    };

    manageCameraState();
  }, [sidebarContext.activeScreen, interactionMode, connectionStatus, room, isVideoEnabled]);

  // Keep ref synchronized if user disables video while visible, so the next visibility
  // transition can correctly restore behavior.
  useEffect(() => {
    const isOnLiveScreen = sidebarContext.activeScreen === 'Live';
    const shouldHaveCamera = isOnLiveScreen && interactionMode === 'voice' && isVideoEnabled;
    wasVoiceLiveVisibleRef.current = shouldHaveCamera;
  }, [sidebarContext.activeScreen, interactionMode, isVideoEnabled]);

  const handleConnect = async () => {
    if (connectionStatus === 'connected') {
      await disconnect();
    } else {
      await connect();
      // Save that user has seen greeting
      try {
        await AsyncStorage.setItem('hasSeenMiraGreeting', 'true');
      } catch (error) {
        console.error('Error saving greeting status:', error);
      }
      setShowGreeting(false);
    }
  };

  const handleVisualizeOutfit = async () => {
    const items = activeDisplayedOutfit;
    if (!items || items.length === 0) return;

    setIsVisualizingOutfit(true);
    try {
      const itemIds = items.map(item => item.item_id);
      const result = await outfitService.visualizeOutfit({ itemIds });

      if (result.success && result.image) {
        if (isMultiOutfit) {
          updatePerOutfitState(activeOutfitIndex, { visualizedImage: result.image });
        } else {
          setVisualizedImage(result.image);
        }
      } else {
        Alert.alert('Error', result.error || 'Failed to visualize outfit');
      }
    } catch (error: any) {
      console.error('Error visualizing outfit:', error);
      Alert.alert('Error', error.message || 'Failed to visualize outfit');
    } finally {
      setIsVisualizingOutfit(false);
    }
  };

  const resetSaveState = useCallback(() => {
    if (autoDismissTimer.current) {
      clearTimeout(autoDismissTimer.current);
      autoDismissTimer.current = null;
    }
    setSaveState('idle');
    setSavedOutfitId(null);
    setScheduledDate(null);
    setScheduleEntryId(null);
    setShowDatePicker(false);
    setDatePickerMonth(new Date());
    setIsScheduling(false);
    setOutcomeRecorded(null);
  }, []);

  const dismissDisplayedOutfit = useCallback(() => {
    dismissOutfit();
    setTextModeOutfit(null);
    setVisualizedImage(null);
    setPerOutfitState(new Map());
    resetSaveState();
  }, [dismissOutfit, resetSaveState]);

  // Clean up auto-dismiss timer on unmount
  useEffect(() => {
    return () => {
      if (autoDismissTimer.current) {
        clearTimeout(autoDismissTimer.current);
      }
    };
  }, []);

  const handleSaveOutfit = async () => {
    const items = activeDisplayedOutfit;
    if (!items || items.length === 0) return;

    setIsSavingOutfit(true);
    try {
      const itemIds = items.map(item => item.item_id);
      const outfit = await outfitService.createOutfit({
        name: `Eura's ${items[0]?.display_name || 'Outfit'}`,
        itemIds: itemIds,
      });
      if (isMultiOutfit) {
        updatePerOutfitState(activeOutfitIndex, { saveState: 'saved', savedOutfitId: outfit.id });
      } else {
        setSavedOutfitId(outfit.id);
        setSaveState('saved');
      }
    } catch (error: any) {
      console.error('Error saving outfit:', error);
      Alert.alert('Error', 'Failed to save outfit');
    } finally {
      setIsSavingOutfit(false);
    }
  };

  const handleScheduleToday = async () => {
    const outfitId = isMultiOutfit ? effectiveSavedOutfitId : savedOutfitId;
    if (!outfitId || isScheduling) return;
    setIsScheduling(true);
    const today = format(new Date(), 'yyyy-MM-dd');
    try {
      const scheduled = await outfitService.scheduleOutfit(outfitId, today);
      if (isMultiOutfit) {
        updatePerOutfitState(activeOutfitIndex, { saveState: 'scheduled', scheduledDate: today, scheduleEntryId: scheduled.id });
      } else {
        setScheduledDate(today);
        setScheduleEntryId(scheduled.id);
        setSaveState('scheduled');
        autoDismissTimer.current = setTimeout(() => {
          dismissDisplayedOutfit();
        }, 5000);
      }
    } catch (err: any) {
      if (err?.statusCode === 409) {
        Alert.alert('Already Scheduled', 'This outfit is already scheduled for today.');
      } else {
        Alert.alert('Error', 'Failed to schedule outfit');
      }
    } finally {
      setIsScheduling(false);
    }
  };

  const handleScheduleDate = async (date: Date) => {
    const outfitId = isMultiOutfit ? effectiveSavedOutfitId : savedOutfitId;
    if (!outfitId || isScheduling) return;
    setIsScheduling(true);
    const dateKey = format(date, 'yyyy-MM-dd');
    const previousEntryId = isMultiOutfit ? (activePerOutfitState?.scheduleEntryId ?? null) : scheduleEntryId;
    try {
      const scheduled = await outfitService.scheduleOutfit(outfitId, dateKey);
      if (isMultiOutfit) {
        updatePerOutfitState(activeOutfitIndex, { saveState: 'scheduled', scheduledDate: dateKey, scheduleEntryId: scheduled.id });
      } else {
        setScheduledDate(dateKey);
        setScheduleEntryId(scheduled.id);
        setSaveState('scheduled');
        autoDismissTimer.current = setTimeout(() => {
          dismissDisplayedOutfit();
        }, 5000);
      }
      setShowDatePicker(false);
      if (previousEntryId) {
        outfitService.removeScheduledOutfit(previousEntryId).catch(() => {});
      }
    } catch (err: any) {
      if (err?.statusCode === 409) {
        Alert.alert('Already Scheduled', 'This outfit is already scheduled for this date.');
      } else {
        Alert.alert('Error', 'Failed to schedule outfit');
      }
    } finally {
      setIsScheduling(false);
    }
  };

  const handleOutcome = async (outcome: 'wore' | 'tweaked' | 'rejected') => {
    const outfitId = isMultiOutfit ? effectiveSavedOutfitId : savedOutfitId;
    const alreadyRecorded = isMultiOutfit ? effectiveOutcomeRecorded : outcomeRecorded;
    if (!outfitId || alreadyRecorded) return;
    try {
      await outfitService.recordOutcome(outfitId, outcome);
      if (isMultiOutfit) {
        updatePerOutfitState(activeOutfitIndex, { outcomeRecorded: outcome });
      } else {
        setOutcomeRecorded(outcome);
      }
    } catch (e) {
      console.error('Outcome logging failed:', e);
      Alert.alert('Couldn\u2019t save', 'Tap again to retry.');
    }
  };

  // Handle instant capture with flash effect (FaceTime-style)
  const handleCapture = useCallback(async () => {
    if (!addMode.canCapture || !cameraRef.current || isCapturingRef.current) return;
    isCapturingRef.current = true;
    let needsResume = false;

    try {
      // Flash in (covers everything before any camera swap)
      await new Promise<void>((resolve) => {
        RNAnimated.timing(flashOpacity, {
          toValue: 0.8,
          duration: 75,
          useNativeDriver: true,
        }).start(() => resolve());
      });

      // If connected to LiveKit, pause video to release camera for CameraView
      if (connectionStatus === 'connected' && room?.localParticipant) {
        await room.localParticipant.setCameraEnabled(false);
        needsResume = true;
        // Wait for CameraView to acquire the camera hardware
        await new Promise((resolve) => setTimeout(resolve, 200));
      }

      // Capture photo from CameraView
      const result = await cameraRef.current!.takePictureAsync({ quality: 0.85 });

      // Resume LiveKit video track
      if (needsResume && room?.localParticipant) {
        await room.localParticipant.setCameraEnabled(true);
      }

      if (result) {
        addMode.addPhoto(result.uri);
      }
    } catch (err) {
      console.error('Capture failed:', err);
      // Resume LiveKit only if we paused it
      if (needsResume && room?.localParticipant) {
        room.localParticipant.setCameraEnabled(true).catch(() => {});
      }
    } finally {
      // Flash out, then unlock capture
      RNAnimated.timing(flashOpacity, {
        toValue: 0,
        duration: 200,
        useNativeDriver: true,
      }).start(() => {
        isCapturingRef.current = false;
      });
    }
  }, [addMode.canCapture, connectionStatus, room, flashOpacity]);

  // Handle committing photos for background processing
  const handleCommitPhotos = useCallback(() => {
    addMode.commitPhotos();
  }, [addMode.commitPhotos]);

  // Handle "Show Eura" — send photos to conversation, switch to text mode
  const handleShowEura = useCallback(async () => {
    const { photos: photosData, skipped } = await addMode.getPhotosBase64();
    if (photosData.length === 0) {
      if (skipped > 0) {
        setChatError(`${skipped} photo${skipped > 1 ? 's' : ''} couldn't be attached (too large or unreadable)`);
      }
      return;
    }

    if (skipped > 0) {
      setChatError(`${skipped} photo${skipped > 1 ? 's' : ''} skipped (too large or unreadable)`);
    }

    // Ensure we're in text mode with an active conversation
    if (interactionMode !== 'text') {
      setInteractionMode('text');
      // Disable camera
      if (connectionStatus === 'connected' && room?.localParticipant && isVideoEnabled) {
        await room.localParticipant.setCameraEnabled(false);
      }
    }
    if (!hasStartedConversation.current) {
      try {
        await startNewConversation();
        hasStartedConversation.current = true;
      } catch (err) {
        // Leave hasStartedConversation.current = false so retry is possible
        throw err;
      }
    }

    // Send all photos in a single message
    const attachments = photosData.map(photo => ({ type: 'image' as const, data: photo.base64 }));
    await sendChatMessage(
      photosData.length === 1 ? 'What do you think of this?' : `What do you think of these ${photosData.length} items?`,
      attachments,
    );
  }, [addMode.getPhotosBase64, interactionMode, connectionStatus, room, isVideoEnabled, startNewConversation, sendChatMessage, setChatError]);

  // --- Mode switching ---
  const switchToTextMode = useCallback(async () => {
    setInteractionMode('text');
    // Disable camera when entering text mode
    if (connectionStatus === 'connected' && room?.localParticipant && isVideoEnabled) {
      await room.localParticipant.setCameraEnabled(false);
    }
    // Start conversation on first switch
    if (!hasStartedConversation.current) {
      try {
        await startNewConversation();
        hasStartedConversation.current = true;
      } catch (err) {
        throw err;
      }
    }
  }, [connectionStatus, room, isVideoEnabled, startNewConversation]);

  const switchToVoiceMode = useCallback(async () => {
    setInteractionMode('voice');
    // Re-enable camera
    if (connectionStatus === 'connected' && room?.localParticipant) {
      setTimeout(() => room.localParticipant.setCameraEnabled(true), 100);
    }
  }, [connectionStatus, room]);

  // Swipe left/right to switch between voice and text mode
  const modeSwipeGesture = Gesture.Pan()
    .activeOffsetX([-40, 40])
    .failOffsetY([-20, 20])
    .onEnd((event) => {
      if (event.translationX < -80 && Math.abs(event.translationX) > Math.abs(event.translationY) * 2) {
        runOnJS(switchToTextMode)();
      } else if (event.translationX > 80 && Math.abs(event.translationX) > Math.abs(event.translationY) * 2) {
        runOnJS(switchToVoiceMode)();
      }
    });

  // --- Text mode chat handlers ---
  const handleChatSend = useCallback(async () => {
    const text = chatInputText.trim();
    if (!text && !chatAttachment) return;

    const attachments = chatAttachment
      ? [{ type: 'image' as const, data: chatAttachment.base64 }]
      : undefined;

    setChatInputText('');
    setChatAttachment(null);
    await sendChatMessage(text || 'What do you think of this?', attachments);
  }, [chatInputText, chatAttachment, sendChatMessage]);

  // Gallery picker for voice mode — adds to filmstrip
  const handlePickFromGallery = useCallback(async () => {
    if (!addMode.canCapture) return;
    try {
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        quality: 0.8,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset?.uri) return;
      addMode.addPhoto(asset.uri);
    } catch {
      setChatError('Could not open photo library — check permissions');
    }
  }, [addMode.canCapture, addMode.addPhoto, setChatError]);

  // Gallery picker for text mode — attaches to message (ChatGPT-style)
  const handleChatAttach = useCallback(async () => {
    try {
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        base64: true,
        quality: 0.8,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset?.base64) {
        setChatError('Selected image could not be processed. Try another photo.');
        return;
      }
      setChatAttachment({ uri: asset.uri, base64: asset.base64 });
    } catch {
      setChatError('Could not open photo library — check permissions');
    }
  }, [setChatError]);

  const handleSuggestionPress = useCallback(async (label: string) => {
    if (isChatSending) return;
    await sendChatMessage(label);
  }, [sendChatMessage, isChatSending]);

  const handleActionPress = useCallback(async (action: { type: string; label: string; payload: any }) => {
    if (isChatSending) return;
    // Skip actions handled inline or with no meaningful handler
    if (action.type === 'outfit_preview' || action.type === 'show_outfit') return;
    await sendChatMessage(action.label);
  }, [sendChatMessage, isChatSending]);

  const handleOutfitAction = useCallback(async (action: 'save' | 'visualize', items: any[]) => {
    if (!items || items.length === 0) return;
    if (action === 'save') {
      setIsSavingOutfit(true);
      try {
        const itemIds = items.map((item: any) => item.item_id);
        const outfit = await outfitService.createOutfit({
          name: `Eura's ${items[0]?.display_name || 'Outfit'}`,
          itemIds,
        });
        setSavedOutfitId(outfit.id);
        setSaveState('saved');
      } catch (error: any) {
        Alert.alert('Error', 'Failed to save outfit');
      } finally {
        setIsSavingOutfit(false);
      }
    } else if (action === 'visualize') {
      setIsVisualizingOutfit(true);
      try {
        const itemIds = items.map((item: any) => item.item_id);
        const result = await outfitService.visualizeOutfit({ itemIds });
        if (result.success && result.image) {
          setVisualizedImage(result.image);
          // Show bottom sheet with the visualized image
          setTextModeOutfit(items as OutfitItem[]);
        } else {
          Alert.alert('Error', result.error || 'Failed to visualize outfit');
        }
      } catch (error: any) {
        Alert.alert('Error', error.message || 'Failed to visualize outfit');
      } finally {
        setIsVisualizingOutfit(false);
      }
    }
  }, []);

  const renderChatMessage = useCallback(({ item }: { item: ChatMessage }) => (
    <MessageBubble
      message={item}
      onSuggestionPress={handleSuggestionPress}
      onActionPress={handleActionPress}
      onOutfitAction={handleOutfitAction}
      outfitSaveState={saveState === 'idle' ? (isSavingOutfit ? 'saving' : 'idle') : saveState === 'saved' || saveState === 'scheduled' ? 'saved' : 'idle'}
      isVisualizingOutfit={isVisualizingOutfit}
    />
  ), [handleSuggestionPress, handleActionPress, handleOutfitAction, saveState, isSavingOutfit, isVisualizingOutfit]);

  const chatKeyExtractor = useCallback((item: ChatMessage) => item.id, []);

  // Scroll to bottom on new chat messages
  useEffect(() => {
    if (interactionMode === 'text' && chatMessages.length > 0) {
      setTimeout(() => scrollChatToBottom(true), 100);
    }
  }, [chatMessages.length, interactionMode, scrollChatToBottom]);

  useEffect(() => {
    if (interactionMode !== 'text') return;
    const showSub = Keyboard.addListener('keyboardDidShow', () => {
      setTimeout(() => scrollChatToBottom(false), 50);
    });
    return () => showSub.remove();
  }, [interactionMode, scrollChatToBottom]);

  // Clear stale text-mode outfit when new messages arrive without outfit data.
  // Outfit items are rendered inline in MessageBubble — no bottom sheet auto-show.
  useEffect(() => {
    if (chatMessages.length === 0) return;

    // Find the latest assistant message
    for (let i = chatMessages.length - 1; i >= 0; i--) {
      const msg = chatMessages[i];
      if (msg.role !== 'assistant') continue;

      // If the latest assistant message has no outfit attachment, clear stale state
      const hasOutfit = msg.attachments?.some(
        (a: MessageAttachment) => a.type === 'outfit' && typeof a.data === 'string',
      );
      if (!hasOutfit) {
        setTextModeOutfit(null);
        resetSaveState();
      }
      return;
    }
  }, [chatMessages]);

  // Get local video track for preview
  const localVideoTrack = localParticipant?.getTrackPublications()
    .find((pub) => pub.track?.kind === 'video')?.track;

  // Debug video track state — logging removed for production

  // Double tap gesture to flip camera
  // Using maxDeltaX/Y to prevent accidental triggers from drags
  // Using runOnJS to ensure state updates happen on JS thread
  const doubleTap = Gesture.Tap()
    .numberOfTaps(2)
    .maxDuration(300)  // Must complete within 300ms
    .maxDelay(200)     // Taps must be within 200ms of each other
    .maxDeltaX(20)     // Allow small movement between taps
    .maxDeltaY(20)
    .onStart(() => {
    })
    .onEnd(() => {
      if (!(displayedOutfit && displayedOutfit.length > 0)) {
        if (connectionStatus === 'connected' && isVideoEnabled) {
          runOnJS(flipCamera)();
        }
      }
    })
    .onFinalize(() => {
    });

  // Pinch gesture to zoom camera
  const pinchToZoom = Gesture.Pinch()
    .onStart(() => {
      zoomBaseRef.current = cameraZoom;
    })
    .onUpdate((event) => {
      if (!event || typeof event.scale !== 'number' || !isFinite(event.scale)) return;
      // Scale maps roughly: 0.5x-3x pinch → 0-1 zoom range
      const newZoom = Math.min(1, Math.max(0, zoomBaseRef.current + (event.scale - 1) * 0.5));
      if (isFinite(newZoom)) {
        runOnJS(setCameraZoom)(newZoom);
      }
    })
    .onFinalize(() => {
      zoomBaseRef.current = cameraZoom;
    });

  // Compose double-tap and pinch so both work on the camera view
  const cameraGestures = Gesture.Simultaneous(doubleTap, pinchToZoom);

  // Swipe down gesture to dismiss outfit
  const swipeDown = Gesture.Pan()
    .activeOffsetY(10)  // Start recognizing after 10px vertical movement
    .failOffsetY(-10)   // Fail if swiping up
    .onEnd((event) => {
      // Only allow swipe down (positive y velocity)
      if (event.translationY > 100 && event.velocityY > 500) {
        runOnJS(dismissDisplayedOutfit)();
      }
    });

  // Permission check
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
        <Text className="text-[#E6E5E1] text-center mb-4">Camera access is required for Eura to see your outfits</Text>
        <TouchableOpacity
          onPress={async () => {
            const { status } = await Camera.requestCameraPermissionsAsync();
            setHasPermission(status === 'granted');
          }}
          className="bg-[#A2A7F2] px-6 py-3 rounded-full"
        >
          <Text className="text-[#F7F6F3] font-semibold">Grant Permission</Text>
        </TouchableOpacity>
      </View>
    );
  }

  return (
    <View style={{ flex: 1 }}>
      <View style={{ flex: 1, backgroundColor: interactionMode === 'text' ? colors.background : '#1C1C20' }}>
        {/* Camera Background - only shown in voice mode */}
        {interactionMode === 'voice' && <GestureDetector gesture={cameraGestures}>
          <View
            style={{
              position: 'absolute',
              top: 0,
              left: 0,
              right: 0,
              height: currentOutfit && currentOutfit.length > 0
                ? (visualizedImage ? '25%' : '50%')
                : '100%',
            }}
          >
            {/* Base layer: CameraView mounted when video is enabled or capture is available */}
            {(isVideoEnabled || addMode.canCapture) && (
              <CameraView
                ref={cameraRef}
                style={StyleSheet.absoluteFill}
                facing={isFrontCamera ? 'front' : 'back'}
                zoom={cameraZoom}
              />
            )}
            {/* VideoView overlay when connected to LiveKit */}
            {connectionStatus === 'connected' && isVideoEnabled && (() => {
              try {
                if (USE_LIVEKIT_VIDEO && !videoError && localVideoTrack && localVideoTrack.kind === 'video') {
                  return (
                    <VideoView
                      style={{ ...StyleSheet.absoluteFillObject }}
                      videoTrack={localVideoTrack as any}
                      mirror={isFrontCamera}
                    />
                  );
                }
                return null;
              } catch (error: any) {
                console.error('Video rendering error:', error);
                setVideoError(error?.message || 'Video render failed');
                return null;
              }
            })()}
            {/* Capture flash overlay */}
            <RNAnimated.View
              style={{
                ...StyleSheet.absoluteFillObject,
                backgroundColor: '#FFFFFF',
                opacity: flashOpacity,
              }}
              pointerEvents="none"
            />
          </View>
        </GestureDetector>}

      <GestureDetector gesture={modeSwipeGesture}>
      <SafeAreaView
        className="flex-1"
        pointerEvents={interactionMode === 'text' ? 'auto' : 'box-none'}
        style={{ backgroundColor: interactionMode === 'text' ? colors.background : 'transparent' }}
      >
        {/* Nav buttons — hidden during bridge to keep user focused */}
        {!isBridgeActive && (
        <View style={{ position: 'absolute', top: 60, left: 16, zIndex: 9999 }} pointerEvents="box-none">
          <TouchableOpacity
            style={{
              width: 48,
              height: 48,
              borderRadius: 24,
              backgroundColor: interactionMode === 'text' ? colors.secondary : 'rgba(13, 13, 15, 0.4)',
              alignItems: 'center',
              justifyContent: 'center',
            }}
            onPress={() => {
              setSidebarVisible(true);
            }}
          >
            <Menu color={interactionMode === 'text' ? colors.foreground : '#F7F6F3'} size={24} />
          </TouchableOpacity>
        </View>
        )}

        {/* Daily Snap button (persistent access) */}
        {!isBridgeInProgress && dailySnapCanSnap && (
          <View style={{ position: 'absolute', top: 60, left: 76, zIndex: 9999 }} pointerEvents="box-none">
            <TouchableOpacity
              style={{
                width: 40,
                height: 40,
                borderRadius: 20,
                backgroundColor: interactionMode === 'text' ? colors.secondary : 'rgba(13, 13, 15, 0.4)',
                alignItems: 'center',
                justifyContent: 'center',
              }}
              onPress={() => setDailySnapVisible(true)}
            >
              <Aperture color={interactionMode === 'text' ? colors.foreground : '#F7F6F3'} size={20} />
            </TouchableOpacity>
          </View>
        )}

        {/* Mode Toggle — Voice / Text (top right) */}
        {!isBridgeActive && (
        <View style={{ position: 'absolute', top: 60, right: 16, zIndex: 9999, flexDirection: 'row', gap: 8 }} pointerEvents="box-none">
          {interactionMode === 'text' && (
            <TouchableOpacity
              onPress={() => {
                Alert.alert(
                  'Restart chat?',
                  'This will clear your current conversation and start a new one.',
                  [
                    { text: 'Cancel', style: 'cancel' },
                    {
                      text: 'Restart',
                      style: 'destructive',
                      onPress: () => {
                        hasStartedConversation.current = true;
                        setTextModeOutfit(null);
                        setVisualizedImage(null);
                        resetSaveState();
                        startNewConversation();
                      },
                    },
                  ]
                );
              }}
              style={{
                width: 40,
                height: 40,
                borderRadius: 20,
                backgroundColor: interactionMode === 'text' ? colors.secondary : 'rgba(13, 13, 15, 0.4)',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <RotateCcw color={interactionMode === 'text' ? colors.foreground : '#F7F6F3'} size={18} />
            </TouchableOpacity>
          )}
          <View style={{
            flexDirection: 'row',
            backgroundColor: interactionMode === 'text' ? colors.secondary : 'rgba(13, 13, 15, 0.4)',
            borderRadius: 20,
            padding: 2,
          }}>
            <TouchableOpacity
              onPress={switchToVoiceMode}
              style={{
                paddingHorizontal: 12,
                paddingVertical: 8,
                borderRadius: 18,
                backgroundColor: interactionMode === 'voice' ? 'rgba(162, 167, 242, 0.3)' : 'transparent',
              }}
            >
              <VoiceWaveIcon color={interactionMode === 'text' ? colors.foreground : '#F7F6F3'} />
            </TouchableOpacity>
            <TouchableOpacity
              onPress={switchToTextMode}
              style={{
                paddingHorizontal: 12,
                paddingVertical: 8,
                borderRadius: 18,
                backgroundColor: interactionMode === 'text' ? 'rgba(162, 167, 242, 0.3)' : 'transparent',
              }}
            >
              <MessageCircle size={18} color={interactionMode === 'text' ? colors.foreground : '#F7F6F3'} />
            </TouchableOpacity>
          </View>
        </View>
        )}

        {/* ===== TEXT MODE UI ===== */}
        {interactionMode === 'text' && (
          <View style={{ flex: 1, backgroundColor: colors.background }}>
            {/* Header spacer — solid background behind the absolutely-positioned buttons */}
            <View style={{ height: 110, backgroundColor: colors.background }} />
            {/* Error banner */}
            {conversationError && (
              <TouchableOpacity
                onPress={clearConversationError}
                style={{
                  backgroundColor: colors.destructive,
                  paddingHorizontal: 16,
                  paddingVertical: 10,
                }}
              >
                <Text style={{ color: '#fff', fontSize: 13 }}>
                  {conversationError} — tap to dismiss
                </Text>
              </TouchableOpacity>
            )}
            <KeyboardAvoidingView
              style={{ flex: 1, backgroundColor: colors.background }}
              behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
              keyboardVerticalOffset={Platform.OS === 'ios' ? 10 : 0}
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
                    <View style={{ alignItems: 'center', paddingTop: 40 }}>
                      <Text style={{ color: colors.mutedForeground, fontSize: 14 }}>
                        Starting conversation...
                      </Text>
                    </View>
                  ) : null
                }
                ListFooterComponent={isChatSending ? <TypingIndicator /> : null}
                onContentSizeChange={() => {
                  scrollChatToBottom(false);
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
        {/* Add Mode Pill - background processing indicator */}
        {addMode.backgroundProcessing.isActive && (
          <AddModePill
            processing={addMode.backgroundProcessing}
            onViewPress={() => sidebarContext.navigation.navigate('Closet', { sortBy: 'newest' })}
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
              {/* Beat 1: Style Read */}
              {bridge.phase === 'style_read' && bridge.styleRead && (
                <BridgeStyleRead text={bridge.styleRead} />
              )}

              {/* Beat 1-2: Outfit Card (first_outfit + iterating) */}
              {(bridge.phase === 'first_outfit' || bridge.phase === 'iterating') && bridge.currentOutfit && (
                <View className="flex-1 justify-center">
                  {bridge.showCollage ? (
                    <View className="flex-1 justify-center">
                      <BridgeCollage
                        itemIds={bridge.currentOutfit.items.map(i => i.id)}
                        gender={bridgeParams.gender || 'menswear'}
                      />
                      <Animated.View entering={FadeIn.delay(1500).duration(400)} className="items-center mt-4">
                        <TouchableOpacity
                          onPress={bridge.dismissCollage}
                          className="rounded-full px-8 py-3"
                          style={{ backgroundColor: colors.primary }}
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

              {/* Beat 3: Handoff */}
              {bridge.phase === 'handoff' && (
                <BridgeHandoff
                  onAddClothes={bridge.enterAddMode}
                  onSkip={bridge.skipToLater}
                />
              )}

              {/* Adding phase: bridge overlay dismissed — normal LiveScreen takes over */}

              {/* Real outfit display */}
              {bridge.phase === 'real_outfit' && bridge.realOutfit && (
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

              {/* Outcome recorded */}
              {bridge.phase === 'outfit_outcome' && (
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
              {/* Eura's voice orb — anchored at bottom */}
              <View className="items-center pb-6 pt-2">
                <MiraOrb
                  state={bridge.isTTSSpeaking ? 'listening' : 'idle'}
                  size="sm"
                />
              </View>
            </SafeAreaView>

          </Animated.View>
        )}

        {/* Bridge toast — outside overlay so it shows during adding phase (overlay dismissed) */}
        {bridge.phase === 'adding' && bridge.latestItemComment && (
          <BridgeItemComment
            comment={bridge.latestItemComment}
          />
        )}

        {/* Greeting Overlay — hidden during entire bridge flow AND for users who just onboarded */}
        {interactionMode === 'voice' && showGreeting && !isBridgeInProgress && !bridgeParams.fromOnboarding && (
          <Animated.View
            entering={FadeIn}
            exiting={FadeOut}
            className="absolute inset-0 z-40 items-center justify-center px-6 bg-charcoal/60"
          >
            <Pressable
              className="absolute inset-0"
              onPress={() => setShowGreeting(false)}
            />
            <Animated.View
              entering={SlideInDown.springify()}
              className="rounded-3xl p-10 shadow-2xl mx-6"
              style={{ backgroundColor: colors.background, borderWidth: 1, borderColor: colors.border }}
            >
              <Text style={{ color: colors.foreground }} className="text-2xl font-semibold mb-3 text-center">
                Hi, I'm Eura
              </Text>
              <Text style={{ color: colors.foreground }} className="mb-8 text-center">
                Your AI fashion stylist, ready to help you look amazing every day
              </Text>

              <View className="items-center gap-5">
                <View className="flex-row items-center gap-2 px-5 py-3 rounded-full" style={{ backgroundColor: withAlpha(colors.primary, 0.1), borderWidth: 1, borderColor: withAlpha(colors.primary, 0.3) }}>
                  <Mic color={colors.primary} size={16} />
                  <Text style={{ color: colors.foreground }}>
                    Tap the orb to start
                  </Text>
                </View>

                <TouchableOpacity
                  onPress={async () => {
                    try {
                      await AsyncStorage.setItem('hasSeenMiraGreeting', 'true');
                    } catch (error) {
                      console.error('Error saving greeting status:', error);
                    }
                    setShowGreeting(false);
                  }}
                  className="w-full rounded-full h-12 items-center justify-center shadow-lg"
                  style={{ backgroundColor: colors.primary }}
                >
                  <Text style={{ color: colors.primaryForeground }} className="font-semibold">Get Started</Text>
                </TouchableOpacity>
              </View>
            </Animated.View>
          </Animated.View>
        )}

        {/* Conversation Bubbles (voice mode transcript) */}
        {interactionMode === 'voice' && conversation.length > 0 && (
          <ScrollView
            className="absolute top-24 left-0 right-0 px-6 z-10"
            contentContainerStyle={{ gap: 12 }}
          >
            {conversation.map((message, index) => (
              <Animated.View
                key={index}
                entering={FadeIn.delay(index * 200)}
                className={`flex-row ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}
              >
                <View
                  className={`max-w-[80%] p-5 rounded-2xl shadow-lg ${
                    message.role === 'user'
                      ? 'rounded-tr-sm'
                      : 'rounded-tl-sm'
                  }`}
                  style={{ backgroundColor: message.role === 'user' ? colors.secondary : colors.primary }}
                >
                  <Text
                    style={{ color: message.role === 'user' ? colors.foreground : colors.primaryForeground }}
                  >
                    {message.text}
                  </Text>
                </View>
              </Animated.View>
            ))}
          </ScrollView>
        )}

        {/* Connection Error */}
        {interactionMode === 'voice' && error && (
          <Animated.View
            entering={FadeIn}
            className="absolute top-24 left-6 right-6 z-10"
          >
            <View className="bg-red-500/90 rounded-xl p-4">
              <Text className="text-white text-center">{error}</Text>
            </View>
          </Animated.View>
        )}

        {/* Video Error */}
        {interactionMode === 'voice' && videoError && (
          <Animated.View
            entering={FadeIn}
            className="absolute top-36 left-6 right-6 z-10"
          >
            <View className="bg-orange-500/90 rounded-xl p-4">
              <Text className="text-white text-center">Video: {videoError}</Text>
              <TouchableOpacity 
                onPress={() => setVideoError(null)}
                className="mt-2 bg-white/20 rounded px-3 py-1"
              >
                <Text className="text-white text-center text-sm">Retry</Text>
              </TouchableOpacity>
            </View>
          </Animated.View>
        )}

        {/* Bottom Controls — voice mode only */}
        {interactionMode === 'voice' && <View className="absolute bottom-0 left-0 right-0 pb-12 pt-24 z-10">
          <LinearGradient
            colors={['rgba(13, 13, 15, 0)', 'rgba(13, 13, 15, 0.8)']}
            style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 }}
          />

          {/* Connection Status */}
          {connectionStatus === 'connecting' && (
            <View className="items-center mb-4">
              <ActivityIndicator color="#A2A7F2" />
              <Text className="text-[#E6E5E1]/70 mt-2">Connecting to Eura...</Text>
            </View>
          )}

          {/* Help Text */}
          {connectionStatus === 'disconnected' && !showGreeting && (
            <Text className="text-center text-[#E6E5E1]/70 mb-6 px-6">
              Tap the orb to connect with Eura
            </Text>
          )}

          {connectionStatus === 'connected' && (
            <Text className="text-center text-[#E6E5E1]/50 mb-4 px-6">
              {agentState === 'listening' ? "I'm listening..." :
               agentState === 'thinking' ? "Let me think..." :
               agentState === 'speaking' ? "Speaking..." :
               "Tap the orb to disconnect"}
            </Text>
          )}

          {/* Call controls row: Mute — Orb — Video */}
          <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 24 }}>
            {/* Mute toggle */}
            {hasLiveStarted ? (
              <TouchableOpacity
                onPress={toggleAudio}
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: 24,
                  backgroundColor: isAudioEnabled ? 'rgba(255, 255, 255, 0.15)' : 'rgba(239, 68, 68, 0.25)',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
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

            {/* Orb (center) */}
            <MiraOrb
              state={getOrbState()}
              size="md"
              onPress={handleConnect}
              audioLevel={audioLevel}
            />

            {/* Video toggle */}
            {hasLiveStarted ? (
              <TouchableOpacity
                onPress={toggleVideo}
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: 24,
                  backgroundColor: isVideoEnabled ? 'rgba(255, 255, 255, 0.15)' : 'rgba(239, 68, 68, 0.25)',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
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

          {/* Capture row: Gallery — Big Capture — Flip Camera */}
          <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'center', marginTop: 24, paddingHorizontal: 40 }}>
            {/* Gallery picker (left) */}
            <TouchableOpacity
              onPress={handlePickFromGallery}
              disabled={!addMode.canCapture || !isVideoEnabled}
              style={{
                width: 48,
                height: 48,
                borderRadius: 12,
                backgroundColor: 'rgba(255, 255, 255, 0.12)',
                alignItems: 'center',
                justifyContent: 'center',
                opacity: addMode.canCapture && isVideoEnabled ? 1 : 0.4,
              }}
            >
              <ImagePlus color="#F7F6F3" size={22} />
            </TouchableOpacity>

            {/* Spacer */}
            <View style={{ flex: 1 }} />

            {/* Big capture button (center) */}
            <TouchableOpacity
              onPress={handleCapture}
              disabled={!addMode.canCapture || !isVideoEnabled}
              style={{
                width: 72,
                height: 72,
                borderRadius: 36,
                backgroundColor: '#F7F6F3',
                alignItems: 'center',
                justifyContent: 'center',
                borderWidth: 3,
                borderColor: 'rgba(255, 255, 255, 0.3)',
                opacity: addMode.canCapture && isVideoEnabled ? 1 : 0.4,
              }}
            >
              <View style={{
                width: 60,
                height: 60,
                borderRadius: 30,
                backgroundColor: '#F7F6F3',
                borderWidth: 2,
                borderColor: 'rgba(13, 13, 15, 0.15)',
              }} />
            </TouchableOpacity>

            {/* Spacer */}
            <View style={{ flex: 1 }} />

            {/* Flip camera (right) */}
            <TouchableOpacity
              onPress={() => flipCamera()}
              disabled={!isVideoEnabled}
              style={{
                width: 48,
                height: 48,
                borderRadius: 24,
                backgroundColor: 'rgba(255, 255, 255, 0.12)',
                alignItems: 'center',
                justifyContent: 'center',
                opacity: isVideoEnabled ? 1 : 0.4,
              }}
            >
              <SwitchCamera color="#F7F6F3" size={22} />
            </TouchableOpacity>
          </View>
        </View>}

        {/* Photo Filmstrip - shows captured thumbnails (both modes) */}
        {addMode.photos.length > 0 && (
          <PhotoFilmstrip
            photos={addMode.photos}
            onRemovePhoto={addMode.removePhoto}
            onCommit={handleCommitPhotos}
            onShowEura={handleShowEura}
            onClear={addMode.clearPhotos}
          />
        )}

        {/* Outfit Loading State */}
        {interactionMode === 'voice' && isOutfitLoading && !currentOutfit && (
          <Animated.View
            entering={SlideInDown.duration(400)}
            exiting={SlideOutDown.duration(300)}
            style={{
              position: 'absolute',
              bottom: 0,
              left: 0,
              right: 0,
              backgroundColor: colors.card,
              borderTopLeftRadius: 24,
              borderTopRightRadius: 24,
              paddingTop: 40,
              paddingBottom: 60,
              paddingHorizontal: 20,
              zIndex: 30,
              shadowColor: '#000',
              shadowOffset: { width: 0, height: -4 },
              shadowOpacity: 0.3,
              shadowRadius: 12,
              elevation: 10,
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <ActivityIndicator size="large" color={colors.foreground} />
            <Text
              style={{
                color: colors.mutedForeground,
                fontSize: 14,
                marginTop: 16,
              }}
            >
              Putting your outfit together...
            </Text>
          </Animated.View>
        )}

        {/* Outfit Preview Section */}
        {((displayedOutfit && displayedOutfit.length > 0) || (isMultiOutfit && outfitGroups && outfitGroups.length > 0)) && (
            <Animated.View
              entering={SlideInDown.duration(400)}
              exiting={SlideOutDown.duration(300)}
              style={{
                position: 'absolute',
                bottom: 0,
                left: 0,
                right: 0,
                backgroundColor: colors.card,
                borderTopLeftRadius: 24,
                borderTopRightRadius: 24,
                paddingTop: 0,
                paddingBottom: 40,
                zIndex: 30,
                shadowColor: '#000',
                shadowOffset: { width: 0, height: -4 },
                shadowOpacity: 0.3,
                shadowRadius: 12,
                elevation: 10,
              }}
            >
            {/* Drag Handle — swipe-to-dismiss scoped here only */}
            <GestureDetector gesture={swipeDown}>
              <View style={{ alignItems: 'center', paddingVertical: 12 }}>
                <View style={{ width: 40, height: 5, borderRadius: 3, backgroundColor: colors.muted }} />
              </View>
            </GestureDetector>

            {/* Close Button */}
            <TouchableOpacity
              onPress={dismissDisplayedOutfit}
              style={{
                position: 'absolute',
                top: 16,
                right: 16,
                width: 32,
                height: 32,
                borderRadius: 16,
                backgroundColor: colors.secondary,
                alignItems: 'center',
                justifyContent: 'center',
                zIndex: 10,
              }}
            >
              <X size={18} color={colors.foreground} />
            </TouchableOpacity>

            <Text
              style={{
                color: colors.foreground,
                fontSize: 18,
                fontWeight: '600',
                marginBottom: isMultiOutfit ? 8 : 16,
                paddingHorizontal: 20,
              }}
            >
              {isMultiOutfit && outfitGroups
                ? outfitGroups[activeOutfitIndex]?.label || 'Your Outfit'
                : 'Your Outfit'}
            </Text>

            {/* Dot indicators for multi-outfit */}
            {isMultiOutfit && outfitGroups && (
              <View style={{ flexDirection: 'row', justifyContent: 'center', gap: 8, marginBottom: 12 }}>
                {outfitGroups.map((group, i) => (
                  <View
                    key={i}
                    style={{
                      width: i === activeOutfitIndex ? 20 : 8,
                      height: 8,
                      borderRadius: 4,
                      backgroundColor: i === activeOutfitIndex ? colors.primary : colors.mutedForeground,
                      opacity: group.isComplete ? (i === activeOutfitIndex ? 1 : 0.4) : 0.2,
                    }}
                  />
                ))}
              </View>
            )}

            <ScrollView
              showsVerticalScrollIndicator={false}
              contentContainerStyle={{ paddingBottom: 10, paddingHorizontal: isMultiOutfit ? 0 : 20 }}
            >
            {/* Outfit Items — horizontal pager for multi, flex row for single */}
            {isMultiOutfit && outfitGroups ? (
              <FlatList
                horizontal
                snapToInterval={screenWidth}
                snapToAlignment="start"
                decelerationRate="fast"
                showsHorizontalScrollIndicator={false}
                nestedScrollEnabled
                data={outfitGroups}
                keyExtractor={(_, i) => `outfit-page-${i}`}
                style={{ marginBottom: 20 }}
                onScroll={(e) => {
                  const index = Math.round(e.nativeEvent.contentOffset.x / screenWidth);
                  const clamped = Math.max(0, Math.min(index, outfitGroups.length - 1));
                  if (clamped !== activeOutfitIndex) {
                    setActiveOutfitIndex(clamped);
                  }
                }}
                scrollEventThrottle={16}
                getItemLayout={(_, index) => ({
                  length: screenWidth,
                  offset: screenWidth * index,
                  index,
                })}
                renderItem={({ item: group }) => (
                  <View style={{ width: screenWidth, paddingHorizontal: 20 }}>
                    {group.isComplete ? (
                      <View style={{ flexDirection: 'row', gap: 12 }}>
                        {group.items.map((item, idx) => (
                          <View key={`${item.item_id}-${idx}`} style={{ flex: 1, alignItems: 'center' }}>
                            <View style={{ width: '100%', aspectRatio: 3/4, borderRadius: 16, backgroundColor: colors.secondary, overflow: 'hidden', marginBottom: 8 }}>
                              {item.image ? (
                                <Image source={{ uri: `data:image/jpeg;base64,${item.image}` }} style={{ width: '100%', height: '100%' }} contentFit="cover" />
                              ) : (
                                <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', padding: 8 }}>
                                  <Text style={{ color: colors.mutedForeground, fontSize: 12, textAlign: 'center' }} numberOfLines={3}>{item.display_name}</Text>
                                </View>
                              )}
                            </View>
                            <Text style={{ color: colors.foreground, fontSize: 13, fontWeight: '500', textAlign: 'center' }} numberOfLines={2}>{item.display_name}</Text>
                          </View>
                        ))}
                      </View>
                    ) : (
                      <View style={{ flexDirection: 'row', gap: 12 }}>
                        {Array.from({ length: group.items.length || 3 }).map((_, idx) => {
                          const loadedItem = group.items[idx];
                          return (
                            <View key={idx} style={{ flex: 1, alignItems: 'center' }}>
                              <View style={{ width: '100%', aspectRatio: 3/4, borderRadius: 16, backgroundColor: colors.secondary, overflow: 'hidden', marginBottom: 8 }}>
                                {loadedItem?.image ? (
                                  <Image source={{ uri: `data:image/jpeg;base64,${loadedItem.image}` }} style={{ width: '100%', height: '100%' }} contentFit="cover" />
                                ) : (
                                  <ActivityIndicator color={colors.mutedForeground} style={{ flex: 1 }} />
                                )}
                              </View>
                              <Text style={{ color: colors.foreground, fontSize: 13, fontWeight: '500', textAlign: 'center' }} numberOfLines={2}>
                                {loadedItem?.display_name || ''}
                              </Text>
                            </View>
                          );
                        })}
                      </View>
                    )}
                  </View>
                )}
              />
            ) : (
              <View style={{ flexDirection: 'row', gap: 12, marginBottom: 20 }}>
                {(activeDisplayedOutfit || []).map((item, index) => (
                  <View
                    key={`${item.item_id}-${index}`}
                    style={{ flex: 1, alignItems: 'center' }}
                  >
                    <View
                      style={{
                        width: '100%',
                        aspectRatio: 3/4,
                        borderRadius: 16,
                        backgroundColor: colors.secondary,
                        overflow: 'hidden',
                        marginBottom: 8,
                      }}
                    >
                      {item.image ? (
                        <Image
                          source={{ uri: `data:image/jpeg;base64,${item.image}` }}
                          style={{ width: '100%', height: '100%' }}
                          contentFit="cover"
                        />
                      ) : (
                        <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', padding: 8 }}>
                          <Text style={{ color: colors.mutedForeground, fontSize: 12, textAlign: 'center' }} numberOfLines={3}>
                            {item.display_name}
                          </Text>
                        </View>
                      )}
                    </View>
                    <Text
                      style={{ color: colors.foreground, fontSize: 13, fontWeight: '500', textAlign: 'center' }}
                      numberOfLines={2}
                    >
                      {item.display_name}
                    </Text>
                  </View>
                ))}
              </View>
            )}
            {/* Wrap remaining content with padding when multi-outfit (ScrollView has no horizontal padding) */}
            <View style={{ paddingHorizontal: isMultiOutfit ? 20 : 0 }}>
            {/* Visualization Display */}
            {effectiveVisualizedImage && (
              <View style={{ marginBottom: 20 }}>
                <Text
                  style={{
                    color: colors.foreground,
                    fontSize: 16,
                    fontWeight: '600',
                    marginBottom: 12,
                  }}
                >
                  Composed Outfit
                </Text>
                <View
                  style={{
                    width: '100%',
                    aspectRatio: 3/4,
                    borderRadius: 20,
                    backgroundColor: colors.secondary,
                    overflow: 'hidden',
                  }}
                >
                  <Image
                    source={{ uri: `data:image/png;base64,${effectiveVisualizedImage}` }}
                    style={{ width: '100%', height: '100%' }}
                    contentFit="contain"
                  />
                </View>
              </View>
            )}
            {/* Action Buttons — state machine: idle → saved → scheduled */}
            {effectiveSaveState === 'idle' && (
              <View style={{ flexDirection: 'row', gap: 10 }}>

                <TouchableOpacity
                  onPress={handleSaveOutfit}
                  disabled={isSavingOutfit}
                  style={{
                    flex: 1,
                    backgroundColor: colors.secondary,
                    paddingVertical: 14,
                    borderRadius: 12,
                    alignItems: 'center',
                    opacity: isSavingOutfit ? 0.6 : 1,
                    flexDirection: 'row',
                    justifyContent: 'center',
                  }}
                >
                  {isSavingOutfit && (
                    <ActivityIndicator
                      size="small"
                      color={colors.foreground}
                      style={{ marginRight: 8 }}
                    />
                  )}
                  <Text style={{ color: colors.foreground, fontWeight: '600', fontSize: 15 }}>
                    {isSavingOutfit ? 'Saving...' : 'Save'}
                  </Text>
                </TouchableOpacity>
              </View>
            )}

            {effectiveSaveState === 'saved' && (
              <View style={{ gap: 12 }}>
                <Text style={{ color: colors.foreground, fontWeight: '600', fontSize: 16, textAlign: 'center' }}>
                  ✓ Saved
                </Text>
                <View style={{ flexDirection: 'row', gap: 10 }}>
                  <TouchableOpacity
                    onPress={handleScheduleToday}
                    disabled={isScheduling}
                    style={{
                      flex: 1,
                      backgroundColor: colors.primary,
                      paddingVertical: 14,
                      borderRadius: 12,
                      alignItems: 'center',
                      flexDirection: 'row',
                      justifyContent: 'center',
                      gap: 8,
                      opacity: isScheduling ? 0.6 : 1,
                    }}
                  >
                    {isScheduling ? (
                      <ActivityIndicator size="small" color={colors.primaryForeground} />
                    ) : (
                      <Calendar size={18} color={colors.primaryForeground} />
                    )}
                    <Text style={{ color: colors.primaryForeground, fontWeight: '600', fontSize: 15 }}>
                      {isScheduling ? 'Scheduling...' : 'Schedule'}
                    </Text>
                  </TouchableOpacity>

                  <TouchableOpacity
                    onPress={() => {
                      dismissDisplayedOutfit();
                    }}
                    style={{
                      flex: 1,
                      backgroundColor: colors.secondary,
                      paddingVertical: 14,
                      borderRadius: 12,
                      alignItems: 'center',
                    }}
                  >
                    <Text style={{ color: colors.foreground, fontWeight: '600', fontSize: 15 }}>
                      Done
                    </Text>
                  </TouchableOpacity>
                </View>

                {/* Outcome buttons */}
                {effectiveOutcomeRecorded ? (
                  <Text style={{ color: colors.mutedForeground, fontSize: 13, textAlign: 'center' }}>
                    {effectiveOutcomeRecorded === 'wore' ? 'Marked as worn' : effectiveOutcomeRecorded === 'tweaked' ? 'Marked as tweaked' : 'Passed'}
                  </Text>
                ) : (
                  <View style={{ flexDirection: 'row', gap: 8, justifyContent: 'center' }}>
                    <TouchableOpacity
                      onPress={() => handleOutcome('wore')}
                      style={{
                        paddingVertical: 8,
                        paddingHorizontal: 16,
                        borderRadius: 20,
                        borderWidth: 1,
                        borderColor: colors.border,
                      }}
                    >
                      <Text style={{ color: colors.foreground, fontSize: 13 }}>Wore it</Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      onPress={() => handleOutcome('tweaked')}
                      style={{
                        paddingVertical: 8,
                        paddingHorizontal: 16,
                        borderRadius: 20,
                        borderWidth: 1,
                        borderColor: colors.border,
                      }}
                    >
                      <Text style={{ color: colors.foreground, fontSize: 13 }}>Tweaked it</Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      onPress={() => handleOutcome('rejected')}
                      style={{
                        paddingVertical: 8,
                        paddingHorizontal: 16,
                        borderRadius: 20,
                        borderWidth: 1,
                        borderColor: colors.border,
                      }}
                    >
                      <Text style={{ color: colors.foreground, fontSize: 13 }}>Pass</Text>
                    </TouchableOpacity>
                  </View>
                )}
              </View>
            )}

            {effectiveSaveState === 'scheduled' && (
              <View style={{ gap: 8, alignItems: 'center' }}>
                <Text style={{ color: colors.foreground, fontWeight: '600', fontSize: 16 }}>
                  ✓ Scheduled for
                </Text>
                <Text style={{ color: colors.primary, fontWeight: '600', fontSize: 16 }}>
                  {effectiveScheduledDate === format(new Date(), 'yyyy-MM-dd')
                    ? `Today, ${format(new Date(), 'MMM d')}`
                    : effectiveScheduledDate
                      ? format(new Date(effectiveScheduledDate + 'T12:00:00'), 'EEE, MMM d')
                      : ''}
                </Text>
                <TouchableOpacity
                  onPress={() => {
                    if (autoDismissTimer.current) {
                      clearTimeout(autoDismissTimer.current);
                      autoDismissTimer.current = null;
                    }
                    setShowDatePicker(true);
                  }}
                  style={{ marginTop: 4 }}
                >
                  <Text style={{ color: colors.mutedForeground, fontSize: 14, textDecorationLine: 'underline' }}>
                    Change Date
                  </Text>
                </TouchableOpacity>
              </View>
            )}

            {/* Calendar date picker (shown when "Change Date" is tapped) */}
            {showDatePicker && (
              <View style={{
                marginTop: 12,
                backgroundColor: colors.card,
                borderWidth: 1,
                borderColor: colors.border,
                borderRadius: 16,
                padding: 12,
              }}>
                <CalendarGrid
                  currentMonth={datePickerMonth}
                  selectedDate={null}
                  onSelectDate={handleScheduleDate}
                  onMonthChange={setDatePickerMonth}
                  showNavigation
                />
              </View>
            )}
            </View>
            </ScrollView>
            </Animated.View>
        )}

        {/* Fit Preference Prompt Cards */}
        {interactionMode === 'voice' && fitPreferencePrompt && fitPreferencePrompt.options.length > 0 && (
          <Animated.View
            entering={SlideInDown.duration(400)}
            exiting={SlideOutDown.duration(300)}
            style={{
              position: 'absolute',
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
              shadowColor: '#000',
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
                fontWeight: '600',
                marginBottom: 16,
              }}
            >
              How do you like your clothes to fit?
            </Text>
            <View style={{ gap: 10 }}>
              {fitPreferencePrompt.options.map((option) => (
                <TouchableOpacity
                  key={option.value}
                  onPress={() => {
                    // Send the selection as a spoken response (the controller handles it)
                    // The user can also just say it verbally
                    dismissFitPreference();
                  }}
                  style={{
                    backgroundColor: colors.secondary,
                    paddingVertical: 14,
                    paddingHorizontal: 16,
                    borderRadius: 12,
                  }}
                >
                  <Text style={{ color: colors.foreground, fontWeight: '600', fontSize: 15 }}>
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
    {!isBridgeInProgress && (
      <DailySnapPill
        onPress={() => setDailySnapVisible(true)}
        onStatusLoaded={(canSnap, streak) => {
          setDailySnapCanSnap(canSnap);
          setDailySnapStreak(streak);
        }}
      />
    )}
    {!isBridgeInProgress && (
      <DailySnapScreen
        visible={dailySnapVisible}
        onClose={() => setDailySnapVisible(false)}
        streak={dailySnapStreak}
      />
    )}
    </View>
  );
}
