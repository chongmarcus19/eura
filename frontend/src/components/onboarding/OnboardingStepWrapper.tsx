import React from "react";
import { View, Text, TouchableOpacity } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import Animated, { FadeInRight, FadeOutLeft } from "react-native-reanimated";
import { ChevronLeft, ChevronRight } from "lucide-react-native";
import { Button } from "../ui/Button";
import { useTheme } from "../../theme/ThemeContext";

interface OnboardingStepWrapperProps {
  /** Current step index (0-based) */
  currentStep: number;
  /** Total number of onboarding steps */
  totalSteps: number;
  /** Label for the primary CTA */
  ctaLabel?: string;
  /** Whether the CTA is disabled */
  ctaDisabled?: boolean;
  /** Called when the primary CTA is pressed */
  onNext: () => void;
  /** Called when the back button is pressed */
  onBack?: () => void;
  /** Called when "Skip for now" is pressed */
  onSkip?: () => void;
  /** Whether to show the skip link */
  showSkip?: boolean;
  /** Children rendered in the scrollable content area */
  children: React.ReactNode;
}

export function OnboardingStepWrapper({
  currentStep,
  totalSteps,
  ctaLabel = "Next",
  ctaDisabled = false,
  onNext,
  onBack,
  onSkip,
  showSkip = true,
  children,
}: OnboardingStepWrapperProps) {
  const { colors } = useTheme();

  return (
    <View className="flex-1" style={{ backgroundColor: colors.background }}>
      {/* Progress Bar */}
      <View className="flex-row h-1" style={{ backgroundColor: colors.secondary }}>
        {Array.from({ length: totalSteps }).map((_, i) => (
          <View
            key={i}
            className="flex-1 h-full"
            style={{ backgroundColor: i <= currentStep ? colors.primary : colors.secondary }}
          />
        ))}
      </View>

      <SafeAreaView className="flex-1">
        {/* Animated content */}
        <Animated.View
          key={currentStep}
          entering={FadeInRight.duration(300)}
          exiting={FadeOutLeft.duration(300)}
          className="flex-1"
        >
          {children}
        </Animated.View>

        {/* Bottom navigation */}
        <View
          className="px-6 pb-4 pt-3"
          style={{ borderTopWidth: 1, borderTopColor: colors.border }}
        >
          <View className="flex-row gap-3">
            {onBack && (
              <TouchableOpacity
                onPress={onBack}
                className="w-12 h-12 items-center justify-center rounded-full"
                style={{ borderWidth: 2, borderColor: colors.border }}
              >
                <ChevronLeft size={24} color={colors.foreground} />
              </TouchableOpacity>
            )}
            <Button
              onPress={onNext}
              className="flex-1 rounded-full h-12"
              style={{ backgroundColor: colors.primary }}
              disabled={ctaDisabled}
            >
              <View className="flex-row items-center justify-center">
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="font-semibold text-base mr-2"
                >
                  {ctaLabel}
                </Text>
                <ChevronRight size={20} color={colors.primaryForeground} />
              </View>
            </Button>
          </View>
          {showSkip && onSkip && (
            <TouchableOpacity onPress={onSkip} className="mt-3">
              <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-center">
                Skip for now
              </Text>
            </TouchableOpacity>
          )}
        </View>
      </SafeAreaView>
    </View>
  );
}
