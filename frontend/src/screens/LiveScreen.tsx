import React, { useState, useEffect, useRef, useCallback } from 'react';
import { View, Text, Pressable, ScrollView, TouchableOpacity, ActivityIndicator, StyleSheet, Alert, Animated as RNAnimated } from 'react-native';
import { Image } from 'expo-image';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Camera, CameraView } from 'expo-camera';
import { Track } from 'livekit-client';
import { Menu, Mic, MicOff, Video, VideoOff, X, Phone, SwitchCamera, Plus, Calendar } from 'lucide-react-native';
import Animated, { FadeIn, FadeOut, SlideInDown, SlideOutDown, runOnJS } from 'react-native-reanimated';
import { GestureDetector, Gesture } from 'react-native-gesture-handler';
import { format } from 'date-fns';
import { MiraOrb } from '../components/MiraOrb';
import { CalendarGrid } from '../components/CalendarGrid';
import { Button } from '../components/ui/Button';
import { useTheme } from '../theme/ThemeContext';
import { LinearGradient } from 'expo-linear-gradient';
import { useSidebar } from '../navigation/RootNavigator';
import { useLiveKit, ConnectionStatus, AgentState } from '../hooks/useLiveKit';
import { VideoView } from '@livekit/react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { outfitService } from '../services/api/outfit.service';
import { useAddMode } from '../hooks/useAddMode';
import { PhotoFilmstrip } from '../components/PhotoFilmstrip';
import { AddModePill } from '../components/AddModePill';
import { withAlpha } from '../utils/withAlpha';

interface Message {
  role: 'user' | 'mira';
  text: string;
}

export function LiveScreen() {
  const { colors, colorScheme } = useTheme();
  const sidebarContext = useSidebar();
  const { setSidebarVisible, setActiveScreen } = sidebarContext;
  const [showGreeting, setShowGreeting] = useState(false);
  const [hasPermission, setHasPermission] = useState<boolean | null>(null);
  const [videoError, setVideoError] = useState<string | null>(null);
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

  // Add Mode
  const addMode = useAddMode();
  const cameraRef = useRef<CameraView>(null);
  const flashOpacity = useRef(new RNAnimated.Value(0)).current;
  const isCapturingRef = useRef(false);
  // Camera facing derived from LiveKit's isFrontCamera (single source of truth)

  // Feature flag: disable VideoView if it causes issues
  const USE_LIVEKIT_VIDEO = true; // Set to false to disable VideoView completely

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

  // Build conversation from transcripts
  const conversation: Message[] = [];
  if (userTranscript) {
    conversation.push({ role: 'user', text: userTranscript });
  }
  if (agentTranscript) {
    conversation.push({ role: 'mira', text: agentTranscript });
  }

  useEffect(() => {
    setActiveScreen('Live');
    console.log('LiveScreen mounted, sidebar context:', sidebarContext);
    
    // Check if user has seen greeting before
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
        return;
      }

      const isOnLiveScreen = sidebarContext.activeScreen === 'Live';
      
      if (isOnLiveScreen && !isVideoEnabled) {
        // Re-enable camera when returning to Live screen
        console.log('Returning to Live screen - enabling camera');
        // Small delay to ensure UI updates smoothly
        setTimeout(async () => {
          await room.localParticipant.setCameraEnabled(true);
        }, 100);
      } else if (!isOnLiveScreen && isVideoEnabled) {
        // Disable camera when leaving Live screen (but keep mic enabled)
        console.log(`Navigating to ${sidebarContext.activeScreen} - disabling camera`);
        await room.localParticipant.setCameraEnabled(false);
      }
    };

    manageCameraState();
  }, [sidebarContext.activeScreen, connectionStatus, room, isVideoEnabled]);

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
    if (!currentOutfit || currentOutfit.length === 0) return;
    
    setIsVisualizingOutfit(true);
    try {
      const itemIds = currentOutfit.map(item => item.item_id);
      console.log('Visualizing outfit with itemIds:', itemIds);
      const result = await outfitService.visualizeOutfit({ itemIds });
      console.log('Visualize result:', result);
      
      if (result.success && result.image) {
        setVisualizedImage(result.image);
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

  // Clean up auto-dismiss timer on unmount
  useEffect(() => {
    return () => {
      if (autoDismissTimer.current) {
        clearTimeout(autoDismissTimer.current);
      }
    };
  }, []);

  const handleSaveOutfit = async () => {
    if (!currentOutfit || currentOutfit.length === 0) return;

    setIsSavingOutfit(true);
    try {
      const itemIds = currentOutfit.map(item => item.item_id);
      const outfit = await outfitService.createOutfit({
        name: `Eura's ${currentOutfit[0]?.display_name || 'Outfit'}`,
        itemIds: itemIds,
      });
      setSavedOutfitId(outfit.id);
      setSaveState('saved');
      // No auto-dismiss — sheet stays until user taps Done or swipes
    } catch (error: any) {
      console.error('Error saving outfit:', error);
      Alert.alert('Error', 'Failed to save outfit');
    } finally {
      setIsSavingOutfit(false);
    }
  };

  const handleScheduleToday = async () => {
    if (!savedOutfitId || isScheduling) return;
    setIsScheduling(true);
    const today = format(new Date(), 'yyyy-MM-dd');
    try {
      const scheduled = await outfitService.scheduleOutfit(savedOutfitId, today);
      setScheduledDate(today);
      setScheduleEntryId(scheduled.id);
      setSaveState('scheduled');
      // Auto-dismiss after 5 seconds — gives user time to read confirmation
      // and reach "Change Date" if needed. Timer is cancelled on "Change Date" tap.
      autoDismissTimer.current = setTimeout(() => {
        dismissOutfit();
        setVisualizedImage(null);
        resetSaveState();
      }, 5000);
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
    if (!savedOutfitId || isScheduling) return;
    setIsScheduling(true);
    const dateKey = format(date, 'yyyy-MM-dd');
    const previousEntryId = scheduleEntryId;
    try {
      // Create the new schedule first, then clean up the old one.
      // This way if the create fails the original schedule is preserved.
      const scheduled = await outfitService.scheduleOutfit(savedOutfitId, dateKey);
      setScheduledDate(dateKey);
      setScheduleEntryId(scheduled.id);
      setSaveState('scheduled');
      setShowDatePicker(false);
      // Best-effort delete of the previous entry (harmless if it fails)
      if (previousEntryId) {
        outfitService.removeScheduledOutfit(previousEntryId).catch(() => {});
      }
      autoDismissTimer.current = setTimeout(() => {
        dismissOutfit();
        setVisualizedImage(null);
        resetSaveState();
      }, 5000);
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

  // Outcome logging
  const [outcomeRecorded, setOutcomeRecorded] = useState<string | null>(null);

  const handleOutcome = async (outcome: 'wore' | 'tweaked' | 'rejected') => {
    if (!savedOutfitId || outcomeRecorded) return;
    try {
      await outfitService.recordOutcome(savedOutfitId, outcome);
      setOutcomeRecorded(outcome);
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

  // Get local video track for preview
  const localVideoTrack = localParticipant?.getTrackPublications()
    .find((pub) => pub.track?.kind === 'video')?.track;

  // Debug video track state
  useEffect(() => {
    if (connectionStatus === 'connected' && isVideoEnabled) {
      console.log('Video state debug:', {
        localParticipant: !!localParticipant,
        videoTrack: !!localVideoTrack,
        trackType: localVideoTrack?.kind,
        trackEnabled: localVideoTrack?.isMuted === false
      });
    }
  }, [connectionStatus, isVideoEnabled, localParticipant, localVideoTrack]);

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
      console.log('[DoubleTap] Gesture started');
    })
    .onEnd(() => {
      console.log('[DoubleTap] Gesture detected!');
      if (!(currentOutfit && currentOutfit.length > 0)) {
        if (connectionStatus === 'connected' && isVideoEnabled) {
          console.log('[DoubleTap] Calling flipCamera (LiveKit)...');
          runOnJS(flipCamera)();
        } else if (connectionStatus !== 'connected') {
          console.log('[DoubleTap] Calling flipCamera (CameraView)...');
          runOnJS(flipCamera)();
        }
      }
    })
    .onFinalize(() => {
      console.log('[DoubleTap] Gesture finalized');
    });

  // Swipe down gesture to dismiss outfit
  const swipeDown = Gesture.Pan()
    .activeOffsetY(10)  // Start recognizing after 10px vertical movement
    .failOffsetY(-10)   // Fail if swiping up
    .onEnd((event) => {
      // Only allow swipe down (positive y velocity)
      if (event.translationY > 100 && event.velocityY > 500) {
        runOnJS(dismissOutfit)();
        runOnJS(setVisualizedImage)(null);
        runOnJS(resetSaveState)();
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
      <View className="flex-1 bg-[#1C1C20]">
        {/* Camera Background - LiveKit video track, CameraView (add mode), or fallback */}
        {/* Wrap video area with double-tap gesture */}
        <GestureDetector gesture={doubleTap}>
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
            {/* Base layer: CameraView mounted when video is enabled (or add mode needs capture) */}
            {(isVideoEnabled || addMode.isAddMode) && (
              <CameraView
                ref={cameraRef}
                style={StyleSheet.absoluteFill}
                facing={isFrontCamera ? 'front' : 'back'}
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
        </GestureDetector>

      <SafeAreaView className="flex-1" pointerEvents="box-none">
        {/* Menu Button */}
        <View style={{ position: 'absolute', top: 60, left: 16, zIndex: 9999 }} pointerEvents="box-none">
          <TouchableOpacity
            style={{
              width: 48,
              height: 48,
              borderRadius: 24,
              backgroundColor: 'rgba(13, 13, 15, 0.4)',
              alignItems: 'center',
              justifyContent: 'center',
            }}
            onPress={() => {
              console.log('Menu button pressed');
              setSidebarVisible(true);
            }}
          >
            <Menu color="#F7F6F3" size={24} />
          </TouchableOpacity>
        </View>

        {/* Add Item Button - top right, hidden during background processing or at max photos */}
        {addMode.canCapture && (
          <View style={{ position: 'absolute', top: 60, right: 16, zIndex: 9999 }} pointerEvents="box-none">
            <TouchableOpacity
              onPress={handleCapture}
              style={{
                width: 48,
                height: 48,
                borderRadius: 24,
                backgroundColor: 'rgba(13, 13, 15, 0.4)',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <Plus color="#F7F6F3" size={24} />
            </TouchableOpacity>
          </View>
        )}

        {/* Add Mode Pill - background processing indicator */}
        {addMode.backgroundProcessing.isActive && (
          <AddModePill
            processing={addMode.backgroundProcessing}
            onViewPress={() => sidebarContext.navigation.navigate('Closet', { sortBy: 'newest' })}
            onDismiss={addMode.dismissPill}
          />
        )}

        {/* Greeting Overlay */}
        {showGreeting && (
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

        {/* Conversation Bubbles */}
        {conversation.length > 0 && (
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
        {error && (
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
        {videoError && (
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

        {/* Bottom Controls */}
        <View className="absolute bottom-0 left-0 right-0 pb-16 pt-24 z-10">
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
            <Text className="text-center text-[#E6E5E1]/70 mb-8 px-6">
              Tap the orb to connect with Eura
            </Text>
          )}

          {connectionStatus === 'connected' && (
            <Text className="text-center text-[#E6E5E1]/50 mb-6 px-6">
              {agentState === 'listening' ? "I'm listening..." : 
               agentState === 'thinking' ? "Let me think..." :
               agentState === 'speaking' ? "Speaking..." :
               "Tap the orb to disconnect"}
            </Text>
          )}

          {/* Mira Orb */}
          <View className="items-center">
            <MiraOrb
              state={getOrbState()}
              size="lg"
              onPress={handleConnect}
              audioLevel={audioLevel}
            />
          </View>

          {/* Media Controls - always visible */}
          <View style={{ flexDirection: 'row', justifyContent: 'center', gap: 16, marginTop: 24 }}>
              <TouchableOpacity
                onPress={toggleAudio}
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: 24,
                  backgroundColor: isAudioEnabled ? 'rgba(162, 167, 242, 0.3)' : 'rgba(239, 68, 68, 0.3)',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                {isAudioEnabled ? (
                  <Mic color="#F7F6F3" size={24} />
                ) : (
                  <MicOff color="#EF4444" size={24} />
                )}
              </TouchableOpacity>

              <TouchableOpacity
                onPress={toggleVideo}
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: 24,
                  backgroundColor: isVideoEnabled ? 'rgba(162, 167, 242, 0.3)' : 'rgba(239, 68, 68, 0.3)',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                {isVideoEnabled ? (
                  <Video color="#F7F6F3" size={24} />
                ) : (
                  <VideoOff color="#EF4444" size={24} />
                )}
              </TouchableOpacity>
          </View>
        </View>

        {/* Photo Filmstrip - shows captured thumbnails */}
        {addMode.photos.length > 0 && (
          <PhotoFilmstrip
            photos={addMode.photos}
            onRemovePhoto={addMode.removePhoto}
            onCommit={handleCommitPhotos}
            onClear={addMode.clearPhotos}
          />
        )}

        {/* Flip Camera Button - Bottom Right (iPhone style), hidden when outfit preview is showing */}
        {!(currentOutfit && currentOutfit.length > 0) && <View
          style={{
            position: 'absolute',
            bottom: 32,
            right: 24,
            zIndex: 55,
          }}
        >
          <TouchableOpacity
            onPress={() => {
              console.log('Flip button pressed');
              flipCamera();
            }}
            style={{
              width: 48,
              height: 48,
              borderRadius: 24,
              backgroundColor: 'rgba(13, 13, 15, 0.6)',
              alignItems: 'center',
              justifyContent: 'center',
              borderWidth: 1,
              borderColor: 'rgba(230, 229, 225, 0.1)',
            }}
          >
            <SwitchCamera color="#F7F6F3" size={24} />
          </TouchableOpacity>
        </View>}

        {/* Outfit Loading State */}
        {isOutfitLoading && !currentOutfit && (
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
        {currentOutfit && currentOutfit.length > 0 && (
          <GestureDetector gesture={swipeDown}>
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
            {/* Close Button */}
            <TouchableOpacity
              onPress={() => {
                dismissOutfit();
                setVisualizedImage(null);
                resetSaveState();
              }}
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
                marginBottom: 16,
              }}
            >
              Your Outfit
            </Text>

            <ScrollView 
              showsVerticalScrollIndicator={false}
              contentContainerStyle={{ paddingBottom: 10 }}
            >
            {/* Outfit Items */}
            <View style={{ flexDirection: 'row', gap: 12, marginBottom: 20 }}>
              {currentOutfit.map((item, index) => (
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
                    <Image
                      source={{ uri: `data:image/jpeg;base64,${item.image}` }}
                      style={{
                        width: '100%',
                        height: '100%',
                      }}
                      contentFit="cover"
                    />
                  </View>
                  <Text
                    style={{
                      color: colors.foreground,
                      fontSize: 13,
                      fontWeight: '500',
                      textAlign: 'center',
                    }}
                    numberOfLines={2}
                  >
                    {item.display_name}
                  </Text>
                </View>
              ))}
            </View>
            {/* Visualization Display */}
            {visualizedImage && (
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
                    source={{ uri: `data:image/png;base64,${visualizedImage}` }}
                    style={{
                      width: '100%',
                      height: '100%',
                    }}
                    contentFit="contain"
                  />
                </View>
              </View>
            )}
            {/* Action Buttons — state machine: idle → saved → scheduled */}
            {saveState === 'idle' && (
              <View style={{ flexDirection: 'row', gap: 10 }}>
                {!visualizedImage && (
                  <TouchableOpacity
                    onPress={handleVisualizeOutfit}
                    disabled={isVisualizingOutfit}
                    style={{
                      flex: 1,
                      backgroundColor: colors.primary,
                      paddingVertical: 14,
                      borderRadius: 12,
                      alignItems: 'center',
                      opacity: isVisualizingOutfit ? 0.6 : 1,
                      flexDirection: 'row',
                      justifyContent: 'center',
                    }}
                  >
                    {isVisualizingOutfit && (
                      <ActivityIndicator
                        size="small"
                        color={colors.primaryForeground}
                        style={{ marginRight: 8 }}
                      />
                    )}
                    <Text style={{ color: colors.primaryForeground, fontWeight: '600', fontSize: 15 }}>
                      {isVisualizingOutfit ? 'Visualizing...' : 'Visualize'}
                    </Text>
                  </TouchableOpacity>
                )}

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

            {saveState === 'saved' && (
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
                      dismissOutfit();
                      setVisualizedImage(null);
                      resetSaveState();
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
                {outcomeRecorded ? (
                  <Text style={{ color: colors.mutedForeground, fontSize: 13, textAlign: 'center' }}>
                    {outcomeRecorded === 'wore' ? 'Marked as worn' : outcomeRecorded === 'tweaked' ? 'Marked as tweaked' : 'Passed'}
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

            {saveState === 'scheduled' && (
              <View style={{ gap: 8, alignItems: 'center' }}>
                <Text style={{ color: colors.foreground, fontWeight: '600', fontSize: 16 }}>
                  ✓ Scheduled for
                </Text>
                <Text style={{ color: colors.primary, fontWeight: '600', fontSize: 16 }}>
                  {scheduledDate === format(new Date(), 'yyyy-MM-dd')
                    ? `Today, ${format(new Date(), 'MMM d')}`
                    : scheduledDate
                      ? format(new Date(scheduledDate + 'T12:00:00'), 'EEE, MMM d')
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
            </ScrollView>
            </Animated.View>
          </GestureDetector>
        )}

        {/* Fit Preference Prompt Cards */}
        {fitPreferencePrompt && fitPreferencePrompt.options.length > 0 && (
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
    </View>
    </View>
  );
}
