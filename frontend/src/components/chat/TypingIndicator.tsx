import React, { useEffect, useState } from "react";
import { View } from "react-native";
import Animated, { FadeIn, useReducedMotion } from "react-native-reanimated";

import { useTheme } from "../../theme/ThemeContext";
import { AppText as Text } from "../ui/AppText";

/**
 * Chat requests are currently one synchronous HTTP round-trip, so there is no server-side stage
 * stream to render here. These intentionally describe Eura's effort without claiming a specific
 * tool or result that may not be part of the turn.
 *
 * The first line appears immediately; subsequent lines only surface when a request is genuinely
 * taking a while. Keeping the final line stable avoids looping back to "thinking" during a long
 * request, which makes progress feel as though it restarted.
 */
export const CHAT_PROGRESS_STAGES = [
  { afterMs: 0, text: "Eura is thinking..." },
  { afterMs: 3_500, text: "Working through the details..." },
  { afterMs: 7_500, text: "Checking a few directions..." },
  { afterMs: 12_000, text: "Pulling it together..." },
  { afterMs: 18_000, text: "Taking a little longer — still on it..." },
] as const;

export function TypingIndicator() {
  const { colors } = useTheme();
  const reduceMotion = useReducedMotion();
  const [stageIndex, setStageIndex] = useState(0);

  useEffect(() => {
    const timers = CHAT_PROGRESS_STAGES.slice(1).map((stage, index) =>
      setTimeout(() => setStageIndex(index + 1), stage.afterMs),
    );

    return () => timers.forEach(clearTimeout);
  }, []);

  const status = CHAT_PROGRESS_STAGES[stageIndex].text;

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
        key={stageIndex}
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
