import { AppText as Text } from "./ui/AppText";
/**
 * BridgeOutfitCard — Editorial outfit display with transparent item images.
 * Items arranged by visual hierarchy: hero garment large, supporting smaller.
 * Tap an item to auto-swap (Eura picks replacement).
 * Scenario chips below for occasion changes.
 */

import React from "react";
import { View, TouchableOpacity, Image, Dimensions } from "react-native";
import Animated, { FadeIn, FadeInUp, FadeOut, Layout } from "react-native-reanimated";
import { useTheme } from "../theme/ThemeContext";
import type { BridgeOutfitItem } from "../services/api/bridge.service";
import { SCENARIO_OPTIONS } from "../hooks/usePostOnboardingBridge";
import { API_BASE_URL } from "../services/api/config";
import { getAccessToken } from "../services/api/client";
import { HangerLoader } from "./ui/HangerLoader";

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
const LAYER_ORDER = ["outer", "mid", "base", "under", "full", "bottom", "feet", "accent"];

// Hero layers get the largest tile
const HERO_LAYERS = new Set(["outer", "full", "base"]);
// Supporting layers get medium tiles
const SUPPORT_LAYERS = new Set(["mid", "under", "bottom"]);
// Small items
const SMALL_LAYERS = new Set(["feet", "accent"]);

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

const { width: SCREEN_WIDTH } = Dimensions.get("window");
const CARD_PADDING = 16;
const CARD_INNER = SCREEN_WIDTH - 32 - CARD_PADDING * 2; // px-4 outer + p-4 inner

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
          backgroundColor: "transparent",
        }}
      >
        {imageUrl ? (
          <View>
            <Image
              source={{
                uri: imageUrl,
                ...(imageUrl?.includes("s3.")
                  ? {}
                  : { headers: { Authorization: `Bearer ${getAccessToken() ?? ""}` } }),
              }}
              style={{
                width: tileSize.width,
                height: tileSize.height,
                opacity: isSwapping ? 0.3 : 1,
              }}
              resizeMode="contain"
            />
            {isSwapping && (
              <View
                style={{
                  position: "absolute",
                  top: 0,
                  left: 0,
                  right: 0,
                  bottom: 0,
                  alignItems: "center",
                  justifyContent: "center",
                }}
              >
                <HangerLoader size={20} color={colors.primary} />
              </View>
            )}
          </View>
        ) : (
          <View
            className="items-center justify-center rounded-xl"
            style={{
              width: tileSize.width * 0.8,
              height: tileSize.height * 0.8,
              backgroundColor: colors.input,
            }}
          >
            <Text className="text-xs text-center px-2" style={{ color: colors.mutedForeground }}>
              {item.name || item.category}
            </Text>
          </View>
        )}
      </Animated.View>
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
    (s) => s.occasion.toLowerCase() !== currentOccasion.toLowerCase(),
  );

  // No early return for isRegenerating — we render the current outfit dimmed below

  // Split items: left column = 1 top + bottom + shoes (max 3)
  // Right column = extra layers (outer/mid when there's already a base) + accessories
  const TOP_LAYERS = new Set(["base", "full"]); // primary top
  const LAYERING_LAYERS = new Set(["outer", "mid", "under"]); // extra layers → right column
  const BOTTOM_LAYERS = new Set(["bottom"]);
  const FEET_LAYERS = new Set(["feet"]);

  const primaryTopItems = sortedItems.filter((i) => TOP_LAYERS.has(i.layer_position));
  const layeringItems = sortedItems.filter((i) => LAYERING_LAYERS.has(i.layer_position));
  const bottomItems = sortedItems.filter((i) => BOTTOM_LAYERS.has(i.layer_position));
  const shoeItems = sortedItems.filter((i) => FEET_LAYERS.has(i.layer_position));
  const pureAccessories = sortedItems.filter(
    (i) =>
      !TOP_LAYERS.has(i.layer_position) &&
      !LAYERING_LAYERS.has(i.layer_position) &&
      !BOTTOM_LAYERS.has(i.layer_position) &&
      !FEET_LAYERS.has(i.layer_position),
  );

  // If no primary top but we have layering, promote the first layering piece to left column
  let leftTopItems = primaryTopItems;
  let rightLayeringItems = layeringItems;
  if (leftTopItems.length === 0 && rightLayeringItems.length > 0) {
    leftTopItems = [rightLayeringItems[0]];
    rightLayeringItems = rightLayeringItems.slice(1);
  }

  const garmentItems = [...leftTopItems, ...bottomItems, ...shoeItems];
  const accessoryItems = [...rightLayeringItems, ...pureAccessories];

  // Proportional sizing mirroring collage layout
  const hasAccessories = accessoryItems.length > 0;
  const garmentColWidth = hasAccessories ? CARD_INNER * 0.62 : CARD_INNER * 0.75;

  // Tops: tallest (like collage hero), bottoms: medium, shoes: compact
  const getGarmentTileSize = (layer: string) => {
    if (TOP_LAYERS.has(layer)) {
      return { width: garmentColWidth, height: garmentColWidth * 1.0 };
    }
    if (BOTTOM_LAYERS.has(layer)) {
      return { width: garmentColWidth, height: garmentColWidth * 0.8 };
    }
    // shoes
    return { width: garmentColWidth * 0.7, height: garmentColWidth * 0.55 };
  };

  // Accessory column
  const accessoryTileWidth = CARD_INNER * 0.32;
  const accessoryTileHeight = accessoryTileWidth * 1.0;

  return (
    <Animated.View entering={FadeInUp.duration(500)} className="px-4 py-2">
      {/* Outfit card with two-column layout */}
      <View className="rounded-2xl p-4" style={{ backgroundColor: colors.secondary }}>
        {/* Items grid — dims when regenerating */}
        <View style={{ opacity: isRegenerating ? 0.25 : 1 }}>
          <View className="flex-row justify-center items-start mb-2" style={{ gap: 8 }}>
            {/* Column 1: Garments — top → bottom → shoes (proportional) */}
            <View className="items-center" style={{ gap: 2 }}>
              {garmentItems.map((item) => (
                <ItemTile
                  key={item.id}
                  item={item}
                  isSwapping={swappingItemId === item.id}
                  disabled={!!swappingItemId || isRegenerating}
                  tileSize={getGarmentTileSize(item.layer_position)}
                  onPress={() => onSwapItem(item.id)}
                />
              ))}
            </View>
            {/* Column 2: Accessories */}
            {accessoryItems.length > 0 && (
              <View className="items-center justify-start" style={{ gap: 4 }}>
                {accessoryItems.map((item) => (
                  <ItemTile
                    key={item.id}
                    item={item}
                    isSwapping={swappingItemId === item.id}
                    disabled={!!swappingItemId || isRegenerating}
                    tileSize={{ width: accessoryTileWidth, height: accessoryTileHeight }}
                    onPress={() => onSwapItem(item.id)}
                  />
                ))}
              </View>
            )}
          </View>
        </View>

        {/* Centered spinner overlay when regenerating */}
        {isRegenerating && (
          <View
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              right: 0,
              bottom: 0,
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <HangerLoader size={48} color={colors.primary} />
            <Text className="text-xs mt-2" style={{ color: colors.mutedForeground }}>
              Restyling...
            </Text>
          </View>
        )}

        {/* Eura comment */}
        {euraComment && (
          <Animated.View entering={FadeIn.duration(400)} className="mb-2">
            <Text className="text-sm italic text-center px-4" style={{ color: colors.foreground }}>
              "{euraComment}"
            </Text>
          </Animated.View>
        )}

        {/* Tap hint — disappears after first interaction */}
        {interactionCount === 0 && (
          <Animated.Text
            exiting={FadeOut.duration(400)}
            className="text-xs text-center mb-2"
            style={{ color: colors.mutedForeground, opacity: 0.6 }}
          >
            Tap any item to swap it
          </Animated.Text>
        )}
      </View>

      {/* Scenario chips + "This is the look" button */}
      <View className="flex-row justify-center flex-wrap gap-2 mt-3">
        {availableScenarios.map((scenario) => (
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
            <Text className="text-sm font-medium" style={{ color: colors.foreground }}>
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
            <Text className="text-sm font-semibold" style={{ color: colors.primaryForeground }}>
              This is the look
            </Text>
          </TouchableOpacity>
        </Animated.View>
      )}
    </Animated.View>
  );
}
