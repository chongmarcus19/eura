/**
 * BridgeOutfitCard — Visual outfit display using mock closet item images.
 * Items arranged by layer. Tap an item to auto-swap (Eura picks replacement).
 * Scenario chips below for occasion changes.
 */

import React from 'react';
import { View, Text, TouchableOpacity, Image, ActivityIndicator } from 'react-native';
import Animated, { FadeIn, FadeInUp, FadeOut, Layout } from 'react-native-reanimated';
import { useTheme } from '../theme/ThemeContext';
import { SkeletonBox } from './Skeleton';
import type { BridgeOutfitItem } from '../services/api/bridge.service';
import { SCENARIO_OPTIONS } from '../hooks/usePostOnboardingBridge';
import { API_BASE_URL } from '../services/api/config';
import { getAccessToken } from '../services/api/client';

interface BridgeOutfitCardProps {
  items: BridgeOutfitItem[];
  euraComment: string | null;
  swappingItemId: string | null;
  isRegenerating: boolean;
  currentOccasion: string;
  interactionCount: number;
  onSwapItem: (itemId: string) => void;
  onChangeScenario: (occasion: string) => void;
}

// Layer ordering for visual arrangement (top to bottom)
const LAYER_ORDER = ['outer', 'mid', 'base', 'under', 'full', 'bottom', 'feet', 'accent'];

function sortByLayer(items: BridgeOutfitItem[]): BridgeOutfitItem[] {
  return [...items].sort((a, b) => {
    const aIdx = LAYER_ORDER.indexOf(a.layer_position) ?? 99;
    const bIdx = LAYER_ORDER.indexOf(b.layer_position) ?? 99;
    return aIdx - bIdx;
  });
}

function getImageUrl(item: BridgeOutfitItem): string | null {
  if (!item.imageUrl) return null;
  // imageUrl is a relative path like /closet/items/{id}/image
  return `${API_BASE_URL}${item.imageUrl}`;
}

export function BridgeOutfitCard({
  items,
  euraComment,
  swappingItemId,
  isRegenerating,
  currentOccasion,
  interactionCount,
  onSwapItem,
  onChangeScenario,
}: BridgeOutfitCardProps) {
  const { colors } = useTheme();
  const sortedItems = sortByLayer(items);

  // Filter scenario chips: don't show current occasion
  const availableScenarios = SCENARIO_OPTIONS.filter(
    s => s.occasion.toLowerCase() !== currentOccasion.toLowerCase()
  );

  if (isRegenerating) {
    return (
      <Animated.View entering={FadeIn.duration(300)} className="px-4 py-6">
        <View
          className="rounded-2xl p-6"
          style={{ backgroundColor: colors.secondary }}
        >
          {/* Skeleton outfit during regeneration */}
          <View className="flex-row flex-wrap justify-center gap-3 mb-4">
            {[1, 2, 3, 4].map(i => (
              <SkeletonBox key={i} width={140} height={140} borderRadius={12} />
            ))}
          </View>
          <View className="items-center">
            <ActivityIndicator size="small" color={colors.primary} />
            <Text
              className="text-sm mt-2"
              style={{ color: colors.mutedForeground }}
            >
              Restyling...
            </Text>
          </View>
        </View>
      </Animated.View>
    );
  }

  return (
    <Animated.View entering={FadeInUp.duration(500)} className="px-4 py-2">
      {/* Outfit items grid */}
      <View
        className="rounded-2xl p-4"
        style={{ backgroundColor: colors.secondary }}
      >
        <View className="flex-row flex-wrap justify-center gap-3 mb-4">
          {sortedItems.map(item => {
            const isSwapping = swappingItemId === item.id;
            const imageUrl = getImageUrl(item);

            return (
              <TouchableOpacity
                key={item.id}
                onPress={() => onSwapItem(item.id)}
                disabled={!!swappingItemId}
                activeOpacity={0.7}
                className="items-center"
              >
                <Animated.View
                  layout={Layout.duration(300)}
                  className="rounded-xl overflow-hidden"
                  style={{
                    width: 140,
                    height: 140,
                    backgroundColor: colors.input,
                    borderWidth: isSwapping ? 2 : 0,
                    borderColor: colors.primary,
                  }}
                >
                  {isSwapping ? (
                    <View className="flex-1 items-center justify-center">
                      <SkeletonBox width={120} height={120} borderRadius={8} />
                    </View>
                  ) : imageUrl ? (
                    <Image
                      source={{
                        uri: imageUrl,
                        headers: {
                          Authorization: `Bearer ${getAccessToken()}`,
                        },
                      }}
                      className="w-full h-full"
                      resizeMode="cover"
                    />
                  ) : (
                    <View className="flex-1 items-center justify-center">
                      <Text
                        className="text-xs text-center px-2"
                        style={{ color: colors.mutedForeground }}
                      >
                        {item.name || item.category}
                      </Text>
                    </View>
                  )}
                </Animated.View>
                <Text
                  className="text-xs mt-1 text-center"
                  style={{ color: colors.mutedForeground }}
                  numberOfLines={1}
                >
                  {item.name || `${item.color} ${item.category}`}
                </Text>
              </TouchableOpacity>
            );
          })}
        </View>

        {/* Eura comment */}
        {euraComment && (
          <Animated.View entering={FadeIn.duration(400)} className="mb-3">
            <Text
              className="text-base italic text-center px-4"
              style={{ color: colors.foreground }}
            >
              "{euraComment}"
            </Text>
          </Animated.View>
        )}

        {/* Tap hint — disappears after first interaction */}
        {interactionCount === 0 && (
          <Animated.Text
            exiting={FadeOut.duration(400)}
            className="text-xs text-center mb-3"
            style={{ color: colors.mutedForeground, opacity: 0.6 }}
          >
            Tap any item to swap it
          </Animated.Text>
        )}
      </View>

      {/* Scenario chips */}
      <View className="flex-row justify-center flex-wrap gap-2 mt-3">
        {availableScenarios.map(scenario => (
          <TouchableOpacity
            key={scenario.occasion}
            onPress={() => onChangeScenario(scenario.occasion)}
            disabled={!!swappingItemId || isRegenerating}
            className="rounded-full px-4 py-2"
            style={{
              backgroundColor: colors.secondary,
              borderWidth: 1,
              borderColor: colors.border,
            }}
          >
            <Text
              className="text-sm font-medium"
              style={{ color: colors.foreground }}
            >
              {scenario.label}
            </Text>
          </TouchableOpacity>
        ))}
      </View>
    </Animated.View>
  );
}
