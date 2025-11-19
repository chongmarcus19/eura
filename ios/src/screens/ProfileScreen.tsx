import React, { useState, useEffect } from 'react';
import { View, Text, ScrollView, TouchableOpacity } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, ChevronRight, Sparkles, Archive, Mic } from 'lucide-react-native';
import { Button } from '../components/ui/Button';
import { Switch } from '../components/ui/Switch';
import { useTheme } from '../theme/ThemeContext';
import { useSidebar } from '../navigation/RootNavigator';

export function ProfileScreen() {
  const { toggleTheme, colorScheme, colors } = useTheme();
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const [voiceActivation, setVoiceActivation] = useState(true);
  const [notifications, setNotifications] = useState(true);

  useEffect(() => {
    setActiveScreen('Profile');
  }, []);

  const darkMode = colorScheme === 'dark';

  const handleDarkModeToggle = (value: boolean) => {
    toggleTheme();
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView className="flex-1">
        {/* Header */}
        <View style={{ borderBottomWidth: 1, borderBottomColor: colors.border }} className="px-4 py-3">
          <View className="flex-row items-center justify-between">
            <TouchableOpacity 
              onPress={() => setSidebarVisible(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
            >
              <Menu color={colors.foreground} size={24} />
            </TouchableOpacity>
            <Text style={{ color: colors.foreground }} className="text-xl font-semibold">Profile</Text>
            <View className="w-10" />
          </View>
        </View>

        <ScrollView className="flex-1" showsVerticalScrollIndicator={false}>
          {/* Profile Header */}
          <View className="relative">
            <View style={{ backgroundColor: colors.primary }} className="h-32" />
            <View className="absolute -bottom-12 left-0 right-0 items-center">
              <View
                style={{
                  backgroundColor: colors.primary,
                  borderColor: colors.background,
                }}
                className="w-24 h-24 rounded-full border-4 items-center justify-center"
              >
                <Text style={{ color: colors.primaryForeground }} className="text-2xl font-semibold">M</Text>
              </View>
            </View>
          </View>

          <View className="mt-16 px-6">
            <Text style={{ color: colors.foreground }} className="text-center text-xl font-semibold mb-1">Mira User</Text>
            <Text style={{ color: colors.mutedForeground }} className="text-center mb-6">Fashion Enthusiast</Text>

            {/* Stats */}
            <View className="flex-row gap-4 mb-8">
              <View
                style={{
                  backgroundColor: `${colors.primary}20`,
                  borderWidth: 1,
                  borderColor: `${colors.primary}40`,
                }}
                className="flex-1 text-center p-5 rounded-2xl"
              >
                <Text style={{ color: colors.foreground }} className="text-2xl font-semibold mb-1 text-center">24</Text>
                <View className="flex-row items-center justify-center gap-1">
                  <Sparkles size={16} color={colors.foreground} />
                  <Text style={{ color: colors.mutedForeground }}>Outfits</Text>
                </View>
              </View>
              <View
                style={{
                  backgroundColor: `${colors.primary}20`,
                  borderWidth: 1,
                  borderColor: `${colors.primary}40`,
                }}
                className="flex-1 text-center p-5 rounded-2xl"
              >
                <Text style={{ color: colors.foreground }} className="text-2xl font-semibold mb-1 text-center">48</Text>
                <View className="flex-row items-center justify-center gap-1">
                  <Archive size={16} color={colors.foreground} />
                  <Text style={{ color: colors.mutedForeground }}>Items</Text>
                </View>
              </View>
            </View>

            {/* Style Summary */}
            <View
              style={{
                backgroundColor: `${colors.primary}20`,
                borderWidth: 1,
                borderColor: `${colors.primary}40`,
              }}
              className="mb-8 p-5 rounded-2xl"
            >
              <Text style={{ color: colors.foreground }} className="font-semibold mb-2">Style Summary</Text>
              <Text style={{ color: colors.mutedForeground }}>
                Mira's learning your vibe — You love minimalist and classic styles with a preference for neutral colors and clean lines.
              </Text>
            </View>

            {/* App Settings */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">App Settings</Text>
              <View className="gap-2">
                <View
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Dark Mode</Text>
                  <Switch value={darkMode} onValueChange={handleDarkModeToggle} />
                </View>
                <View
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Notifications</Text>
                  <Switch value={notifications} onValueChange={setNotifications} />
                </View>
              </View>
            </View>

            {/* AI Features */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">AI Features</Text>
              <View className="gap-2">
                <View
                  style={{
                    backgroundColor: `${colors.primary}20`,
                    borderWidth: 1,
                    borderColor: `${colors.primary}40`,
                  }}
                  className="p-4 rounded-xl"
                >
                  <View className="flex-row items-center justify-between">
                    <View className="flex-row items-center gap-3 flex-1">
                      <Mic size={20} color={colors.primary} />
                      <View className="flex-1">
                        <Text style={{ color: colors.foreground }} className="font-medium">Voice Activation</Text>
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">Say "Hey Mira" to activate</Text>
                      </View>
                    </View>
                    <Switch value={voiceActivation} onValueChange={setVoiceActivation} />
                  </View>
                </View>
                <TouchableOpacity
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Manage Preferences</Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
              </View>
            </View>

            {/* Privacy */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">Privacy</Text>
              <View className="gap-2">
                <TouchableOpacity
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Manage Data</Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
                <TouchableOpacity
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Camera & Microphone</Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
              </View>
            </View>

            {/* Edit Profile Button */}
            <TouchableOpacity
              style={{ backgroundColor: colors.primary }}
              className="w-full rounded-full h-12 mb-8 items-center justify-center"
            >
              <Text style={{ color: colors.primaryForeground }} className="font-semibold">Edit Profile</Text>
            </TouchableOpacity>
          </View>
        </ScrollView>
      </SafeAreaView>
    </View>
  );
}
