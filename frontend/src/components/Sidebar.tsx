import React from 'react';
import { View, Text, TouchableOpacity, Modal, Pressable } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Camera, Grid, ShoppingBag, Sparkles, User, X } from 'lucide-react-native';
import Animated, { FadeIn, FadeOut, SlideInLeft, SlideOutLeft, withSpring, withTiming } from 'react-native-reanimated';
import { useSidebar } from '../navigation/RootNavigator';
import { MiraOrb } from './MiraOrb';

interface SidebarProps {
  visible: boolean;
  onClose: () => void;
  activeView: string;
  onNavigate: (view: string) => void;
}

export function Sidebar({ visible, onClose, activeView, onNavigate }: SidebarProps) {
  const { navigation } = useSidebar();
  const menuItems = [
    {
      id: 'Live',
      label: 'Mira Live',
      description: 'Real-time AI styling advice',
      icon: Camera,
    },
    {
      id: 'Closet',
      label: 'Closet',
      description: 'Browse & manage wardrobe',
      icon: Grid,
    },
    {
      id: 'OutfitLab',
      label: 'Outfit Lab',
      description: 'Create or generate outfits',
      icon: Sparkles,
    },
    {
      id: 'Mart',
      label: 'Mira Mart',
      description: 'Shop to fill wardrobe gaps',
      icon: ShoppingBag,
    },
    {
      id: 'Profile',
      label: 'You',
      description: 'Settings, preferences, stats',
      icon: User,
    },
  ];

  const handleNavigation = (screen: string) => {
    console.log('Navigating to:', screen);
    onNavigate(screen);
    onClose();
  };

  if (!visible) return null;

  return (
    <Modal
      visible={visible}
      transparent
      animationType="none"
      onRequestClose={onClose}
    >
      <View className="flex-1 flex-row">
        {/* Sidebar */}
        <Animated.View
          entering={SlideInLeft.duration(250).damping(20).stiffness(90)}
          exiting={SlideOutLeft.duration(250).damping(20).stiffness(90)}
          style={{ backgroundColor: '#F7F6F3' }}
          className="w-80 h-full"
        >
          <SafeAreaView className="flex-1">
            {/* Header */}
            <View style={{ borderBottomWidth: 1, borderBottomColor: '#E6E5E1' }} className="p-8">
              <View className="flex-row items-center justify-between mb-4">
                <View className="flex-row items-center gap-3">
                  <View style={{ transform: [{ scale: 0.6 }] }}>
                    <MiraOrb size="sm" state="idle" />
                  </View>
                  <Text className="text-2xl font-semibold text-[#0D0D0F]">Mira</Text>
                </View>
                <TouchableOpacity onPress={onClose} className="p-2">
                  <X size={24} color="#0D0D0F" />
                </TouchableOpacity>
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
                    style={{ minHeight: 80 }}
                    className={`p-5 rounded-2xl ${
                      isActive
                        ? 'bg-[#A2A7F2]/20 border-2 border-[#A2A7F2]'
                        : 'bg-white border-2 border-transparent'
                    }`}
                  >
                    <View className="flex-row items-center gap-4">
                      <View
                        className={`p-2.5 rounded-xl ${
                          isActive ? 'bg-[#A2A7F2]' : 'bg-[#E6E5E1]'
                        }`}
                      >
                        <Icon
                          size={20}
                          color={isActive ? '#F7F6F3' : '#1C1C20'}
                        />
                      </View>
                      <View className="flex-1">
                        <Text
                          className={`font-semibold mb-0.5 ${
                            isActive ? 'text-[#0D0D0F]' : 'text-[#0D0D0F]/80'
                          }`}
                        >
                          {item.label}
                        </Text>
                        <Text className="text-[#1C1C20]/60 text-sm">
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
          style={{ flex: 1, backgroundColor: 'rgba(0, 0, 0, 0.5)' }}
        >
          <Pressable 
            style={{ flex: 1 }}
            onPress={onClose}
          />
        </Animated.View>
      </View>
    </Modal>
  );
}
