import { AppText as Text } from "./ui/AppText";
/**
 * BridgeItemComment — Animated toast for per-item comments during add phase.
 * Centered on screen, fades in then auto-fades out after 4 seconds.
 */

import React, { useEffect, useState } from "react";
import { Dimensions } from "react-native";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import { useTheme } from "../theme/ThemeContext";

const { height: SCREEN_HEIGHT } = Dimensions.get("window");

interface BridgeItemCommentProps {
  comment: string;
  onDismiss?: () => void;
}

export function BridgeItemComment({ comment, onDismiss }: BridgeItemCommentProps) {
  const { colors } = useTheme();
  const [visible, setVisible] = useState(true);

  useEffect(() => {
    setVisible(true);
    const timer = setTimeout(() => {
      setVisible(false);
      onDismiss?.();
    }, 4000);
    return () => clearTimeout(timer);
  }, [comment]);

  if (!visible) return null;

  return (
    <Animated.View
      entering={FadeIn.duration(300)}
      exiting={FadeOut.duration(500)}
      className="absolute left-6 right-6 rounded-2xl px-5 py-4"
      style={{
        top: SCREEN_HEIGHT * 0.38,
        backgroundColor: colors.secondary,
        shadowColor: "#000",
        shadowOffset: { width: 0, height: 4 },
        shadowOpacity: 0.25,
        shadowRadius: 12,
        elevation: 8,
      }}
    >
      <Text className="text-base text-center leading-6" style={{ color: colors.foreground }}>
        {comment}
      </Text>
    </Animated.View>
  );
}
