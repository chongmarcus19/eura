/**
 * BridgeItemComment — Animated toast for per-item comments during add phase.
 * Client-side templates from usePostOnboardingBridge hook.
 * Auto-dismisses after 3 seconds.
 */

import React, { useEffect } from 'react';
import { Text } from 'react-native';
import Animated, { FadeInDown, FadeOutDown } from 'react-native-reanimated';
import { useTheme } from '../theme/ThemeContext';

interface BridgeItemCommentProps {
  comment: string;
  onDismiss?: () => void;
}

export function BridgeItemComment({ comment, onDismiss }: BridgeItemCommentProps) {
  const { colors } = useTheme();

  useEffect(() => {
    const timer = setTimeout(() => {
      onDismiss?.();
    }, 3000);
    return () => clearTimeout(timer);
  }, [comment, onDismiss]);

  return (
    <Animated.View
      entering={FadeInDown.duration(300)}
      exiting={FadeOutDown.duration(300)}
      className="absolute bottom-24 left-4 right-4 rounded-xl px-4 py-3"
      style={{ backgroundColor: colors.secondary }}
    >
      <Text
        className="text-sm text-center"
        style={{ color: colors.foreground }}
      >
        {comment}
      </Text>
    </Animated.View>
  );
}
