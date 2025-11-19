import React, { useState, useEffect, useRef } from 'react';
import { View, Text, Pressable, ScrollView, TouchableOpacity } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, Mic, MicOff, Video, X } from 'lucide-react-native';
import Animated, { FadeIn, FadeOut, SlideInDown, SlideOutDown } from 'react-native-reanimated';
import { MiraOrb } from '../components/MiraOrb';
import { Button } from '../components/ui/Button';
import { useTheme } from '../theme/ThemeContext';
import { LinearGradient } from 'expo-linear-gradient';
import { useSidebar } from '../navigation/RootNavigator';

interface Message {
  role: 'user' | 'mira';
  text: string;
}

export function LiveScreen() {
  const { colors, colorScheme } = useTheme();
  const sidebarContext = useSidebar();
  const { setSidebarVisible, setActiveScreen } = sidebarContext;
  const [orbState, setOrbState] = useState<'idle' | 'listening' | 'thinking'>('idle');
  const [isConversing, setIsConversing] = useState(false);
  const [conversation, setConversation] = useState<Message[]>([]);
  const [isMuted, setIsMuted] = useState(false);
  const [showGreeting, setShowGreeting] = useState(true);
  const [audioLevel, setAudioLevel] = useState(0);

  useEffect(() => {
    setActiveScreen('Live');
    console.log('LiveScreen mounted, sidebar context:', sidebarContext);
  }, []);

  const handleAskMira = () => {
    if (isConversing) {
      setIsConversing(false);
      setOrbState('idle');
      setConversation([]);
      return;
    }

    setOrbState('listening');
    setIsConversing(true);

    // Simulate listening
    setTimeout(() => {
      setOrbState('thinking');
      const mockQueries = [
        'How does my outfit look?',
        'What should I wear to a wedding?',
        'Can you suggest something casual?',
        'Help me match this top',
      ];
      const randomQuery = mockQueries[Math.floor(Math.random() * mockQueries.length)];
      setConversation([{ role: 'user', text: randomQuery }]);
    }, 2000);

    // Simulate Mira's response
    setTimeout(() => {
      setOrbState('idle');
      const mockResponses = [
        "Your outfit looks great! The colors complement each other nicely. You might want to add a statement necklace to elevate the look.",
        "For a wedding, I'd suggest a midi dress in a jewel tone. Would you like me to show you some options from your closet?",
        "Let's go casual chic! I'm thinking your white tee with those blue jeans and a blazer. Want to try it?",
        "That top would look amazing with your black pants. Add some gold accessories for a polished finish!",
      ];
      const randomResponse = mockResponses[Math.floor(Math.random() * mockResponses.length)];
      setConversation((prev) => [...prev, { role: 'mira', text: randomResponse }]);

      // End conversation after response
      setTimeout(() => {
        setIsConversing(false);
        setConversation([]);
      }, 5000);
    }, 4000);
  };

  const toggleMute = () => {
    setIsMuted(!isMuted);
  };

  return (
    <View className="flex-1 bg-[#1C1C20]">
      {/* Mock Camera Preview */}
      <LinearGradient
        colors={['#1C1C20', '#0D0D0F', '#1C1C20']}
        style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 }}
      />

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

        {/* Bottom Controls */}
        <View className="absolute bottom-0 left-0 right-0 pb-16 pt-24 z-10">
          <LinearGradient
            colors={['rgba(13, 13, 15, 0)', 'rgba(13, 13, 15, 0.8)']}
            style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 }}
          />

          {/* Help Text */}
          {!isConversing && !showGreeting && (
            <Text className="text-center text-[#E6E5E1]/70 mb-8 px-6">
              {!isMuted
                ? 'Tap the orb or say "Hey Mira" to start a conversation'
                : 'Tap the orb to get styling advice'}
            </Text>
          )}

          {isConversing && (
            <Text className="text-center text-[#E6E5E1]/50 mb-6 px-6">
              Tap the orb to stop
            </Text>
          )}

          {/* Mira Orb */}
          <View className="items-center">
            <MiraOrb
              state={orbState}
              size="lg"
              onPress={handleAskMira}
              audioLevel={audioLevel}
            />
          </View>
        </View>
      </SafeAreaView>
    </View>
  );
}
