/**
 * BridgeStyleRead — Animated text reveal of Eura's personalized style read.
 * Not a modal — an overlay card. Sentence-by-sentence fade-in.
 * Minimum 4 seconds on screen regardless of outfit readiness.
 */

import React, { useEffect, useState } from 'react';
import { View, Text } from 'react-native';
import Animated, { FadeIn, FadeInDown } from 'react-native-reanimated';
import { useTheme } from '../theme/ThemeContext';

interface BridgeStyleReadProps {
  text: string;
}

export function BridgeStyleRead({ text }: BridgeStyleReadProps) {
  const { colors } = useTheme();
  const [visibleSentences, setVisibleSentences] = useState(0);

  // Split into sentences
  const sentences = text
    .split(/(?<=[.!?])\s+/)
    .filter(s => s.trim().length > 0);

  // Reveal sentences one by one
  useEffect(() => {
    if (visibleSentences >= sentences.length) return;

    const delay = visibleSentences === 0 ? 400 : 1200;
    const timer = setTimeout(() => {
      setVisibleSentences(prev => prev + 1);
    }, delay);

    return () => clearTimeout(timer);
  }, [visibleSentences, sentences.length]);

  return (
    <Animated.View
      entering={FadeIn.duration(600)}
      className="flex-1 justify-center px-8"
    >
      <View
        className="rounded-2xl p-6"
        style={{ backgroundColor: colors.secondary }}
      >
        {sentences.map((sentence, i) =>
          i < visibleSentences ? (
            <Animated.Text
              key={i}
              entering={FadeInDown.duration(500).delay(100)}
              className="text-lg leading-7 mb-3"
              style={{ color: colors.foreground }}
            >
              {sentence}
            </Animated.Text>
          ) : null
        )}

        {visibleSentences >= sentences.length && (
          <Animated.View
            entering={FadeIn.duration(400).delay(300)}
            className="mt-2 flex-row items-center"
          >
            <View
              className="w-2 h-2 rounded-full mr-2"
              style={{ backgroundColor: colors.primary }}
            />
            <Text
              className="text-sm"
              style={{ color: colors.mutedForeground, opacity: 0.7 }}
            >
              Putting together your first look...
            </Text>
          </Animated.View>
        )}
      </View>
    </Animated.View>
  );
}
