import { AppText as Text } from "./ui/AppText";
/**
 * BridgeCollage — Shows the flat-lay collage of the bridge outfit.
 * Displayed after user taps "This is the look" to commit the outfit.
 */

import React, { useState, useEffect, useRef } from "react";
import { View, Image, Dimensions } from "react-native";
import Animated, { FadeIn, FadeInUp } from "react-native-reanimated";
import { useTheme } from "../theme/ThemeContext";
import { visualizeBridgeOutfit } from "../services/api/bridge.service";
import { HangerLoader } from "./ui/HangerLoader";

interface BridgeCollageProps {
  itemIds: string[];
  gender: string;
}

const { width: SCREEN_WIDTH } = Dimensions.get("window");
const COLLAGE_SIZE = SCREEN_WIDTH - 64;

export function BridgeCollage({ itemIds, gender }: BridgeCollageProps) {
  const { colors } = useTheme();
  const [imageBase64, setImageBase64] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Stabilize itemIds to avoid re-firing on every render (array reference changes)
  const itemIdsKey = itemIds.join(",");
  const hasStarted = useRef(false);

  useEffect(() => {
    if (hasStarted.current) return; // Only fetch once
    hasStarted.current = true;

    let cancelled = false;

    async function fetchCollage() {
      try {
        console.log("[BridgeCollage] Fetching collage for", itemIds.length, "items");
        const result = await visualizeBridgeOutfit({ itemIds, gender });
        console.log(
          "[BridgeCollage] Result:",
          result ? `image length: ${result.image?.length}` : "null",
        );
        if (!cancelled) {
          setImageBase64(result.image);
          setIsLoading(false);
        }
      } catch (err) {
        console.error("[BridgeCollage] Collage fetch failed:", err);
        if (!cancelled) {
          setError("Could not generate the look");
          setIsLoading(false);
        }
      }
    }

    fetchCollage();
    return () => {
      cancelled = true;
    };
  }, [itemIdsKey, gender]);

  if (isLoading) {
    return (
      <Animated.View entering={FadeIn.duration(300)} className="items-center py-6">
        <View
          className="rounded-2xl items-center justify-center"
          style={{
            width: COLLAGE_SIZE,
            height: COLLAGE_SIZE * 1.2,
            backgroundColor: colors.secondary,
          }}
        >
          <HangerLoader size={48} color={colors.primary} />
          <Text className="text-sm mt-3" style={{ color: colors.mutedForeground }}>
            Putting your look together...
          </Text>
        </View>
      </Animated.View>
    );
  }

  if (error || !imageBase64) {
    return (
      <Animated.View entering={FadeIn.duration(300)} className="items-center py-4">
        <Text className="text-sm" style={{ color: colors.mutedForeground }}>
          {error || "Something went wrong"}
        </Text>
      </Animated.View>
    );
  }

  return (
    <Animated.View entering={FadeInUp.duration(500)} className="items-center py-4">
      <View className="rounded-2xl overflow-hidden" style={{ backgroundColor: colors.secondary }}>
        <Image
          source={{ uri: `data:image/png;base64,${imageBase64}` }}
          style={{
            width: COLLAGE_SIZE,
            height: COLLAGE_SIZE * 1.5,
          }}
          resizeMode="contain"
        />
      </View>
    </Animated.View>
  );
}
