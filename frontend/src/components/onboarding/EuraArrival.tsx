import React, { useEffect, useRef, useState } from "react";
import { AccessibilityInfo, View } from "react-native";
import Animated, {
  Easing,
  Extrapolation,
  interpolate,
  useAnimatedStyle,
  useSharedValue,
  withDelay,
  withTiming,
} from "react-native-reanimated";
import { ConstellationBackdrop } from "../ui/ConstellationBackdrop";
import { MiraOrb } from "../MiraOrb";
import { AppText as Text } from "../ui/AppText";
import { useTheme } from "../../theme/ThemeContext";

interface Props {
  onStart: (onAudioStart: () => void) => void;
  onComplete: () => void;
}

const ARRIVAL_DURATION_MS = 3300;
const MOTION_DURATION_MS = 2900;

// Normalized positions of the four authored hits in precision_lock.mp3. The
// animation runs on a linear clock so these stay locked to the audio rather
// than being pulled early by an easing curve.
const AUDIO_HIT = {
  orbitA: 350 / MOTION_DURATION_MS,
  orbitB: 800 / MOTION_DURATION_MS,
  orbitC: 1250 / MOTION_DURATION_MS,
  lock: 2050 / MOTION_DURATION_MS,
} as const;

/**
 * Precision Lock — Eura's one-time first-contact ceremony.
 *
 * Three differently angled orbital planes resolve into one center point, flash,
 * and reveal the production orb. The A-major cue is started by
 * useOnboardingBeats on the same mount and finishes just before this component
 * hands playback to the spoken intro.
 */
export function EuraArrival({ onStart, onComplete }: Props) {
  const { colors } = useTheme();
  const [reduceMotion, setReduceMotion] = useState<boolean | null>(null);
  const completedRef = useRef(false);
  const progress = useSharedValue(0);
  const finishOpacity = useSharedValue(0);

  useEffect(() => {
    let settled = false;
    const fallback = setTimeout(() => {
      if (!settled) setReduceMotion(true);
    }, 200);
    AccessibilityInfo.isReduceMotionEnabled()
      .then((enabled) => {
        settled = true;
        clearTimeout(fallback);
        setReduceMotion(enabled);
      })
      .catch(() => {
        settled = true;
        clearTimeout(fallback);
        setReduceMotion(true);
      });
    return () => {
      settled = true;
      clearTimeout(fallback);
    };
  }, []);

  useEffect(() => {
    if (reduceMotion === null) return;
    let motionStarted = false;
    let completeTimer: ReturnType<typeof setTimeout> | undefined;
    let safetyTimer: ReturnType<typeof setTimeout> | undefined;
    const finish = () => {
      if (completedRef.current) return;
      completedRef.current = true;
      onComplete();
    };

    const startMotion = () => {
      if (motionStarted) return;
      motionStarted = true;
      const duration = reduceMotion ? 350 : ARRIVAL_DURATION_MS;
      progress.value = withTiming(1, {
        duration: reduceMotion ? 280 : MOTION_DURATION_MS,
        easing: Easing.linear,
      });
      finishOpacity.value = withDelay(
        reduceMotion ? 0 : 2650,
        withTiming(1, { duration: reduceMotion ? 240 : 600, easing: Easing.out(Easing.ease) }),
      );
      completeTimer = setTimeout(finish, duration);
      safetyTimer = setTimeout(finish, reduceMotion ? 900 : 4300);
    };

    // Reduced Motion skips the ceremony audio. Otherwise the native player's
    // start callback becomes the animation's zero point. The fallback preserves
    // a usable silent flow if audio setup stalls or fails.
    let audioStartFallback: ReturnType<typeof setTimeout> | undefined;
    if (reduceMotion) {
      startMotion();
    } else {
      onStart(startMotion);
      audioStartFallback = setTimeout(startMotion, 400);
    }

    return () => {
      if (audioStartFallback) clearTimeout(audioStartFallback);
      if (completeTimer) clearTimeout(completeTimer);
      if (safetyTimer) clearTimeout(safetyTimer);
    };
  }, [finishOpacity, onComplete, onStart, progress, reduceMotion]);

  const orbitAStyle = useAnimatedStyle(() => ({
    opacity: interpolate(progress.value, [0, AUDIO_HIT.orbitA, 0.82, 1], [0, 0.95, 0.72, 0.16]),
    transform: [
      { rotate: `${interpolate(progress.value, [0, 1], [-130, 374])}deg` },
      { scale: interpolate(progress.value, [0, 0.82, 1], [0.1, 1, 1]) },
    ],
  }));
  const orbitBStyle = useAnimatedStyle(() => ({
    opacity: interpolate(
      progress.value,
      [AUDIO_HIT.orbitA, AUDIO_HIT.orbitB, 0.84, 1],
      [0, 0.9, 0.7, 0.14],
    ),
    transform: [
      { rotate: `${interpolate(progress.value, [0, 1], [260, -284])}deg` },
      { scale: interpolate(progress.value, [0, 0.84, 1], [0.1, 1, 1]) },
    ],
  }));
  const orbitCStyle = useAnimatedStyle(() => ({
    opacity: interpolate(
      progress.value,
      [AUDIO_HIT.orbitB, AUDIO_HIT.orbitC, 0.86, 1],
      [0, 0.86, 0.66, 0.12],
    ),
    transform: [
      { rotate: `${interpolate(progress.value, [0, 1], [-250, 312])}deg` },
      { scale: interpolate(progress.value, [0, 0.86, 1], [0.1, 1, 1]) },
    ],
  }));
  const nodeStyle = useAnimatedStyle(() => ({
    opacity: interpolate(progress.value, [0, 0.16, 0.72, 0.9], [0, 1, 1, 0]),
    transform: [
      {
        translateX: interpolate(
          progress.value,
          [0, 0.72, 0.9],
          [-172, 147, 0],
          Extrapolation.CLAMP,
        ),
      },
      {
        translateY: interpolate(progress.value, [0, 0.72, 0.9], [-32, 39, 0], Extrapolation.CLAMP),
      },
      { scale: interpolate(progress.value, [0, 0.72, 0.9], [0.4, 1.25, 2.2]) },
    ],
  }));
  const lockStyle = useAnimatedStyle(() => ({
    opacity: interpolate(
      progress.value,
      [AUDIO_HIT.lock - 0.025, AUDIO_HIT.lock, 0.9],
      [0, 1, 0],
      Extrapolation.CLAMP,
    ),
    transform: [
      {
        scale: interpolate(
          progress.value,
          [AUDIO_HIT.lock - 0.025, 0.9],
          [0.1, 7],
          Extrapolation.CLAMP,
        ),
      },
    ],
  }));
  const orbStyle = useAnimatedStyle(() => ({
    opacity: interpolate(
      progress.value,
      [AUDIO_HIT.lock - 0.04, AUDIO_HIT.lock + 0.06],
      [0, 1],
      Extrapolation.CLAMP,
    ),
    transform: [
      {
        scale: interpolate(progress.value, [0.68, 0.86, 1], [0.08, 1.12, 1], Extrapolation.CLAMP),
      },
      { rotate: `${interpolate(progress.value, [0.68, 0.86, 1], [-42, 4, 0])}deg` },
    ],
  }));
  const finishStyle = useAnimatedStyle(() => ({ opacity: finishOpacity.value }));
  const nameStyle = useAnimatedStyle(() => ({
    opacity: interpolate(progress.value, [0.88, 1], [0, 1], Extrapolation.CLAMP),
    transform: [
      { translateY: interpolate(progress.value, [0.88, 1], [10, 0], Extrapolation.CLAMP) },
    ],
  }));

  const orbit = (width: number, height: number, borderColor: string, style: object) => (
    <Animated.View
      style={[
        {
          position: "absolute",
          left: "50%",
          top: "42%",
          width,
          height,
          marginLeft: -width / 2,
          marginTop: -height / 2,
          borderRadius: Math.max(width, height) / 2,
          borderWidth: 1,
          borderColor,
          shadowColor: borderColor,
          shadowOpacity: 0.3,
          shadowRadius: 14,
        },
        style,
      ]}
    />
  );

  return (
    <View
      className="flex-1 overflow-hidden"
      style={{ backgroundColor: "#0B0910" }}
      accessibilityLabel="Eura is arriving"
    >
      <View className="absolute inset-0" style={{ opacity: 0.5 }}>
        <ConstellationBackdrop variant="live" />
      </View>

      {reduceMotion === false && (
        <>
          {orbit(344, 122, "rgba(220, 185, 233, 0.72)", orbitAStyle)}
          {orbit(302, 148, "rgba(232, 164, 178, 0.64)", orbitBStyle)}
          {orbit(364, 176, "rgba(154, 140, 212, 0.58)", orbitCStyle)}
          <Animated.View
            style={[
              {
                position: "absolute",
                left: "50%",
                top: "42%",
                width: 9,
                height: 9,
                marginLeft: -4.5,
                marginTop: -4.5,
                borderRadius: 5,
                backgroundColor: "#F9EDFF",
                shadowColor: "#E5C1F4",
                shadowOpacity: 0.95,
                shadowRadius: 10,
              },
              nodeStyle,
            ]}
          />
          <Animated.View
            style={[
              {
                position: "absolute",
                left: "50%",
                top: "42%",
                width: 34,
                height: 34,
                marginLeft: -17,
                marginTop: -17,
                borderRadius: 17,
                backgroundColor: "#FFFBEF",
                shadowColor: "#D39CE5",
                shadowOpacity: 0.9,
                shadowRadius: 30,
              },
              lockStyle,
            ]}
          />
        </>
      )}

      <Animated.View
        className="absolute inset-0"
        style={[{ backgroundColor: colors.background }, finishStyle]}
      />
      <Animated.View
        style={[
          {
            position: "absolute",
            left: "50%",
            top: "42%",
            marginLeft: -64,
            marginTop: -64,
          },
          orbStyle,
        ]}
      >
        <MiraOrb state="idle" size="lg" />
      </Animated.View>
      <Animated.View
        style={[
          {
            position: "absolute",
            left: 0,
            right: 0,
            top: "64%",
            alignItems: "center",
          },
          nameStyle,
        ]}
      >
        <Text className="font-display text-3xl" style={{ color: colors.foreground }}>
          Eura
        </Text>
      </Animated.View>
    </View>
  );
}
