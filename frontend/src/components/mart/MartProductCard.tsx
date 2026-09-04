import { AppText as Text } from "../ui/AppText";
import React, { useEffect, useRef } from "react";
import { Pressable, StyleSheet, TouchableOpacity, View } from "react-native";
import Animated, {
  Easing,
  FadeIn,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withSequence,
  withSpring,
  withTiming,
} from "react-native-reanimated";
import { Heart, Image as ImageIcon, ThumbsDown, ThumbsUp } from "lucide-react-native";
import { ProductImage } from "../ui/ProductImage";
import { useTheme } from "../../theme/ThemeContext";
import { MartProduct } from "../../services/api/mart.types";

interface MartProductCardProps {
  item: MartProduct;
  index: number;
  animateEntrance: boolean;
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
  animateEntrance,
  isBookmarked,
  reaction,
  isReacting,
  isInLastRow,
  onPress,
  onToggleBookmark,
  onReact,
}: MartProductCardProps) {
  const { colors } = useTheme();
  const reduceMotion = useReducedMotion();
  const bookmarkPop = useSharedValue(1);
  const positivePop = useSharedValue(1);
  const negativePop = useSharedValue(1);
  const positiveSelection = useSharedValue(reaction === "positive" ? 1 : 0);
  const negativeSelection = useSharedValue(reaction === "negative" ? 1 : 0);
  const previousBookmark = useRef(isBookmarked);
  const previousReaction = useRef(reaction);

  useEffect(() => {
    if (previousBookmark.current !== isBookmarked && !reduceMotion) {
      bookmarkPop.value = withSequence(
        withTiming(0.9, { duration: 70, easing: Easing.out(Easing.cubic) }),
        withSpring(1.08, { damping: 13, stiffness: 240 }),
        withTiming(1, { duration: 90, easing: Easing.out(Easing.cubic) }),
      );
    }
    previousBookmark.current = isBookmarked;
  }, [bookmarkPop, isBookmarked, reduceMotion]);

  useEffect(() => {
    positiveSelection.value = withTiming(reaction === "positive" ? 1 : 0, {
      duration: reduceMotion ? 1 : 160,
      easing: Easing.out(Easing.cubic),
    });
    negativeSelection.value = withTiming(reaction === "negative" ? 1 : 0, {
      duration: reduceMotion ? 1 : 160,
      easing: Easing.out(Easing.cubic),
    });
    if (previousReaction.current !== reaction && reaction && !reduceMotion) {
      const target = reaction === "positive" ? positivePop : negativePop;
      target.value = withSequence(
        withTiming(0.92, { duration: 65, easing: Easing.out(Easing.cubic) }),
        withSpring(1.07, { damping: 14, stiffness: 250 }),
        withTiming(1, { duration: 85, easing: Easing.out(Easing.cubic) }),
      );
    }
    previousReaction.current = reaction;
  }, [negativePop, negativeSelection, positivePop, positiveSelection, reaction, reduceMotion]);

  const bookmarkStyle = useAnimatedStyle(() => ({
    transform: [{ scale: bookmarkPop.value }],
  }));
  const positivePopStyle = useAnimatedStyle(() => ({
    transform: [{ scale: positivePop.value }],
  }));
  const negativePopStyle = useAnimatedStyle(() => ({
    transform: [{ scale: negativePop.value }],
  }));
  const positiveSelectionStyle = useAnimatedStyle(() => ({
    opacity: positiveSelection.value,
  }));
  const negativeSelectionStyle = useAnimatedStyle(() => ({
    opacity: negativeSelection.value,
  }));

  return (
    <Animated.View
      entering={
        animateEntrance
          ? reduceMotion
            ? FadeIn.duration(120)
            : FadeIn.duration(180).delay(Math.min(index, 6) * 35)
          : undefined
      }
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
          style={{ backgroundColor: "#FFFFFF" }}
          className="aspect-[3/4] rounded-2xl items-center justify-center overflow-hidden"
        >
          {item.image_url ? (
            <ProductImage
              url={item.image_url}
              style={{ width: "100%", height: "100%" }}
              adaptiveContainerAspectRatio={3 / 4}
              smartBackgroundFit
            />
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
            <Animated.View style={bookmarkStyle}>
              <Heart
                size={16}
                color="#fff"
                fill={isBookmarked ? "#ef4444" : "transparent"}
                strokeWidth={isBookmarked ? 0 : 2}
              />
            </Animated.View>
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
                  backgroundColor: colors.secondary,
                  borderWidth: 1,
                  borderColor: selected ? "transparent" : colors.border,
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
                <Animated.View
                  pointerEvents="none"
                  style={[
                    StyleSheet.absoluteFillObject,
                    {
                      borderRadius: 999,
                      backgroundColor: isPositive ? colors.primary : colors.destructive,
                    },
                    isPositive ? positiveSelectionStyle : negativeSelectionStyle,
                  ]}
                />
                <Animated.View style={isPositive ? positivePopStyle : negativePopStyle}>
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
                </Animated.View>
              </Pressable>
            );
          })}
        </View>

        {/* Text info */}
        <Text style={{ color: colors.mutedForeground }} className="text-xs mt-2">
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
