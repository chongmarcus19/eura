/**
 * OnboardingBeats — the Beat 2-5 overlay (Beat 3.5 included; see the Beat type
 * for why the location beat is numbered fractionally).
 *
 * Renders full-bleed above LiveScreen while the beats run, then unmounts and
 * leaves the user on a Live screen whose Hume socket is already connected.
 * Deliberately has NO progress indicator: the spec treats a progress bar as
 * framing onboarding as a gate before the product rather than the product.
 */

import React from "react";
import { View } from "react-native";
import { AppText as Text } from "../ui/AppText";
import { SafeAreaView } from "react-native-safe-area-context";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import type { SharedValue } from "react-native-reanimated";
import { MiraOrb } from "../MiraOrb";
import { StyleStep } from "./StyleStep";
import { LocationStep } from "./LocationStep";
import { PinterestStep } from "./PinterestStep";
import { useTheme } from "../../theme/ThemeContext";
import type { Beat } from "../../hooks/useOnboardingBeats";
import { EuraArrival } from "./EuraArrival";

interface OnboardingBeatsProps {
  beat: Beat;
  isSpeaking: boolean;
  audioLevel: SharedValue<number>;
  arrivalReady: boolean;
  subtitle: string | null;
  gender: string | null;
  chips: string[];
  laneConfirmed: boolean;
  onSelectGender: (id: string) => void;
  onToggleChip: (id: string) => void;
  onConfirmLane: () => void;
  onLeaveLocation: () => void;
  onLeavePinterest: () => void;
  onArrivalStart: (onAudioStart: () => void) => void;
  onArrivalComplete: () => void;
}

/** A stable two-line rail: captions change inside it without covering the beat. */
function CaptionRail({ subtitle }: { subtitle: string | null }) {
  const { colors } = useTheme();
  return (
    <View
      pointerEvents="none"
      accessibilityLiveRegion="polite"
      accessibilityRole="text"
      className="relative h-16 w-full justify-center items-center"
    >
      {subtitle && (
        <Animated.View
          key={subtitle}
          entering={FadeIn.duration(150)}
          exiting={FadeOut.duration(150)}
          className="absolute items-center"
          style={{ left: 24, right: 24 }}
        >
          <View
            className="rounded-xl px-4 py-2"
            style={{ backgroundColor: colors.secondary + "D9", maxWidth: 560 }}
          >
            <Text className="text-center text-base leading-6" style={{ color: colors.foreground }}>
              {subtitle}
            </Text>
          </View>
        </Animated.View>
      )}
    </View>
  );
}

export function OnboardingBeats({
  beat,
  isSpeaking,
  audioLevel,
  arrivalReady,
  subtitle,
  gender,
  chips,
  laneConfirmed,
  onSelectGender,
  onToggleChip,
  onConfirmLane,
  onLeaveLocation,
  onLeavePinterest,
  onArrivalStart,
  onArrivalComplete,
}: OnboardingBeatsProps) {
  const { colors } = useTheme();

  return (
    <Animated.View
      entering={FadeIn.duration(400)}
      exiting={FadeOut.duration(500)}
      className="absolute inset-0 z-50"
      style={{ backgroundColor: colors.background }}
    >
      <SafeAreaView className="flex-1">
        {/* Beat 2 — meeting her. She talks, the user watches. No controls on
            purpose: the first thing that happens is a person showing up. */}
        {beat === 2 && (
          <>
            {!arrivalReady && (
              <Animated.View exiting={FadeOut.duration(450)} className="absolute inset-0">
                <EuraArrival onStart={onArrivalStart} onComplete={onArrivalComplete} />
              </Animated.View>
            )}
            {arrivalReady && (
              <Animated.View
                entering={FadeIn.duration(450)}
                className="absolute inset-0 items-center justify-center px-8"
              >
                <MiraOrb
                  state={isSpeaking ? "speaking" : "idle"}
                  size="lg"
                  audioLevel={audioLevel}
                />
                {/* Long intro captions grow beyond the fixed rail; reserve enough
                    space that their top edge never crowds the orb. */}
                <View className="h-8" />
                <CaptionRail subtitle={subtitle} />
              </Animated.View>
            )}
          </>
        )}

        {/* Beats 3 and 4 are the two beats the user DOES something on, and they were
            the two with no orb — the clips played over a form and a Pinterest button,
            which reads as an app making noise rather than a person talking. Rendered
            here in the shell rather than inside StyleStep / PinterestStep: both own
            their own scrolling layout, and neither should have to know it is being
            hosted by the beats. Small size — she is presiding, not performing. */}
        {((beat === 3 && !laneConfirmed) || beat === 3.5 || beat === 4) && (
          <>
            <View className="items-center pt-2 pb-1">
              <MiraOrb state={isSpeaking ? "speaking" : "idle"} size="sm" audioLevel={audioLevel} />
            </View>
            <CaptionRail subtitle={subtitle} />
          </>
        )}

        {beat === 3 && !laneConfirmed && (
          <StyleStep
            gender={gender}
            chips={chips}
            onSelectGender={onSelectGender}
            onToggleChip={onToggleChip}
            onConfirm={onConfirmLane}
          />
        )}

        {/* The form leaves on tap, before audio or persistence can introduce a
            silent pause. Eura owns the short reaction beat on a clean stage. */}
        {beat === 3 && laneConfirmed && (
          <Animated.View
            entering={FadeIn.duration(220)}
            className="absolute inset-0 items-center justify-center px-8"
          >
            <MiraOrb state={isSpeaking ? "speaking" : "idle"} size="lg" audioLevel={audioLevel} />
            <View className="h-3" />
            <CaptionRail subtitle={subtitle} />
          </Animated.View>
        )}

        {/* Beat 3.5 — the city ask. Placed after the aesthetic picker rather than
            before it: by here the user is already making choices about themselves,
            so a second one reads as continuation instead of as a form. Skipping
            costs only weather; see LocationStep on why this is not the GPS ask
            that #775.2 cut. */}
        {beat === 3.5 && <LocationStep onComplete={onLeaveLocation} onSkip={onLeaveLocation} />}

        {/* Both paths land on Beat 5. Skipping costs no data — the flow past
            here is identical, which is what lets Skip be offered honestly. */}
        {beat === 4 && <PinterestStep onComplete={onLeavePinterest} onSkip={onLeavePinterest} />}

        {/* Beat 5 — connecting. No personalized line anymore (board
            first-session-coaching #6, the readback lines didn't land) — she
            just settles in while Hume connects, then asks the opener. */}
        {beat === 5 && (
          <View className="flex-1 items-center justify-center px-8">
            <MiraOrb state="thinking" size="lg" audioLevel={audioLevel} />
            <View className="h-8" />
            <Text className="text-sm" style={{ color: colors.mutedForeground, opacity: 0.8 }}>
              Eura is getting ready...
            </Text>
          </View>
        )}
      </SafeAreaView>
    </Animated.View>
  );
}
