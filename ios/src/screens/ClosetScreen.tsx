import React, { useState, useEffect } from 'react';
import { View, Text, ScrollView, TouchableOpacity, Pressable } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, Filter, Heart, Plus } from 'lucide-react-native';
import Animated, { FadeIn } from 'react-native-reanimated';
import { Button } from '../components/ui/Button';
import { useSidebar } from '../navigation/RootNavigator';

export function ClosetScreen() {
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const [activeTab, setActiveTab] = useState('all');
  const [sortBy, setSortBy] = useState('recent');
  const [favorites, setFavorites] = useState<number[]>([]);

  useEffect(() => {
    setActiveScreen('Closet');
  }, []);

  // Mock closet items
  const mockItems = [
    { id: 1, name: 'Black Blazer', category: 'outerwear', color: 'Black' },
    { id: 2, name: 'White Tee', category: 'tops', color: 'White' },
    { id: 3, name: 'Blue Jeans', category: 'bottoms', color: 'Blue' },
    { id: 4, name: 'Floral Dress', category: 'dresses', color: 'Pink' },
    { id: 5, name: 'Leather Jacket', category: 'outerwear', color: 'Brown' },
    { id: 6, name: 'Silk Blouse', category: 'tops', color: 'Beige' },
    { id: 7, name: 'Wide Pants', category: 'bottoms', color: 'Gray' },
    { id: 8, name: 'Sneakers', category: 'accessories', color: 'White' },
  ];

  const tabs = [
    { value: 'all', label: 'All' },
    { value: 'tops', label: 'Tops' },
    { value: 'dresses', label: 'Dresses' },
    { value: 'bottoms', label: 'Bottoms' },
  ];

  const filteredItems = activeTab === 'all'
    ? mockItems
    : mockItems.filter((item) => item.category === activeTab);

  const toggleFavorite = (itemId: number) => {
    if (favorites.includes(itemId)) {
      setFavorites(favorites.filter((id) => id !== itemId));
    } else {
      setFavorites([...favorites, itemId]);
    }
  };

  return (
    <View className="flex-1 bg-[#F7F6F3]">
      <SafeAreaView className="flex-1">
        {/* Header */}
        <View className="px-4 py-3 border-b border-[#E6E5E1]">
          <View className="flex-row items-center justify-between mb-4">
            <TouchableOpacity 
              onPress={() => setSidebarVisible(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
            >
              <Menu color="#0D0D0F" size={24} />
            </TouchableOpacity>
            <Text className="text-xl font-semibold text-[#0D0D0F]">Closet</Text>
            <Button variant="ghost" size="icon" className="rounded-full">
              <Filter color="#0D0D0F" size={20} />
            </Button>
          </View>

          {/* Tabs */}
          <ScrollView horizontal showsHorizontalScrollIndicator={false} className="mb-4">
            <View className="flex-row gap-2">
              {tabs.map((tab) => (
                <TouchableOpacity
                  key={tab.value}
                  onPress={() => setActiveTab(tab.value)}
                  className={`px-5 py-2.5 rounded-full ${
                    activeTab === tab.value
                      ? 'bg-[#A2A7F2]'
                      : 'bg-[#E6E5E1]'
                  }`}
                >
                  <Text
                    className={`font-medium ${
                      activeTab === tab.value ? 'text-[#F7F6F3]' : 'text-[#0D0D0F]'
                    }`}
                  >
                    {tab.label}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
          </ScrollView>

          {/* Sort Dropdown */}
          <TouchableOpacity className="p-4 rounded-xl border border-[#E6E5E1] bg-white">
            <Text className="text-[#0D0D0F]">
              {sortBy === 'recent' ? 'Recently Worn' : 'Sort by'}
            </Text>
          </TouchableOpacity>
        </View>

        {/* Grid */}
        <ScrollView className="flex-1 px-4 pt-4" showsVerticalScrollIndicator={false}>
          <View className="flex-row flex-wrap justify-between pb-20">
            {filteredItems.map((item, index) => (
              <Animated.View
                key={item.id}
                entering={FadeIn.delay(index * 50)}
                className="w-[48%] mb-4"
              >
                <View className="aspect-[4/5] rounded-2xl bg-gradient-to-br from-[#E6E5E1] to-[#D1D0CC] items-center justify-center overflow-hidden">
                  <Text className="text-[#1C1C20]/40 text-center px-2">{item.name}</Text>
                </View>
                <Pressable
                  onPress={() => toggleFavorite(item.id)}
                  className="absolute top-3 right-3 p-2 rounded-full bg-white/90 shadow-sm"
                >
                  <Heart
                    size={16}
                    color={favorites.includes(item.id) ? '#A2A7F2' : '#1C1C20'}
                    fill={favorites.includes(item.id) ? '#A2A7F2' : 'transparent'}
                  />
                </Pressable>
                <View className="mt-2">
                  <Text className="text-[#0D0D0F] font-medium">{item.name}</Text>
                  <Text className="text-[#1C1C20]/70 text-sm">{item.color}</Text>
                </View>
              </Animated.View>
            ))}
          </View>
        </ScrollView>

        {/* Floating Add Button */}
        <Animated.View
          entering={FadeIn.delay(300)}
          className="absolute bottom-6 right-6"
        >
          <TouchableOpacity className="w-14 h-14 rounded-full bg-[#A2A7F2] items-center justify-center shadow-lg">
            <Plus size={24} color="#F7F6F3" />
          </TouchableOpacity>
        </Animated.View>
      </SafeAreaView>
    </View>
  );
}
