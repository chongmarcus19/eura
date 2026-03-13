/**
 * StyleStep — Gender presentation + aesthetic picks during onboarding.
 * Step 2 of 3 (after Color Palette, before Pinterest).
 *
 * Collects:
 *   - Gender/presentation: womenswear / menswear / both-fluid
 *   - 1-3 aesthetic picks from ~8 options per gender category
 */

import React, { useState, useMemo } from 'react';
import { View, Text, TouchableOpacity, ScrollView } from 'react-native';
import Animated, { FadeIn, FadeInUp } from 'react-native-reanimated';
import { useTheme } from '../../theme/ThemeContext';

// --- Aesthetic options per gender category ---

const AESTHETICS_WOMEN: AestheticOption[] = [
  { id: 'minimalist', label: 'Minimalist', description: 'Clean lines, neutral palette, less is more' },
  { id: 'classic', label: 'Classic', description: 'Timeless pieces, polished and refined' },
  { id: 'streetwear', label: 'Streetwear', description: 'Urban edge, sneakers, oversized fits' },
  { id: 'bohemian', label: 'Bohemian', description: 'Flowy fabrics, earth tones, layered textures' },
  { id: 'preppy', label: 'Preppy', description: 'Collegiate polish, structured fits, clean layers' },
  { id: 'romantic', label: 'Romantic', description: 'Soft fabrics, florals, feminine silhouettes' },
  { id: 'edgy', label: 'Edgy', description: 'Leather, dark tones, statement pieces' },
  { id: 'athleisure', label: 'Athleisure', description: 'Sporty comfort meets everyday style' },
];

const AESTHETICS_MEN: AestheticOption[] = [
  { id: 'minimalist', label: 'Minimalist', description: 'Clean lines, neutral palette, less is more' },
  { id: 'classic', label: 'Classic', description: 'Timeless wardrobe, tailored and refined' },
  { id: 'streetwear', label: 'Streetwear', description: 'Urban edge, sneakers, oversized fits' },
  { id: 'rugged', label: 'Rugged', description: 'Workwear-inspired, durable fabrics, utility' },
  { id: 'preppy', label: 'Preppy', description: 'Collegiate polish, structured fits, clean layers' },
  { id: 'smart-casual', label: 'Smart Casual', description: 'Relaxed tailoring, versatile essentials' },
  { id: 'edgy', label: 'Edgy', description: 'Leather, dark tones, statement pieces' },
  { id: 'athleisure', label: 'Athleisure', description: 'Sporty comfort meets everyday style' },
];

const AESTHETICS_FLUID: AestheticOption[] = [
  { id: 'minimalist', label: 'Minimalist', description: 'Clean lines, neutral palette, less is more' },
  { id: 'classic', label: 'Classic', description: 'Timeless pieces, polished and refined' },
  { id: 'streetwear', label: 'Streetwear', description: 'Urban edge, sneakers, oversized fits' },
  { id: 'bohemian', label: 'Bohemian', description: 'Flowy fabrics, earth tones, layered textures' },
  { id: 'preppy', label: 'Preppy', description: 'Collegiate polish, structured fits, clean layers' },
  { id: 'avant-garde', label: 'Avant-Garde', description: 'Experimental silhouettes, boundary-pushing' },
  { id: 'edgy', label: 'Edgy', description: 'Leather, dark tones, statement pieces' },
  { id: 'athleisure', label: 'Athleisure', description: 'Sporty comfort meets everyday style' },
];

interface AestheticOption {
  id: string;
  label: string;
  description: string;
}

interface GenderOption {
  id: string;
  label: string;
  subtitle: string;
}

const GENDER_OPTIONS: GenderOption[] = [
  { id: 'womenswear', label: 'Womenswear', subtitle: 'Style me from women\'s collections' },
  { id: 'menswear', label: 'Menswear', subtitle: 'Style me from men\'s collections' },
  { id: 'both-fluid', label: 'Both / Fluid', subtitle: 'Pull from everything' },
];

interface StyleStepProps {
  onComplete: (gender: string, aestheticPicks: string[]) => void;
  onBack?: () => void;
}

export function StyleStep({ onComplete, onBack }: StyleStepProps) {
  const { colors } = useTheme();
  const [selectedGender, setSelectedGender] = useState<string | null>(null);
  const [selectedAesthetics, setSelectedAesthetics] = useState<string[]>([]);

  const aestheticOptions = useMemo(() => {
    if (selectedGender === 'womenswear') return AESTHETICS_WOMEN;
    if (selectedGender === 'menswear') return AESTHETICS_MEN;
    if (selectedGender === 'both-fluid') return AESTHETICS_FLUID;
    return [];
  }, [selectedGender]);

  const toggleAesthetic = (id: string) => {
    setSelectedAesthetics(prev => {
      if (prev.includes(id)) return prev.filter(a => a !== id);
      if (prev.length >= 3) return prev; // Max 3
      return [...prev, id];
    });
  };

  const canContinue = selectedGender && selectedAesthetics.length >= 1;

  return (
    <View className="flex-1">
      <ScrollView
        className="flex-1 px-6"
        contentContainerStyle={{ paddingTop: 32, paddingBottom: 24 }}
        showsVerticalScrollIndicator={false}
      >
        {/* Header */}
        <Animated.View entering={FadeIn.duration(500)}>
          <Text
            className="text-3xl font-semibold mb-2"
            style={{ color: colors.foreground }}
          >
            Your style direction
          </Text>
          <Text
            className="text-base mb-8"
            style={{ color: colors.mutedForeground, opacity: 0.8 }}
          >
            Help me understand how you like to dress. I'll use this to curate your first outfit.
          </Text>
        </Animated.View>

        {/* Gender Selection */}
        <Animated.View entering={FadeInUp.duration(400).delay(100)}>
          <Text
            className="text-lg font-semibold mb-3"
            style={{ color: colors.foreground }}
          >
            I want to be styled in...
          </Text>
          <View className="gap-2 mb-8">
            {GENDER_OPTIONS.map(option => {
              const isSelected = selectedGender === option.id;
              return (
                <TouchableOpacity
                  key={option.id}
                  onPress={() => {
                    setSelectedGender(option.id);
                    setSelectedAesthetics([]); // Reset aesthetics on gender change
                  }}
                  className="rounded-xl px-4 py-3.5"
                  style={{
                    backgroundColor: isSelected ? colors.primary + '18' : colors.secondary,
                    borderWidth: isSelected ? 1.5 : 1,
                    borderColor: isSelected ? colors.primary : colors.border,
                  }}
                  activeOpacity={0.7}
                >
                  <Text
                    className="text-base font-medium"
                    style={{ color: isSelected ? colors.primary : colors.foreground }}
                  >
                    {option.label}
                  </Text>
                  <Text
                    className="text-sm mt-0.5"
                    style={{ color: colors.mutedForeground, opacity: 0.7 }}
                  >
                    {option.subtitle}
                  </Text>
                </TouchableOpacity>
              );
            })}
          </View>
        </Animated.View>

        {/* Aesthetic Picks */}
        {selectedGender && (
          <Animated.View entering={FadeInUp.duration(400)}>
            <Text
              className="text-lg font-semibold mb-1"
              style={{ color: colors.foreground }}
            >
              My style leans toward...
            </Text>
            <Text
              className="text-sm mb-4"
              style={{ color: colors.mutedForeground, opacity: 0.7 }}
            >
              Pick up to 3
            </Text>
            <View className="flex-row flex-wrap gap-2">
              {aestheticOptions.map(option => {
                const isSelected = selectedAesthetics.includes(option.id);
                return (
                  <TouchableOpacity
                    key={option.id}
                    onPress={() => toggleAesthetic(option.id)}
                    className="rounded-xl px-4 py-3"
                    style={{
                      backgroundColor: isSelected ? colors.primary + '18' : colors.secondary,
                      borderWidth: isSelected ? 1.5 : 1,
                      borderColor: isSelected ? colors.primary : colors.border,
                      width: '48%',
                    }}
                    activeOpacity={0.7}
                  >
                    <Text
                      className="text-sm font-semibold"
                      style={{ color: isSelected ? colors.primary : colors.foreground }}
                    >
                      {option.label}
                    </Text>
                    <Text
                      className="text-xs mt-0.5"
                      style={{ color: colors.mutedForeground, opacity: 0.7 }}
                      numberOfLines={2}
                    >
                      {option.description}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>
          </Animated.View>
        )}
      </ScrollView>

      {/* Bottom CTA */}
      <View className="px-6 pb-4 pt-3" style={{ borderTopWidth: 1, borderTopColor: colors.border }}>
        <View className="flex-row gap-3">
          {onBack && (
            <TouchableOpacity
              onPress={onBack}
              className="w-12 h-12 items-center justify-center rounded-full"
              style={{ borderWidth: 2, borderColor: colors.border }}
            >
              <Text style={{ color: colors.foreground, fontSize: 20 }}>‹</Text>
            </TouchableOpacity>
          )}
          <TouchableOpacity
            onPress={() => {
              if (canContinue) {
                onComplete(selectedGender!, selectedAesthetics);
              }
            }}
            disabled={!canContinue}
            className="flex-1 rounded-full h-12 items-center justify-center"
            style={{
              backgroundColor: canContinue ? colors.primary : colors.secondary,
              opacity: canContinue ? 1 : 0.5,
            }}
            activeOpacity={0.8}
          >
            <Text
              className="font-semibold text-base"
              style={{ color: canContinue ? colors.primaryForeground : colors.mutedForeground }}
            >
              Continue
            </Text>
          </TouchableOpacity>
        </View>
      </View>
    </View>
  );
}
