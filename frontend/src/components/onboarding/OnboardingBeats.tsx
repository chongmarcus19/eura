/**
 * OnboardingBeats — the Beat 2-5 overlay.
 *
 * Renders full-bleed above LiveScreen while the beats run, then unmounts and
 * leaves the user on a Live screen whose Hume socket is already connected.
 * Deliberately has NO progress indicator: the spec treats a progress bar as
 * framing onboarding as a gate before the product rather than the product.
 */

import React from "react";
import { View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import Animated, { FadeIn } from "react-native-reanimated";
import { AppText as Text } from "../ui/AppText";
import { MiraOrb } from "../MiraOrb";
import { StyleStep } from "./StyleStep";
import { PinterestStep } from "./PinterestStep";
import { useTheme } from "../../theme/ThemeContext";
import type { Beat } from "../../hooks/useOnboardingBeats";

interface OnboardingBeatsProps {
  beat: Beat;
  isSpeaking: boolean;
  gender: string | null;
  chips: string[];
  onSelectGender: (id: string) => void;
  onToggleChip: (id: string) => void;
  onConfirmLane: () => void;
  onLeavePinterest: () => void;
}

export function OnboardingBeats({
  beat,
  isSpeaking,
  gender,
  chips,
  onSelectGender,
  onToggleChip,
  onConfirmLane,
  onLeavePinterest,
}: OnboardingBeatsProps) {
  const { colors } = useTheme();

  return (
    <Animated.View
      entering={FadeIn.duration(400)}
      className="absolute inset-0 z-50"
      style={{ backgroundColor: colors.background }}
    >
      <SafeAreaView className="flex-1">
        {/* Beat 2 — meeting her. She talks, the user watches. No controls on
            purpose: the first thing that happens is a person showing up. */}
        {beat === 2 && (
          <View className="flex-1 items-center justify-center px-8">
            <MiraOrb state={isSpeaking ? "listening" : "idle"} size="lg" />
          </View>
        )}

        {/* Beats 3 and 4 are the two beats the user DOES something on, and they were
            the two with no orb — the clips played over a form and a Pinterest button,
            which reads as an app making noise rather than a person talking. Rendered
            here in the shell rather than inside StyleStep / PinterestStep: both own
            their own scrolling layout, and neither should have to know it is being
            hosted by the beats. Small size — she is presiding, not performing. */}
        {(beat === 3 || beat === 4) && (
          <View className="items-center pt-2 pb-3">
            <MiraOrb state={isSpeaking ? "listening" : "idle"} size="sm" />
          </View>
        )}

        {beat === 3 && (
          <StyleStep
            gender={gender}
            chips={chips}
            onSelectGender={onSelectGender}
            onToggleChip={onToggleChip}
            onConfirm={onConfirmLane}
          />
        )}

        {/* Both paths land on Beat 5. Skipping costs no data — the flow past
            here is identical, which is what lets Skip be offered honestly. */}
        {beat === 4 && <PinterestStep onComplete={onLeavePinterest} onSkip={onLeavePinterest} />}

        {/* Beat 5 — the readback. The aha moment: she proves she was paying
            attention before the user has said a word. */}
        {beat === 5 && (
          <View className="flex-1 items-center justify-center px-8">
            <MiraOrb state={isSpeaking ? "listening" : "idle"} size="lg" />
          </View>
        )}

        {beat !== 3 && beat !== 4 && (
          <View className="items-center pb-8">
            <Text className="text-sm" style={{ color: colors.mutedForeground, opacity: 0.6 }}>
              Eura
            </Text>
          </View>
        )}
      </SafeAreaView>
    </Animated.View>
  );
}
