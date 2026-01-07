import React, { useState, useEffect, useRef } from 'react';
import { View, Text, Pressable, ScrollView, TouchableOpacity, ActivityIndicator } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, Mic, MicOff, Video, VideoOff, X, Phone, PhoneOff } from 'lucide-react-native';
import Animated, { FadeIn, FadeOut, SlideInDown, SlideOutDown } from 'react-native-reanimated';
import { MiraOrb } from '../components/MiraOrb';
import { Button } from '../components/ui/Button';
import { useTheme } from '../theme/ThemeContext';
import { LinearGradient } from 'expo-linear-gradient';
import { useSidebar } from '../navigation/RootNavigator';
import { useLiveKit, ConnectionStatus, AgentState } from '../hooks/useLiveKit';
// import { VideoView } from '@livekit/react-native';  // TODO: Re-enable for native builds

interface Message {
  role: 'user' | 'mira';
  text: string;
}

export function LiveScreen() {
  const { colors, colorScheme } = useTheme();
  const sidebarContext = useSidebar();
  const { setSidebarVisible, setActiveScreen } = sidebarContext;
  const [showGreeting, setShowGreeting] = useState(true);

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
    connect,
    disconnect,
    audioLevel,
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
  }, []);

  const handleConnect = async () => {
    if (connectionStatus === 'connected') {
      await disconnect();
    } else {
      await connect();
      setShowGreeting(false);
    }
  };

  // Get local video track for preview
  const localVideoTrack = localParticipant?.getTrackPublications()
    .find((pub) => pub.track?.kind === 'video')?.track;

  return (
    <View className="flex-1 bg-[#1C1C20]">
      {/* Camera Preview - shows local video when connected */}
      {/* TODO: Re-enable VideoView when LiveKit is properly configured
      {connectionStatus === 'connected' && localVideoTrack ? (
        <VideoView
          videoTrack={localVideoTrack}
          style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 }}
          mirror={true}
        />
      ) : (
      */}
        <LinearGradient
          colors={['#1C1C20', '#0D0D0F', '#1C1C20']}
          style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 }}
        />
      {/* )} */}

      <SafeAreaView className="flex-1">
        {/* Menu Button */}
        <View style={{ position: 'absolute', top: 60, left: 16, zIndex: 9999 }}>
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
              className="bg-[#F7F6F3] rounded-3xl p-10 shadow-2xl border border-[#E6E5E1] mx-6"
            >
              <Pressable
                onPress={() => setShowGreeting(false)}
                className="absolute top-6 right-6"
              >
                <X color="#1C1C20" size={20} />
              </Pressable>

              <Text className="text-2xl font-semibold text-[#0D0D0F] mb-3 text-center">
                Hi, I'm Mira
              </Text>
              <Text className="text-[#1C1C20] mb-8 text-center">
                Your AI fashion stylist, ready to help you look amazing every day
              </Text>

              <View className="items-center gap-5">
                <View className="flex-row items-center gap-2 px-5 py-3 rounded-full bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
                  <Mic color="#A2A7F2" size={16} />
                  <Text className="text-[#0D0D0F]">
                    Tap the orb to start
                  </Text>
                </View>

                <TouchableOpacity
                  onPress={() => setShowGreeting(false)}
                  className="w-full rounded-full h-12 bg-[#A2A7F2] items-center justify-center shadow-lg"
                >
                  <Text className="text-[#F7F6F3] font-semibold">Get Started</Text>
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
                      ? 'bg-[#E6E5E1] rounded-tr-sm'
                      : 'bg-[#A2A7F2] rounded-tl-sm'
                  }`}
                >
                  <Text
                    className={
                      message.role === 'user'
                        ? 'text-[#0D0D0F]'
                        : 'text-[#F7F6F3]'
                    }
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
              <Text className="text-[#E6E5E1]/70 mt-2">Connecting to Mira...</Text>
            </View>
          )}

          {/* Help Text */}
          {connectionStatus === 'disconnected' && !showGreeting && (
            <Text className="text-center text-[#E6E5E1]/70 mb-8 px-6">
              Tap the orb to connect with Mira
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

          {/* Media Controls - show when connected */}
          {connectionStatus === 'connected' && (
            <Animated.View 
              entering={FadeIn}
              className="flex-row justify-center gap-4 mt-6"
            >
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

              <TouchableOpacity
                onPress={disconnect}
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: 24,
                  backgroundColor: 'rgba(239, 68, 68, 0.8)',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <PhoneOff color="#F7F6F3" size={24} />
              </TouchableOpacity>
            </Animated.View>
          )}
        </View>
      </SafeAreaView>
    </View>
  );
}
