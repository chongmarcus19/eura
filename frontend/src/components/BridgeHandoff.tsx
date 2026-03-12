/**
 * BridgeHandoff — Eura's transition from mock closet to real closet invitation.
 * Two buttons: "Let's do it" / "Maybe later". Clean, conversational.
 */

import React from 'react';
import { View, Text, TouchableOpacity } from 'react-native';
import Animated, { FadeIn, FadeInUp } from 'react-native-reanimated';
import { useTheme } from '../theme/ThemeContext';

interface BridgeHandoffProps {
  onAddClothes: () => void;
  onSkip: () => void;
}

const HANDOFF_TEXT = "I'm getting a feel for your taste already. But I'm working with my closet right now, not yours \u2014 it gets way better when I can see what you actually own. Want to add some pieces?";

export function BridgeHandoff({ onAddClothes, onSkip }: BridgeHandoffProps) {
  const { colors } = useTheme();

  return (
    <Animated.View
      entering={FadeIn.duration(600)}
      className="flex-1 justify-center px-6"
    >
      <Animated.Text
        entering={FadeInUp.duration(500).delay(200)}
        className="text-lg leading-7 text-center mb-8"
        style={{ color: colors.foreground }}
      >
        {HANDOFF_TEXT}
      </Animated.Text>

      <View className="gap-3">
        <TouchableOpacity
          onPress={onAddClothes}
          className="rounded-full py-3.5 items-center"
          style={{ backgroundColor: colors.primary }}
          activeOpacity={0.8}
        >
          <Text
            className="text-base font-semibold"
            style={{ color: colors.primaryForeground }}
          >
            Let's do it
          </Text>
        </TouchableOpacity>

        <TouchableOpacity
          onPress={onSkip}
          className="rounded-full py-3.5 items-center"
          style={{
            backgroundColor: 'transparent',
            borderWidth: 1,
            borderColor: colors.border,
          }}
          activeOpacity={0.7}
        >
          <Text
            className="text-base"
            style={{ color: colors.mutedForeground }}
          >
            Maybe later
          </Text>
        </TouchableOpacity>
      </View>
    </Animated.View>
  );
}
