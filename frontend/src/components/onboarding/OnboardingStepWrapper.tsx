import React from 'react';
import { View, Text, TouchableOpacity } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import Animated, { FadeInRight, FadeOutLeft } from 'react-native-reanimated';
import { ChevronLeft, ChevronRight } from 'lucide-react-native';
import { Button } from '../ui/Button';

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
  ctaLabel = 'Next',
  ctaDisabled = false,
  onNext,
  onBack,
  onSkip,
  showSkip = true,
  children,
}: OnboardingStepWrapperProps) {
  return (
    <View className="flex-1 bg-[#F7F6F3]">
      {/* Progress Bar */}
      <View className="flex-row h-1 bg-[#E6E5E1]">
        {Array.from({ length: totalSteps }).map((_, i) => (
          <View
            key={i}
            className={`flex-1 h-full ${i <= currentStep ? 'bg-[#A2A7F2]' : 'bg-[#E6E5E1]'}`}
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
        <View className="px-6 pb-4 pt-3 border-t border-[#E6E5E1]">
          <View className="flex-row gap-3">
            {onBack && (
              <TouchableOpacity
                onPress={onBack}
                className="w-12 h-12 items-center justify-center rounded-full border-2 border-[#E6E5E1]"
              >
                <ChevronLeft size={24} color="#0D0D0F" />
              </TouchableOpacity>
            )}
            <Button
              onPress={onNext}
              className="flex-1 bg-[#A2A7F2] rounded-full h-12"
              disabled={ctaDisabled}
            >
              <View className="flex-row items-center justify-center">
                <Text className="text-[#F7F6F3] font-semibold text-base mr-2">
                  {ctaLabel}
                </Text>
                <ChevronRight size={20} color="#F7F6F3" />
              </View>
            </Button>
          </View>
          {showSkip && onSkip && (
            <TouchableOpacity onPress={onSkip} className="mt-3">
              <Text className="text-center text-[#1C1C20]/60">
                Skip for now
              </Text>
            </TouchableOpacity>
          )}
        </View>
      </SafeAreaView>
    </View>
  );
}
