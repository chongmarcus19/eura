import { AppText as Text } from "../ui/AppText";
import React from "react";
import { Pressable, TouchableOpacity, View } from "react-native";
import Animated, { FadeIn } from "react-native-reanimated";
import { Heart, Image as ImageIcon, Target, ThumbsDown, ThumbsUp } from "lucide-react-native";
import { ProductImage } from "../ui/ProductImage";
import { useTheme } from "../../theme/ThemeContext";
import { MartProduct } from "../../services/api/mart.types";

// Taste-first framing (converged feed): the badge reads Eura's own `rationale`
// and `origin`, not the retired closet-gap fields.
const ORIGIN_LABEL: Record<string, string> = {
  gap: "Rounds out your wardrobe",
  affinity: "Your taste",
  enhancement: "Level up",
};

export function getBadgeText(item: MartProduct): string {
  if (item.rationale?.trim()) return item.rationale.trim();
  return ORIGIN_LABEL[item.origin ?? ""] ?? "Picked for you";
}

interface MartProductCardProps {
  item: MartProduct;
  index: number;
  isBookmarked: boolean;
  reaction?: "positive" | "negative";
  isReacting: boolean;
  isInLastRow: boolean;
  onPress: (item: MartProduct) => void;
  onToggleBookmark: (item: MartProduct) => void;
  onReact: (item: MartProduct, signal: "positive" | "negative") => void;
}

/**
 * One product tile in the Mart grid.
 *
 * Lifted out of MartScreen and memoised because it was the single most expensive
 * thing about tapping a heart. Inline, `renderItem` closed over `bookmarkedIds`,
 * so one tap gave the list a new `renderItem` AND (via an unmemoised
 * `filteredItems`) new `data` — and every mounted tile re-rendered: a Reanimated
 * view, an expo-image, and four react-native-svg icons apiece.
 *
 * React.memo only pays off if the callbacks above stay referentially stable, so
 * MartScreen builds them with functional setState updaters and refs rather than
 * closing over the sets they mutate. If you add a prop here, check it isn't a
 * fresh object or lambda per render or this memo silently stops working.
 */
function MartProductCardImpl({
  item,
  index,
  isBookmarked,
  reaction,
  isReacting,
  isInLastRow,
  onPress,
  onToggleBookmark,
  onReact,
}: MartProductCardProps) {
  const { colors } = useTheme();

  return (
    <Animated.View
      entering={FadeIn.delay(Math.min(index, 10) * 50)}
      className="w-[48%]"
      style={{ marginBottom: isInLastRow ? 0 : 16 }}
    >
      <TouchableOpacity
        onPress={() => onPress(item)}
        activeOpacity={0.7}
        accessibilityRole="button"
        accessibilityLabel={`${item.title}, ${item.brand}, ${item.price}`}
        accessibilityHint="View product details"
      >
        {/* Image */}
        <View
          style={{ backgroundColor: colors.secondary }}
          className="aspect-[3/4] rounded-2xl items-center justify-center overflow-hidden"
        >
          {item.image_url ? (
            <ProductImage url={item.image_url} style={{ width: "100%", height: "100%" }} />
          ) : (
            <ImageIcon size={48} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
          )}

          {/* Bookmark heart — top-right of image */}
          <Pressable
            onPress={(e) => {
              e.stopPropagation?.();
              onToggleBookmark(item);
            }}
            className="absolute top-2 right-2 w-8 h-8 rounded-full items-center justify-center"
            style={{ backgroundColor: "rgba(0,0,0,0.35)" }}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel={
              isBookmarked ? `Remove ${item.title} from saved` : `Save ${item.title}`
            }
          >
            <Heart
              size={16}
              color="#fff"
              fill={isBookmarked ? "#ef4444" : "transparent"}
              strokeWidth={isBookmarked ? 0 : 2}
            />
          </Pressable>
        </View>

        {/* Taste controls sit outside the photography; the heart remains the save action. */}
        <View className="mt-2 flex-row gap-2">
          {(["positive", "negative"] as const).map((signal) => {
            const selected = reaction === signal;
            const isPositive = signal === "positive";
            return (
              <Pressable
                key={signal}
                onPress={(e) => {
                  e.stopPropagation?.();
                  onReact(item, signal);
                }}
                disabled={isReacting || (!!reaction && !selected)}
                className="w-8 h-8 rounded-full items-center justify-center"
                style={{
                  backgroundColor: selected
                    ? isPositive
                      ? colors.primary
                      : colors.destructive
                    : colors.secondary,
                  borderWidth: selected ? 0 : 1,
                  borderColor: colors.border,
                }}
                hitSlop={8}
                accessibilityRole="button"
                accessibilityLabel={
                  selected
                    ? `Undo reaction to ${item.title}`
                    : isPositive
                      ? `More like ${item.title}`
                      : `Mark ${item.title} not for me`
                }
                accessibilityState={{
                  disabled: isReacting || (!!reaction && !selected),
                  selected,
                }}
              >
                {isPositive ? (
                  <ThumbsUp
                    size={15}
                    color={selected ? colors.primaryForeground : colors.foreground}
                    fill={selected ? colors.primaryForeground : "transparent"}
                  />
                ) : (
                  <ThumbsDown
                    size={15}
                    color={selected ? "#fff" : colors.foreground}
                    fill={selected ? "#fff" : "transparent"}
                  />
                )}
              </Pressable>
            );
          })}
        </View>

        {/* Single badge — outfit unlock or gap label */}
        <View className="mt-2 flex-row items-center gap-1">
          <Target size={12} color={colors.southernGold} />
          <Text style={{ color: colors.southernGold }} className="text-xs flex-1" numberOfLines={1}>
            {getBadgeText(item)}
          </Text>
        </View>

        {/* Text info */}
        <Text style={{ color: colors.mutedForeground }} className="text-xs mt-1">
          {item.brand}
        </Text>
        <Text
          style={{ color: colors.foreground }}
          className="font-medium text-sm"
          numberOfLines={2}
        >
          {item.title}
        </Text>
        <Text style={{ color: colors.foreground }} className="font-semibold">
          {item.price}
        </Text>
      </TouchableOpacity>
    </Animated.View>
  );
}

export const MartProductCard = React.memo(MartProductCardImpl);
