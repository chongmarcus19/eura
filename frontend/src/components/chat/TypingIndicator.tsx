import React from "react";
import { View } from "react-native";
import Animated, { FadeIn, useReducedMotion } from "react-native-reanimated";

import { useTheme } from "../../theme/ThemeContext";
import { AppText as Text } from "../ui/AppText";
import { CHAT_PROGRESS_STAGES, useProgressText } from "./progressStages";

/**
 * Chat requests are currently one synchronous HTTP round-trip, so there is no server-side stage
 * stream to render here. These intentionally describe Eura's effort without claiming a specific
 * tool or result that may not be part of the turn.
 *
 * The first line appears immediately; subsequent lines only surface when a request is genuinely
 * taking a while. Keeping the final line stable avoids looping back to "thinking" during a long
 * request, which makes progress feel as though it restarted.
 */
export function TypingIndicator() {
  const { colors } = useTheme();
  const reduceMotion = useReducedMotion();
  const status = useProgressText(CHAT_PROGRESS_STAGES);

  return (
    <View
      accessible
      accessibilityRole="progressbar"
      accessibilityLabel={status}
      accessibilityLiveRegion="polite"
      style={{
        alignItems: "flex-start",
        marginHorizontal: 16,
        marginTop: 8,
        marginBottom: 4,
      }}
    >
      <Animated.View
        key={status}
        entering={reduceMotion ? undefined : FadeIn.duration(220)}
        style={{
          maxWidth: "85%",
          flexDirection: "row",
          alignItems: "center",
          gap: 8,
          paddingHorizontal: 4,
          paddingVertical: 6,
        }}
      >
        <View
          importantForAccessibility="no-hide-descendants"
          accessibilityElementsHidden
          style={{
            width: 7,
            height: 7,
            borderRadius: 3.5,
            backgroundColor: colors.primary,
          }}
        />
        <Text
          style={{
            color: colors.mutedForeground,
            fontSize: 14,
            lineHeight: 20,
            fontWeight: "500",
          }}
        >
          {status}
        </Text>
      </Animated.View>
    </View>
  );
}
