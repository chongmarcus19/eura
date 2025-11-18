import React, { useState, useEffect } from 'react';
import { View, Text, ScrollView, TouchableOpacity } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, ChevronRight, Sparkles, Archive, Mic } from 'lucide-react-native';
import { Button } from '../components/ui/Button';
import { Switch } from '../components/ui/Switch';
import { useTheme } from '../theme/ThemeContext';
import { useSidebar } from '../navigation/RootNavigator';

export function ProfileScreen() {
  const { toggleTheme } = useTheme();
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const [voiceActivation, setVoiceActivation] = useState(true);
  const [darkMode, setDarkMode] = useState(false);
  const [notifications, setNotifications] = useState(true);

  useEffect(() => {
    setActiveScreen('Profile');
  }, []);

  const handleDarkModeToggle = (value: boolean) => {
    setDarkMode(value);
    toggleTheme();
  };

  return (
    <View className="flex-1 bg-[#F7F6F3]">
      <SafeAreaView className="flex-1">
        {/* Header */}
        <View className="px-4 py-3 border-b border-[#E6E5E1]">
          <View className="flex-row items-center justify-between">
            <TouchableOpacity 
              onPress={() => setSidebarVisible(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
            >
              <Menu color="#0D0D0F" size={24} />
            </TouchableOpacity>
            <Text className="text-xl font-semibold text-[#0D0D0F]">Profile</Text>
            <View className="w-10" />
          </View>
        </View>

        <ScrollView className="flex-1" showsVerticalScrollIndicator={false}>
          {/* Profile Header */}
          <View className="relative">
            <View className="h-32 bg-[#A2A7F2]" />
            <View className="absolute -bottom-12 left-0 right-0 items-center">
              <View className="w-24 h-24 rounded-full bg-[#A2A7F2] border-4 border-[#F7F6F3] items-center justify-center">
                <Text className="text-[#F7F6F3] text-2xl font-semibold">M</Text>
              </View>
            </View>
          </View>

          <View className="mt-16 px-6">
            <Text className="text-center text-[#0D0D0F] text-xl font-semibold mb-1">Mira User</Text>
            <Text className="text-center text-[#1C1C20]/70 mb-6">Fashion Enthusiast</Text>

            {/* Stats */}
            <View className="flex-row gap-4 mb-8">
              <View className="flex-1 text-center p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/20">
                <Text className="text-2xl text-[#0D0D0F] font-semibold mb-1 text-center">24</Text>
                <View className="flex-row items-center justify-center gap-1">
                  <Sparkles size={16} color="#1C1C20" />
                  <Text className="text-[#1C1C20]/70">Outfits</Text>
                </View>
              </View>
              <View className="flex-1 text-center p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/20">
                <Text className="text-2xl text-[#0D0D0F] font-semibold mb-1 text-center">48</Text>
                <View className="flex-row items-center justify-center gap-1">
                  <Archive size={16} color="#1C1C20" />
                  <Text className="text-[#1C1C20]/70">Items</Text>
                </View>
              </View>
            </View>

            {/* Style Summary */}
            <View className="mb-8 p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
              <Text className="text-[#0D0D0F] font-semibold mb-2">Style Summary</Text>
              <Text className="text-[#1C1C20]/70">
                Mira's learning your vibe — You love minimalist and classic styles with a preference for neutral colors and clean lines.
              </Text>
            </View>

            {/* App Settings */}
            <View className="mb-6">
              <Text className="text-[#0D0D0F] font-semibold mb-3">App Settings</Text>
              <View className="gap-2">
                <View className="flex-row items-center justify-between p-4 rounded-xl bg-[#E6E5E1]">
                  <Text className="text-[#0D0D0F] font-medium">Dark Mode</Text>
                  <Switch value={darkMode} onValueChange={handleDarkModeToggle} />
                </View>
                <View className="flex-row items-center justify-between p-4 rounded-xl bg-[#E6E5E1]">
                  <Text className="text-[#0D0D0F] font-medium">Notifications</Text>
                  <Switch value={notifications} onValueChange={setNotifications} />
                </View>
              </View>
            </View>

            {/* AI Features */}
            <View className="mb-6">
              <Text className="text-[#0D0D0F] font-semibold mb-3">AI Features</Text>
              <View className="gap-2">
                <View className="p-4 rounded-xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
                  <View className="flex-row items-center justify-between">
                    <View className="flex-row items-center gap-3 flex-1">
                      <Mic size={20} color="#A2A7F2" />
                      <View className="flex-1">
                        <Text className="text-[#0D0D0F] font-medium">Voice Activation</Text>
                        <Text className="text-[#1C1C20]/70 text-sm">Say "Hey Mira" to activate</Text>
                      </View>
                    </View>
                    <Switch value={voiceActivation} onValueChange={setVoiceActivation} />
                  </View>
                </View>
                <TouchableOpacity className="flex-row items-center justify-between p-4 rounded-xl bg-[#E6E5E1]">
                  <Text className="text-[#0D0D0F] font-medium">Manage Preferences</Text>
                  <ChevronRight size={20} color="#1C1C20" />
                </TouchableOpacity>
              </View>
            </View>

            {/* Privacy */}
            <View className="mb-6">
              <Text className="text-[#0D0D0F] font-semibold mb-3">Privacy</Text>
              <View className="gap-2">
                <TouchableOpacity className="flex-row items-center justify-between p-4 rounded-xl bg-[#E6E5E1]">
                  <Text className="text-[#0D0D0F] font-medium">Manage Data</Text>
                  <ChevronRight size={20} color="#1C1C20" />
                </TouchableOpacity>
                <TouchableOpacity className="flex-row items-center justify-between p-4 rounded-xl bg-[#E6E5E1]">
                  <Text className="text-[#0D0D0F] font-medium">Camera & Microphone</Text>
                  <ChevronRight size={20} color="#1C1C20" />
                </TouchableOpacity>
              </View>
            </View>

            {/* Edit Profile Button */}
            <Button className="w-full rounded-full bg-[#A2A7F2] h-12 mb-8">
              <Text className="text-[#F7F6F3] font-semibold">Edit Profile</Text>
            </Button>
          </View>
        </ScrollView>
      </SafeAreaView>
    </View>
  );
}
