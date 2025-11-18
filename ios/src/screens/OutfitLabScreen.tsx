import React, { useState, useEffect } from 'react';
import { View, Text, ScrollView, TouchableOpacity } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, Shuffle, Scan } from 'lucide-react-native';
import Animated, { FadeIn } from 'react-native-reanimated';
import { Button } from '../components/ui/Button';
import { useSidebar } from '../navigation/RootNavigator';

export function OutfitLabScreen() {
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const [activeTab, setActiveTab] = useState('build');

  useEffect(() => {
    setActiveScreen('OutfitLab');
  }, []);

  // Mock saved outfits
  const mockOutfits = [
    { id: 1, name: 'Office Chic', items: 3 },
    { id: 2, name: 'Weekend Casual', items: 4 },
    { id: 3, name: 'Date Night', items: 5 },
    { id: 4, name: 'Brunch Vibes', items: 3 },
  ];

  const tabs = [
    { value: 'build', label: 'Build' },
    { value: 'calendar', label: 'Calendar' },
    { value: 'saved', label: 'Saved' },
  ];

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
            <Text className="text-xl font-semibold text-[#0D0D0F]">Outfit Lab</Text>
            <View className="w-10" />
          </View>

          {/* Tabs */}
          <View className="flex-row bg-[#E6E5E1] rounded-2xl p-1">
            {tabs.map((tab) => (
              <TouchableOpacity
                key={tab.value}
                onPress={() => setActiveTab(tab.value)}
                className={`flex-1 py-2.5 rounded-xl ${
                  activeTab === tab.value ? 'bg-white' : ''
                }`}
              >
                <Text
                  className={`text-center font-medium ${
                    activeTab === tab.value ? 'text-[#0D0D0F]' : 'text-[#1C1C20]/60'
                  }`}
                >
                  {tab.label}
                </Text>
              </TouchableOpacity>
            ))}
          </View>
        </View>

        <ScrollView className="flex-1 px-4 pt-4" showsVerticalScrollIndicator={false}>
          {activeTab === 'build' && (
            <View className="gap-6 pb-8">
              {/* AI Tools */}
              <View className="flex-row gap-3">
                <TouchableOpacity className="flex-1 p-4 rounded-2xl bg-[#E6E5E1] border-2 border-[#E6E5E1]">
                  <Shuffle size={24} color="#1C1C20" style={{ alignSelf: 'center', marginBottom: 8 }} />
                  <Text className="text-[#0D0D0F] text-center font-medium">Random</Text>
                </TouchableOpacity>
                <TouchableOpacity className="flex-1 p-4 rounded-2xl bg-[#E6E5E1] border-2 border-[#E6E5E1]">
                  <Scan size={24} color="#1C1C20" style={{ alignSelf: 'center', marginBottom: 8 }} />
                  <Text className="text-[#0D0D0F] text-center font-medium">Visualize</Text>
                </TouchableOpacity>
              </View>

              {/* Build Area */}
              <View className="gap-4">
                <View className="flex-row items-center justify-between">
                  <Text className="text-lg font-semibold text-[#0D0D0F]">Your Outfit</Text>
                  <TouchableOpacity>
                    <Text className="text-[#A2A7F2] font-medium">Ask Mira</Text>
                  </TouchableOpacity>
                </View>

                <View className="border-2 border-dashed border-[#E6E5E1] rounded-2xl p-8 items-center">
                  <Text className="text-[#1C1C20]/60 mb-4">Start building your outfit</Text>
                  <Button className="rounded-full bg-[#A2A7F2] px-6">
                    <Text className="text-[#F7F6F3] font-semibold">Build Outfit</Text>
                  </Button>
                </View>
              </View>

              {/* Recent Items */}
              <View>
                <Text className="text-lg font-semibold text-[#0D0D0F] mb-3">Recent Items</Text>
                <View className="flex-row flex-wrap gap-2">
                  {[1, 2, 3, 4, 5, 6, 7, 8].map((item) => (
                    <View
                      key={item}
                      className="w-[23%] aspect-square rounded-xl bg-gradient-to-br from-[#E6E5E1] to-[#D1D0CC]"
                    />
                  ))}
                </View>
              </View>
            </View>
          )}

          {activeTab === 'calendar' && (
            <View className="gap-6 pb-8">
              <View className="bg-white rounded-2xl p-4 border border-[#E6E5E1]">
                <Text className="text-center text-[#0D0D0F] mb-4 font-semibold">November 2025</Text>
                <View className="gap-2">
                  <View className="flex-row justify-between">
                    {['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map((day) => (
                      <Text key={day} className="text-[#1C1C20]/60 w-10 text-center">
                        {day}
                      </Text>
                    ))}
                  </View>
                  {[...Array(5)].map((_, weekIndex) => (
                    <View key={weekIndex} className="flex-row justify-between">
                      {[...Array(7)].map((_, dayIndex) => {
                        const dayNum = weekIndex * 7 + dayIndex - 2;
                        return (
                          <TouchableOpacity
                            key={dayIndex}
                            className={`w-10 h-10 items-center justify-center rounded-full ${
                              dayNum === 15 ? 'bg-[#A2A7F2]' : ''
                            }`}
                          >
                            <Text
                              className={
                                dayNum === 15
                                  ? 'text-[#F7F6F3] font-semibold'
                                  : dayNum > 0 && dayNum <= 30
                                  ? 'text-[#0D0D0F]'
                                  : 'text-[#1C1C20]/30'
                              }
                            >
                              {dayNum > 0 && dayNum <= 30 ? dayNum : ''}
                            </Text>
                          </TouchableOpacity>
                        );
                      })}
                    </View>
                  ))}
                </View>
              </View>

              <View>
                <Text className="text-lg font-semibold text-[#0D0D0F] mb-3">Monday, November 17</Text>
                <View className="p-4 rounded-2xl border-2 border-dashed border-[#E6E5E1] items-center">
                  <Text className="text-[#1C1C20]/60 mb-4">No outfits scheduled for this day</Text>
                  <Button className="rounded-full bg-[#A2A7F2] px-6">
                    <Text className="text-[#F7F6F3] font-semibold">Schedule an Outfit</Text>
                  </Button>
                </View>
              </View>
            </View>
          )}

          {activeTab === 'saved' && (
            <View className="gap-3 pb-8">
              {mockOutfits.map((outfit, index) => (
                <Animated.View
                  key={outfit.id}
                  entering={FadeIn.delay(index * 100)}
                >
                  <TouchableOpacity className="p-4 rounded-2xl border-2 border-[#E6E5E1] bg-white">
                    <View className="flex-row items-center justify-between">
                      <View className="flex-1">
                        <Text className="text-[#0D0D0F] font-semibold mb-1">{outfit.name}</Text>
                        <Text className="text-[#1C1C20]/70">{outfit.items} items</Text>
                      </View>
                      <View className="flex-row gap-2">
                        {[1, 2, 3].map((i) => (
                          <View
                            key={i}
                            className="w-12 h-16 rounded-lg bg-gradient-to-br from-[#E6E5E1] to-[#D1D0CC]"
                          />
                        ))}
                      </View>
                    </View>
                  </TouchableOpacity>
                </Animated.View>
              ))}
            </View>
          )}
        </ScrollView>
      </SafeAreaView>
    </View>
  );
}
