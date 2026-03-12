/**
 * BridgeOutcomePrompt — "Would you wear this?" card for real closet outfits.
 * Only shown when matchScore >= 60.
 */

import React from 'react';
import { View, Text, TouchableOpacity } from 'react-native';
import Animated, { FadeIn, FadeInUp } from 'react-native-reanimated';
import { useTheme } from '../theme/ThemeContext';

interface BridgeOutcomePromptProps {
  matchScore: number;
  onOutcome: (outcome: 'wore' | 'saved' | 'rejected' | 'tweaked') => void;
}

export function BridgeOutcomePrompt({ matchScore, onOutcome }: BridgeOutcomePromptProps) {
  const { colors } = useTheme();

  // Only show for decent matches
  if (matchScore < 60) return null;

  return (
    <Animated.View
      entering={FadeIn.duration(500)}
      className="px-6 py-4"
    >
      <Animated.Text
        entering={FadeInUp.duration(400).delay(200)}
        className="text-lg text-center mb-6"
        style={{ color: colors.foreground }}
      >
        Would you wear this?
      </Animated.Text>

      <View className="flex-row justify-center gap-3">
        <TouchableOpacity
          onPress={() => onOutcome('wore')}
          className="rounded-full px-5 py-2.5"
          style={{ backgroundColor: colors.primary }}
          activeOpacity={0.8}
        >
          <Text
            className="text-sm font-medium"
            style={{ color: colors.primaryForeground }}
          >
            I'd wear this
          </Text>
        </TouchableOpacity>

        <TouchableOpacity
          onPress={() => onOutcome('saved')}
          className="rounded-full px-5 py-2.5"
          style={{
            backgroundColor: colors.secondary,
            borderWidth: 1,
            borderColor: colors.border,
          }}
          activeOpacity={0.7}
        >
          <Text
            className="text-sm font-medium"
            style={{ color: colors.foreground }}
          >
            Save for later
          </Text>
        </TouchableOpacity>

        <TouchableOpacity
          onPress={() => onOutcome('rejected')}
          className="rounded-full px-5 py-2.5"
          style={{
            backgroundColor: colors.secondary,
            borderWidth: 1,
            borderColor: colors.border,
          }}
          activeOpacity={0.7}
        >
          <Text
            className="text-sm font-medium"
            style={{ color: colors.mutedForeground }}
          >
            Not for me
          </Text>
        </TouchableOpacity>
      </View>
    </Animated.View>
  );
}
