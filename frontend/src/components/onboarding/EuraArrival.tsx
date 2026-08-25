import React, { useEffect, useRef, useState } from "react";
import { AccessibilityInfo, View } from "react-native";
import Animated, {
  Easing,
  useAnimatedStyle,
  useSharedValue,
  withDelay,
  withTiming,
} from "react-native-reanimated";
import { ConstellationBackdrop } from "../ui/ConstellationBackdrop";
import { MiraOrb } from "../MiraOrb";
import { useTheme } from "../../theme/ThemeContext";

interface Props {
  onComplete: () => void;
}

export function EuraArrival({ onComplete }: Props) {
  const { colors } = useTheme();
  const [reduceMotion, setReduceMotion] = useState<boolean | null>(null);
  const completedRef = useRef(false);
  const fieldOpacity = useSharedValue(0);
  const orbOpacity = useSharedValue(0);
  const orbScale = useSharedValue(0.08);
  const ringOpacity = useSharedValue(0);
  const ringScale = useSharedValue(0.35);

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
    const finish = () => {
      if (completedRef.current) return;
      completedRef.current = true;
      onComplete();
    };
    const duration = reduceMotion ? 350 : 1900;
    fieldOpacity.value = withTiming(1, { duration: reduceMotion ? 250 : 700 });
    orbOpacity.value = withDelay(reduceMotion ? 0 : 350, withTiming(1, { duration: 450 }));
    orbScale.value = withDelay(
      reduceMotion ? 0 : 300,
      withTiming(1, { duration: reduceMotion ? 300 : 900, easing: Easing.out(Easing.cubic) }),
    );
    if (!reduceMotion) {
      ringOpacity.value = withDelay(500, withTiming(0.7, { duration: 300 }));
      ringScale.value = withDelay(
        500,
        withTiming(1.75, { duration: 1100, easing: Easing.out(Easing.cubic) }),
      );
    }
    const completeTimer = setTimeout(finish, duration);
    const safetyTimer = setTimeout(finish, 2600);
    return () => {
      clearTimeout(completeTimer);
      clearTimeout(safetyTimer);
    };
  }, [fieldOpacity, onComplete, orbOpacity, orbScale, reduceMotion, ringOpacity, ringScale]);

  const fieldStyle = useAnimatedStyle(() => ({ opacity: fieldOpacity.value }));
  const orbStyle = useAnimatedStyle(() => ({
    opacity: orbOpacity.value,
    transform: [{ scale: orbScale.value }],
  }));
  const ringStyle = useAnimatedStyle(() => ({
    opacity: ringOpacity.value * (1 - Math.max(0, ringScale.value - 1)),
    transform: [{ scale: ringScale.value }],
  }));

  return (
    <View className="flex-1 items-center justify-center" accessibilityLabel="Eura is arriving">
      <Animated.View style={[{ position: "absolute", inset: 0 }, fieldStyle]}>
        <ConstellationBackdrop variant="live" />
      </Animated.View>
      {reduceMotion === false && (
        <Animated.View
          style={[
            {
              position: "absolute",
              width: 128,
              height: 128,
              borderRadius: 64,
              borderWidth: 1.5,
              borderColor: colors.primary,
            },
            ringStyle,
          ]}
        />
      )}
      <Animated.View style={orbStyle}>
        <MiraOrb state="idle" size="lg" />
      </Animated.View>
    </View>
  );
}
