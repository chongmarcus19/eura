import { AppText as Text } from "../ui/AppText";
/**
 * StyleStep — Beat 3 of onboarding: gender presentation + aesthetic picks.
 *
 * Now CONTROLLED by useOnboardingBeats, which owns the selections — they still
 * feed style_dna.aesthetic_references for mart + coaching even though Beat 5's
 * personalized readback (which used to key off them too) was cut (board
 * first-session-coaching #6). The option data below is unchanged from the
 * wizard this replaced.
 *
 * Two behaviour changes from the wizard version:
 *   - 0 chips is allowed. The spec permits skipping entirely (Eura falls back to
 *     mid-register coaching).
 *   - Picks render as a chip row rather than a 2-col description grid — the beat
 *     is ~15s and reading eight descriptions does not fit in it.
 *
 * Gender ids are deliberately unchanged: set_onboarding_gender writes them
 * verbatim to users.gender_preference AND normalizes to known_facts
 * .clothing_gender. New ids would break knowledge routing.
 */

import React, { useState } from "react";
import { View, TouchableOpacity, ScrollView } from "react-native";
import Animated, { FadeIn, FadeInUp } from "react-native-reanimated";
import { useTheme } from "../../theme/ThemeContext";

// Taste is not gendered. Collection routing happens above; every user gets the
// same vocabulary and the backend retains aliases for legacy `rugged` values.
const AESTHETICS: AestheticOption[] = [
  {
    id: "minimalist",
    label: "Minimalist",
    description: "Clean lines, neutral palette, less is more",
  },
  { id: "classic", label: "Classic", description: "Timeless pieces, polished and refined" },
  { id: "streetwear", label: "Streetwear", description: "Urban edge, sneakers, oversized fits" },
  {
    id: "bohemian",
    label: "Bohemian",
    description: "Flowy fabrics, earth tones, layered textures",
  },
  {
    id: "preppy",
    label: "Preppy",
    description: "Collegiate polish, structured fits, clean layers",
  },
  { id: "edgy", label: "Edgy", description: "Leather, dark tones, statement pieces" },
  { id: "athleisure", label: "Athleisure", description: "Sporty comfort meets everyday style" },
  {
    id: "smart-casual",
    label: "Smart Casual",
    description: "Relaxed tailoring, versatile essentials",
  },
  { id: "workwear", label: "Workwear", description: "Utility, heritage fabrics, durable layers" },
  { id: "tailored", label: "Tailored", description: "Construction-led, sharp, intentional lines" },
  {
    id: "print-led",
    label: "Bold Prints",
    description: "Pattern, color, expressive statement pieces",
  },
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
  { id: "womenswear", label: "Womenswear", subtitle: "Style me from women's collections" },
  { id: "menswear", label: "Menswear", subtitle: "Style me from men's collections" },
  { id: "both-fluid", label: "Both / Fluid", subtitle: "Pull from everything" },
];

interface StyleStepProps {
  gender: string | null;
  chips: string[];
  onSelectGender: (id: string) => void;
  onToggleChip: (id: string) => void;
  onConfirm: () => void;
}

export function StyleStep({
  gender,
  chips,
  onSelectGender,
  onToggleChip,
  onConfirm,
}: StyleStepProps) {
  const { colors } = useTheme();
  const [isConfirming, setIsConfirming] = useState(false);

  // Gender is the only requirement — it routes menswear/womenswear knowledge
  // from session 1. Chips are optional by design.
  const canContinue = !!gender && !isConfirming;

  return (
    <View className="flex-1">
      <ScrollView
        className="flex-1 px-6"
        contentContainerStyle={{ paddingTop: 32, paddingBottom: 24 }}
        showsVerticalScrollIndicator={false}
      >
        <Animated.View entering={FadeIn.duration(500)}>
          <Text className="font-display text-3xl mb-2" style={{ color: colors.foreground }}>
            Pick your lane
          </Text>
        </Animated.View>

        <Animated.View entering={FadeInUp.duration(400).delay(100)} className="mt-8">
          <Text className="text-lg font-semibold mb-3" style={{ color: colors.foreground }}>
            I want to be styled in...
          </Text>
          <View className="gap-2 mb-8">
            {GENDER_OPTIONS.map((option) => {
              const isSelected = gender === option.id;
              return (
                <TouchableOpacity
                  key={option.id}
                  onPress={() => onSelectGender(option.id)}
                  disabled={isConfirming}
                  className="rounded-xl px-4 py-3.5"
                  style={{
                    backgroundColor: isSelected ? colors.primary + "18" : colors.secondary,
                    borderWidth: isSelected ? 1.5 : 1,
                    borderColor: isSelected ? colors.primary : colors.border,
                  }}
                  activeOpacity={0.7}
                  accessibilityRole="button"
                  accessibilityState={{ selected: isSelected, disabled: isConfirming }}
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

        {gender && (
          <Animated.View entering={FadeInUp.duration(400)}>
            <Text className="text-lg font-semibold mb-1" style={{ color: colors.foreground }}>
              My style leans toward...
            </Text>
            <Text className="text-sm mb-4" style={{ color: colors.mutedForeground, opacity: 0.7 }}>
              Up to 3 — optional
            </Text>
            <View className="flex-row flex-wrap gap-2">
              {AESTHETICS.map((option) => {
                const isSelected = chips.includes(option.id);
                const atLimit = !isSelected && chips.length >= 3;
                const isDisabled = isConfirming || atLimit;
                return (
                  <TouchableOpacity
                    key={option.id}
                    onPress={() => onToggleChip(option.id)}
                    disabled={isDisabled}
                    className="rounded-full px-4 py-2.5"
                    style={{
                      backgroundColor: isSelected ? colors.primary + "18" : colors.secondary,
                      borderWidth: isSelected ? 1.5 : 1,
                      borderColor: isSelected ? colors.primary : colors.border,
                      opacity: atLimit ? 0.4 : 1,
                    }}
                    activeOpacity={0.7}
                    accessibilityRole="button"
                    accessibilityState={{ selected: isSelected, disabled: isDisabled }}
                  >
                    <Text
                      className="text-sm font-semibold"
                      style={{ color: isSelected ? colors.primary : colors.foreground }}
                    >
                      {option.label}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>
          </Animated.View>
        )}
      </ScrollView>

      <View className="px-6 pb-4 pt-3" style={{ borderTopWidth: 1, borderTopColor: colors.border }}>
        <TouchableOpacity
          onPress={() => {
            if (canContinue) {
              setIsConfirming(true);
              onConfirm();
            }
          }}
          disabled={!gender || isConfirming}
          className="w-full rounded-full h-12 items-center justify-center"
          style={{
            backgroundColor: gender ? colors.primary : colors.secondary,
            opacity: gender ? 1 : 0.5,
          }}
          activeOpacity={0.8}
          accessibilityRole="button"
        >
          <Text
            className="font-semibold text-base"
            style={{ color: gender ? colors.primaryForeground : colors.mutedForeground }}
          >
            {isConfirming ? "Locked in" : "Continue"}
          </Text>
        </TouchableOpacity>
      </View>
    </View>
  );
}
