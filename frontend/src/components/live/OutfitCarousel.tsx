import { AppText as Text } from "../ui/AppText";
import React from "react";
import { View, TouchableOpacity, ScrollView, FlatList, useWindowDimensions } from "react-native";
import { Image } from "expo-image";
import Animated, { SlideInDown, SlideOutDown } from "react-native-reanimated";
import { GestureDetector, Gesture } from "react-native-gesture-handler";
import { runOnJS } from "react-native-reanimated";
import { X } from "lucide-react-native";
import { useTheme } from "../../theme/ThemeContext";
import { HangerLoader } from "../ui/HangerLoader";
import type { OutfitItem, OutfitGroup } from "../../hooks/useEuraSidecar";

export interface OutfitCarouselProps {
  /** The currently displayed outfit items (single-outfit mode) */
  displayedOutfit: OutfitItem[] | null;
  /** Active page items (multi or single) */
  activeDisplayedOutfit: OutfitItem[] | null;
  /** Whether outfit data is loading */
  isOutfitLoading: boolean;
  /** Whether outfit loading timed out (incomplete results) */
  outfitLoadingTimedOut: boolean;
  /** Current outfit from LiveKit (used to gate loading indicator) */
  currentOutfit: OutfitItem[] | null;
  /** Interaction mode */
  interactionMode: "voice" | "text";

  // Multi-outfit
  isMultiOutfit: boolean;
  outfitGroups: OutfitGroup[] | null;
  activeOutfitIndex: number;
  setActiveOutfitIndex: (index: number) => void;

  onDismiss: () => void;
  onRetryGeneration?: () => void;
}

export function OutfitCarousel({
  displayedOutfit,
  activeDisplayedOutfit,
  isOutfitLoading,
  outfitLoadingTimedOut,
  currentOutfit,
  interactionMode,
  isMultiOutfit,
  outfitGroups,
  activeOutfitIndex,
  setActiveOutfitIndex,
  onDismiss,
  onRetryGeneration,
}: OutfitCarouselProps) {
  const { colors } = useTheme();
  const { width: screenWidth } = useWindowDimensions();

  // Swipe down gesture to dismiss outfit
  const swipeDown = Gesture.Pan()
    .activeOffsetY(10)
    .failOffsetY(-10)
    .onEnd((event) => {
      if (event.translationY > 100 && event.velocityY > 500) {
        runOnJS(onDismiss)();
      }
    });

  const hasOutfit =
    (displayedOutfit && displayedOutfit.length > 0) ||
    (isMultiOutfit &&
      outfitGroups &&
      outfitGroups.length > 0 &&
      outfitGroups.some((g) => g.items.length > 0));

  return (
    <>
      {/* Outfit Loading State */}
      {interactionMode === "voice" && isOutfitLoading && !currentOutfit && (
        <Animated.View
          entering={SlideInDown.duration(400)}
          exiting={SlideOutDown.duration(300)}
          style={{
            position: "absolute",
            bottom: 0,
            left: 0,
            right: 0,
            backgroundColor: colors.card,
            borderTopLeftRadius: 24,
            borderTopRightRadius: 24,
            paddingTop: 40,
            paddingBottom: 60,
            paddingHorizontal: 20,
            zIndex: 30,
            shadowColor: "#000",
            shadowOffset: { width: 0, height: -4 },
            shadowOpacity: 0.3,
            shadowRadius: 12,
            elevation: 10,
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <HangerLoader size={48} color={colors.foreground} />
          <Text
            style={{
              color: colors.mutedForeground,
              fontSize: 14,
              marginTop: 16,
            }}
          >
            Putting your outfit together...
          </Text>
        </Animated.View>
      )}

      {/* Timeout notice — shown when outfit loading timed out */}
      {outfitLoadingTimedOut && (
        <View
          style={{
            position: "absolute",
            bottom: hasOutfit ? 0 : "40%",
            left: 0,
            right: 0,
            zIndex: 40,
            alignItems: "center",
            paddingBottom: 4,
          }}
        >
          <Text style={{ color: colors.mutedForeground, fontSize: 12 }}>
            {hasOutfit ? "Some outfit options couldn't be loaded" : "Outfit generation timed out"}
          </Text>
          {!hasOutfit && onRetryGeneration && (
            <TouchableOpacity
              onPress={onRetryGeneration}
              style={{
                marginTop: 12,
                backgroundColor: colors.primary,
                paddingHorizontal: 20,
                paddingVertical: 10,
                borderRadius: 20,
              }}
            >
              <Text style={{ color: colors.primaryForeground, fontWeight: "600", fontSize: 14 }}>
                Try Again
              </Text>
            </TouchableOpacity>
          )}
        </View>
      )}

      {/* Outfit Preview Section */}
      {hasOutfit && (
        <Animated.View
          entering={SlideInDown.duration(400)}
          exiting={SlideOutDown.duration(300)}
          style={{
            position: "absolute",
            bottom: 0,
            left: 0,
            right: 0,
            backgroundColor: colors.card,
            borderTopLeftRadius: 24,
            borderTopRightRadius: 24,
            paddingTop: 0,
            paddingBottom: 40,
            zIndex: 30,
            shadowColor: "#000",
            shadowOffset: { width: 0, height: -4 },
            shadowOpacity: 0.3,
            shadowRadius: 12,
            elevation: 10,
          }}
        >
          {/* Drag Handle */}
          <GestureDetector gesture={swipeDown}>
            <View style={{ alignItems: "center", paddingVertical: 12 }}>
              <View
                style={{
                  width: 40,
                  height: 5,
                  borderRadius: 3,
                  backgroundColor: colors.muted,
                }}
              />
            </View>
          </GestureDetector>

          {/* Close Button */}
          <TouchableOpacity
            onPress={onDismiss}
            style={{
              position: "absolute",
              top: 16,
              right: 16,
              width: 32,
              height: 32,
              borderRadius: 16,
              backgroundColor: colors.secondary,
              alignItems: "center",
              justifyContent: "center",
              zIndex: 10,
            }}
            accessibilityRole="button"
            accessibilityLabel="Dismiss outfit"
          >
            <X size={18} color={colors.foreground} />
          </TouchableOpacity>

          <Text
            style={{
              color: colors.foreground,
              fontSize: 18,
              fontWeight: "600",
              marginBottom: isMultiOutfit ? 8 : 16,
              paddingHorizontal: 20,
            }}
          >
            {isMultiOutfit && outfitGroups
              ? outfitGroups[activeOutfitIndex]?.label || "Your Outfit"
              : "Your Outfit"}
          </Text>

          {/* Dot indicators for multi-outfit */}
          {isMultiOutfit && outfitGroups && (
            <View
              style={{
                flexDirection: "row",
                justifyContent: "center",
                gap: 8,
                marginBottom: 12,
              }}
            >
              {outfitGroups.map((group, i) => (
                <View
                  key={i}
                  style={{
                    width: i === activeOutfitIndex ? 20 : 8,
                    height: 8,
                    borderRadius: 4,
                    backgroundColor:
                      i === activeOutfitIndex ? colors.primary : colors.mutedForeground,
                    opacity: group.isComplete ? (i === activeOutfitIndex ? 1 : 0.4) : 0.2,
                  }}
                />
              ))}
            </View>
          )}

          <ScrollView
            showsVerticalScrollIndicator={false}
            contentContainerStyle={{
              paddingBottom: 10,
              paddingHorizontal: isMultiOutfit ? 0 : 20,
            }}
          >
            {/* Outfit Items */}
            {isMultiOutfit && outfitGroups ? (
              <MultiOutfitPager
                outfitGroups={outfitGroups}
                activeOutfitIndex={activeOutfitIndex}
                setActiveOutfitIndex={setActiveOutfitIndex}
                screenWidth={screenWidth}
              />
            ) : (
              <SingleOutfitGrid items={activeDisplayedOutfit} />
            )}
          </ScrollView>
        </Animated.View>
      )}
    </>
  );
}

// --- Sub-components ---

function MultiOutfitPager({
  outfitGroups,
  activeOutfitIndex,
  setActiveOutfitIndex,
  screenWidth,
}: {
  outfitGroups: OutfitGroup[];
  activeOutfitIndex: number;
  setActiveOutfitIndex: (index: number) => void;
  screenWidth: number;
}) {
  const { colors } = useTheme();

  return (
    <FlatList
      horizontal
      snapToInterval={screenWidth}
      snapToAlignment="start"
      decelerationRate="fast"
      showsHorizontalScrollIndicator={false}
      nestedScrollEnabled
      data={outfitGroups}
      keyExtractor={(_, i) => `outfit-page-${i}`}
      style={{ marginBottom: 20 }}
      onScroll={(e) => {
        const index = Math.round(e.nativeEvent.contentOffset.x / screenWidth);
        const clamped = Math.max(0, Math.min(index, outfitGroups.length - 1));
        if (clamped !== activeOutfitIndex) {
          setActiveOutfitIndex(clamped);
        }
      }}
      scrollEventThrottle={16}
      getItemLayout={(_, index) => ({
        length: screenWidth,
        offset: screenWidth * index,
        index,
      })}
      renderItem={({ item: group }) => (
        <View style={{ width: screenWidth, paddingHorizontal: 20 }}>
          {group.isComplete ? (
            <View style={{ flexDirection: "row", gap: 12 }}>
              {group.items.map((item, idx) => (
                <OutfitItemCard key={`${item.item_id}-${idx}`} item={item} />
              ))}
            </View>
          ) : (
            <View style={{ flexDirection: "row", gap: 12 }}>
              {Array.from({ length: group.items.length || 3 }).map((_, idx) => {
                const loadedItem = group.items[idx];
                return (
                  <View key={idx} style={{ flex: 1, alignItems: "center" }}>
                    <View
                      style={{
                        width: "100%",
                        aspectRatio: 3 / 4,
                        borderRadius: 16,
                        backgroundColor: colors.secondary,
                        overflow: "hidden",
                        marginBottom: 8,
                      }}
                    >
                      {loadedItem?.image ? (
                        <Image
                          source={{
                            uri: `data:image/jpeg;base64,${loadedItem.image}`,
                          }}
                          style={{ width: "100%", height: "100%" }}
                          contentFit="cover"
                        />
                      ) : (
                        <HangerLoader
                          size={20}
                          color={colors.mutedForeground}
                          style={{ flex: 1 }}
                        />
                      )}
                    </View>
                    <Text
                      style={{
                        color: colors.foreground,
                        fontSize: 13,
                        fontWeight: "500",
                        textAlign: "center",
                      }}
                      numberOfLines={2}
                    >
                      {loadedItem?.display_name || ""}
                    </Text>
                  </View>
                );
              })}
            </View>
          )}
        </View>
      )}
    />
  );
}

function OutfitItemCard({ item }: { item: OutfitItem }) {
  const { colors } = useTheme();

  return (
    <View
      style={{ flex: 1, alignItems: "center" }}
      accessibilityLabel={item.display_name || "Outfit item"}
    >
      <View
        style={{
          width: "100%",
          aspectRatio: 3 / 4,
          borderRadius: 16,
          backgroundColor: colors.secondary,
          overflow: "hidden",
          marginBottom: 8,
        }}
      >
        {item.image ? (
          <Image
            source={{ uri: `data:image/jpeg;base64,${item.image}` }}
            style={{ width: "100%", height: "100%" }}
            contentFit="cover"
          />
        ) : (
          <View
            style={{
              flex: 1,
              alignItems: "center",
              justifyContent: "center",
              padding: 8,
            }}
          >
            <Text
              style={{
                color: colors.mutedForeground,
                fontSize: 12,
                textAlign: "center",
              }}
              numberOfLines={3}
            >
              {item.display_name}
            </Text>
          </View>
        )}
      </View>
      <Text
        style={{
          color: colors.foreground,
          fontSize: 13,
          fontWeight: "500",
          textAlign: "center",
        }}
        numberOfLines={2}
      >
        {item.display_name}
      </Text>
    </View>
  );
}

function SingleOutfitGrid({ items }: { items: OutfitItem[] | null }) {
  const { colors } = useTheme();

  return (
    <View style={{ flexDirection: "row", gap: 12, marginBottom: 20 }}>
      {(items || []).map((item, index) => (
        <OutfitItemCard key={`${item.item_id}-${index}`} item={item} />
      ))}
    </View>
  );
}
