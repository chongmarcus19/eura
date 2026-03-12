/**
 * BridgeOutfitCard — Editorial outfit display with transparent item images.
 * Items arranged by visual hierarchy: hero garment large, supporting smaller.
 * Tap an item to auto-swap (Eura picks replacement).
 * Scenario chips below for occasion changes.
 */

import React from 'react';
import { View, Text, TouchableOpacity, Image, ActivityIndicator, Dimensions } from 'react-native';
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
  onCommitLook?: () => void;
}

// Layer ordering for visual arrangement (top to bottom)
const LAYER_ORDER = ['outer', 'mid', 'base', 'under', 'full', 'bottom', 'feet', 'accent'];

// Hero layers get the largest tile
const HERO_LAYERS = new Set(['outer', 'full', 'base']);
// Supporting layers get medium tiles
const SUPPORT_LAYERS = new Set(['mid', 'under', 'bottom']);
// Small items
const SMALL_LAYERS = new Set(['feet', 'accent']);

function sortByLayer(items: BridgeOutfitItem[]): BridgeOutfitItem[] {
  return [...items].sort((a, b) => {
    const aRaw = LAYER_ORDER.indexOf(a.layer_position);
    const bRaw = LAYER_ORDER.indexOf(b.layer_position);
    const aIdx = aRaw === -1 ? 99 : aRaw;
    const bIdx = bRaw === -1 ? 99 : bRaw;
    return aIdx - bIdx;
  });
}

function getImageUrl(item: BridgeOutfitItem): string | null {
  if (!item.imageUrl) return null;
  // Use transparent=true for PNG with no background
  return `${API_BASE_URL}${item.imageUrl}?transparent=true`;
}

const { width: SCREEN_WIDTH } = Dimensions.get('window');
const CARD_PADDING = 16;
const CARD_INNER = SCREEN_WIDTH - 32 - (CARD_PADDING * 2); // px-4 outer + p-4 inner

/** Determine tile size based on layer and total item count */
function getTileSize(layer: string, totalItems: number): { width: number; height: number } {
  if (totalItems <= 2) {
    // 2 items: both get large tiles
    const w = (CARD_INNER - 12) / 2;
    return { width: w, height: w * 1.2 };
  }
  if (totalItems === 3) {
    // 3 items: hero full width, 2 side-by-side below
    if (HERO_LAYERS.has(layer)) {
      return { width: CARD_INNER * 0.55, height: CARD_INNER * 0.6 };
    }
    const w = (CARD_INNER - 12) / 2;
    return { width: w, height: w * 1.0 };
  }
  // 4-5 items: hero large, others smaller
  if (HERO_LAYERS.has(layer)) {
    return { width: CARD_INNER * 0.52, height: CARD_INNER * 0.6 };
  }
  if (SMALL_LAYERS.has(layer)) {
    const w = (CARD_INNER - 12) / 2.5;
    return { width: w, height: w * 1.0 };
  }
  // Support layers
  const w = (CARD_INNER - 12) / 2.2;
  return { width: w, height: w * 1.1 };
}

function ItemTile({
  item,
  isSwapping,
  disabled,
  tileSize,
  onPress,
}: {
  item: BridgeOutfitItem;
  isSwapping: boolean;
  disabled: boolean;
  tileSize: { width: number; height: number };
  onPress: () => void;
}) {
  const { colors } = useTheme();
  const imageUrl = getImageUrl(item);

  return (
    <TouchableOpacity
      onPress={onPress}
      disabled={disabled}
      activeOpacity={0.7}
      className="items-center"
    >
      <Animated.View
        layout={Layout.duration(300)}
        className="rounded-2xl overflow-hidden items-center justify-center"
        style={{
          width: tileSize.width,
          height: tileSize.height,
          backgroundColor: 'transparent',
          borderWidth: isSwapping ? 2 : 0,
          borderColor: colors.primary,
        }}
      >
        {isSwapping ? (
          <SkeletonBox
            width={tileSize.width * 0.85}
            height={tileSize.height * 0.85}
            borderRadius={12}
          />
        ) : imageUrl ? (
          <Image
            source={{
              uri: imageUrl,
              headers: {
                Authorization: `Bearer ${getAccessToken() ?? ''}`,
              },
            }}
            style={{ width: tileSize.width, height: tileSize.height }}
            resizeMode="contain"
          />
        ) : (
          <View
            className="items-center justify-center rounded-xl"
            style={{
              width: tileSize.width * 0.8,
              height: tileSize.height * 0.8,
              backgroundColor: colors.input,
            }}
          >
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
        style={{ color: colors.mutedForeground, maxWidth: tileSize.width }}
        numberOfLines={1}
      >
        {item.name || `${item.color} ${item.category}`}
      </Text>
    </TouchableOpacity>
  );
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
  onCommitLook,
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
              <SkeletonBox key={i} width={140} height={168} borderRadius={16} />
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

  // Split items into layout groups for editorial arrangement
  const heroItem = sortedItems.find(i => HERO_LAYERS.has(i.layer_position));
  const otherItems = sortedItems.filter(i => i !== heroItem);

  return (
    <Animated.View entering={FadeInUp.duration(500)} className="px-4 py-2">
      {/* Outfit card with editorial layout */}
      <View
        className="rounded-2xl p-4"
        style={{ backgroundColor: colors.secondary }}
      >
        {/* Editorial layout: hero item left/top, supporting items right/below */}
        <View className="flex-row flex-wrap justify-center items-start gap-2 mb-3">
          {/* Hero item — larger, prominent */}
          {heroItem && (
            <ItemTile
              item={heroItem}
              isSwapping={swappingItemId === heroItem.id}
              disabled={!!swappingItemId}
              tileSize={getTileSize(heroItem.layer_position, sortedItems.length)}
              onPress={() => onSwapItem(heroItem.id)}
            />
          )}
          {/* Supporting items — stacked vertically beside hero */}
          <View className="items-center gap-2" style={{ flex: 1 }}>
            {otherItems.map(item => (
              <ItemTile
                key={item.id}
                item={item}
                isSwapping={swappingItemId === item.id}
                disabled={!!swappingItemId}
                tileSize={getTileSize(item.layer_position, sortedItems.length)}
                onPress={() => onSwapItem(item.id)}
              />
            ))}
          </View>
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

      {/* Scenario chips + "This is the look" button */}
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

      {/* "This is the look" — appears after at least 1 interaction */}
      {interactionCount >= 1 && onCommitLook && (
        <Animated.View entering={FadeIn.duration(400)} className="items-center mt-4">
          <TouchableOpacity
            onPress={onCommitLook}
            disabled={!!swappingItemId || isRegenerating}
            className="rounded-full px-6 py-3"
            style={{ backgroundColor: colors.primary }}
          >
            <Text
              className="text-sm font-semibold"
              style={{ color: colors.primaryForeground }}
            >
              This is the look
            </Text>
          </TouchableOpacity>
        </Animated.View>
      )}
    </Animated.View>
  );
}
