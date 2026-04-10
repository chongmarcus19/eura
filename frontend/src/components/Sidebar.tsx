import React from "react";
import { View, Text, TouchableOpacity, Modal, Pressable } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Camera, Grid, ShoppingBag, Sparkles, User } from "lucide-react-native";
import Animated, {
  FadeIn,
  FadeOut,
  SlideInLeft,
  SlideOutLeft,
  withSpring,
  withTiming,
} from "react-native-reanimated";
import { useSidebar } from "../navigation/RootNavigator";
import { useTheme } from "../theme/ThemeContext";
import { MiraOrb } from "./MiraOrb";
import { withAlpha } from "../utils/withAlpha";

interface SidebarProps {
  visible: boolean;
  onClose: () => void;
  activeView: string;
  onNavigate: (view: string) => void;
}

export function Sidebar({ visible, onClose, activeView, onNavigate }: SidebarProps) {
  const { navigation } = useSidebar();
  const { colors } = useTheme();
  const menuItems = [
    {
      id: "Live",
      label: "Eura",
      description: "Voice & text AI styling",
      icon: Camera,
    },
    {
      id: "Closet",
      label: "Closet",
      description: "Browse & manage wardrobe",
      icon: Grid,
    },
    {
      id: "OutfitLab",
      label: "Outfit Lab",
      description: "Create or generate outfits",
      icon: Sparkles,
    },
    {
      id: "Mart",
      label: "Eura Mart",
      description: "Shop to fill wardrobe gaps",
      icon: ShoppingBag,
    },
    {
      id: "Profile",
      label: "You",
      description: "Settings, preferences, stats",
      icon: User,
    },
  ];

  const handleNavigation = (screen: string) => {
    onNavigate(screen);
    onClose();
  };

  if (!visible) return null;

  return (
    <Modal visible={visible} transparent animationType="none" onRequestClose={onClose}>
      <View className="flex-1 flex-row">
        {/* Sidebar */}
        <Animated.View
          entering={SlideInLeft.duration(250).damping(20).stiffness(90)}
          exiting={SlideOutLeft.duration(250).damping(20).stiffness(90)}
          style={{ backgroundColor: colors.background }}
          className="w-80 h-full"
        >
          <SafeAreaView className="flex-1">
            {/* Header */}
            <View
              style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
              className="p-8"
            >
              <View className="flex-row items-center mb-4 gap-3">
                <View style={{ transform: [{ scale: 0.6 }] }}>
                  <MiraOrb size="sm" state="idle" />
                </View>
                <Text style={{ color: colors.foreground }} className="text-2xl font-semibold">
                  Eura
                </Text>
              </View>
            </View>

            {/* Menu Items */}
            <View className="flex-1 p-6 gap-3">
              {menuItems.map((item) => {
                const Icon = item.icon;
                const isActive = activeView === item.id;

                return (
                  <TouchableOpacity
                    key={item.id}
                    onPress={() => handleNavigation(item.id)}
                    accessibilityRole="button"
                    accessibilityLabel={`${item.label}, ${item.description}`}
                    accessibilityState={{ selected: isActive }}
                    style={{
                      minHeight: 80,
                      backgroundColor: isActive
                        ? withAlpha(colors.primary, 0.13)
                        : colors.secondary,
                      borderWidth: 2,
                      borderColor: isActive ? colors.primary : "transparent",
                    }}
                    className="p-5 rounded-2xl"
                  >
                    <View className="flex-row items-center gap-4">
                      <View
                        style={{
                          backgroundColor: isActive ? colors.primary : colors.border,
                        }}
                        className="p-2.5 rounded-xl"
                      >
                        <Icon
                          size={20}
                          color={isActive ? colors.primaryForeground : colors.foreground}
                        />
                      </View>
                      <View className="flex-1">
                        <Text
                          style={{ color: colors.foreground, opacity: isActive ? 1 : 0.8 }}
                          className="font-semibold mb-0.5"
                        >
                          {item.label}
                        </Text>
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">
                          {item.description}
                        </Text>
                      </View>
                    </View>
                  </TouchableOpacity>
                );
              })}
            </View>
          </SafeAreaView>
        </Animated.View>

        {/* Backdrop */}
        <Animated.View
          entering={FadeIn.duration(250)}
          exiting={FadeOut.duration(25)}
          style={{ flex: 1, backgroundColor: "rgba(0, 0, 0, 0.5)" }}
        >
          <Pressable
            style={{ flex: 1 }}
            onPress={onClose}
            accessibilityRole="button"
            accessibilityLabel="Close sidebar"
          />
        </Animated.View>
      </View>
    </Modal>
  );
}
