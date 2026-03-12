/**
 * BridgeGentlePrompt — Dismissible banner for return visits with < 5 items.
 * Shows a gentle nudge to add clothes.
 */

import React, { useState } from 'react';
import { View, Text, TouchableOpacity } from 'react-native';
import Animated, { FadeIn, FadeOut } from 'react-native-reanimated';
import { X } from 'lucide-react-native';
import { useTheme } from '../theme/ThemeContext';

interface BridgeGentlePromptProps {
  message: string;
  onAddItems?: () => void;
}

export function BridgeGentlePrompt({ message, onAddItems }: BridgeGentlePromptProps) {
  const { colors } = useTheme();
  const [dismissed, setDismissed] = useState(false);

  if (dismissed) return null;

  return (
    <Animated.View
      entering={FadeIn.duration(400)}
      exiting={FadeOut.duration(300)}
      className="mx-4 mt-2 rounded-xl px-4 py-3 flex-row items-center"
      style={{
        backgroundColor: colors.secondary,
        borderWidth: 1,
        borderColor: colors.border,
      }}
    >
      <View className="flex-1 mr-3">
        <Text
          className="text-sm"
          style={{ color: colors.foreground }}
        >
          {message}
        </Text>
      </View>

      {onAddItems && (
        <TouchableOpacity
          onPress={onAddItems}
          className="rounded-full px-3 py-1.5 mr-2"
          style={{ backgroundColor: colors.primary }}
          activeOpacity={0.8}
        >
          <Text
            className="text-xs font-medium"
            style={{ color: colors.primaryForeground }}
          >
            Add items
          </Text>
        </TouchableOpacity>
      )}

      <TouchableOpacity
        onPress={() => setDismissed(true)}
        hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
      >
        <X size={16} color={colors.mutedForeground} />
      </TouchableOpacity>
    </Animated.View>
  );
}
