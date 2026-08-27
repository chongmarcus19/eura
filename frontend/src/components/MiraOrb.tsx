import React, { useEffect } from "react";
import { Pressable, View } from "react-native";
import Animated, {
  type SharedValue,
  cancelAnimation,
  useSharedValue,
  useAnimatedStyle,
  withRepeat,
  withTiming,
  withSpring,
  Easing,
} from "react-native-reanimated";
import { useIsFocused } from "@react-navigation/native";
import { LinearGradient } from "expo-linear-gradient";
import { useTheme } from "../theme/ThemeContext";

interface MiraOrbProps {
  state?: "idle" | "listening" | "thinking" | "speaking";
  size?: "sm" | "md" | "lg";
  onPress?: () => void;
  audioLevel?: number | SharedValue<number>;
}

export function MiraOrb({ state = "idle", size = "md", onPress, audioLevel = 0 }: MiraOrbProps) {
  const { colors } = useTheme();
  // The orb's loops are infinite (withRepeat(-1)), and nothing ever stopped them.
  // Screens in the tab pager never unmount once visited, so an orb on a screen two
  // swipes away kept driving scale, opacity and a 20s rotation on the UI thread
  // forever — including through the pager gesture the user is currently making.
  const isFocused = useIsFocused();
  const pulseScale = useSharedValue(1);
  const pulseOpacity = useSharedValue(0.8);
  const rotation = useSharedValue(0);
  const rippleScale = useSharedValue(1);
  const rippleOpacity = useSharedValue(0);
  const numericAudioLevel = useSharedValue(typeof audioLevel === "number" ? audioLevel : 0);
  const outputLevel = typeof audioLevel === "number" ? numericAudioLevel : audioLevel;
  const hasReactiveAudioLevel = typeof audioLevel !== "number";

  const sizes = {
    sm: 48,
    md: 80,
    lg: 128,
  };

  const orbSize = sizes[size];

  // Pulsation animation based on state
  useEffect(() => {
    if (!isFocused) {
      cancelAnimation(pulseScale);
      cancelAnimation(pulseOpacity);
      return;
    }
    // A measured output level owns the speaking motion. Layering the old fixed
    // 700ms pulse on top made genuine phoneme-level changes read as an unrelated
    // metronome. Numeric callers retain the legacy fallback; SharedValue callers
    // (onboarding envelopes and live Hume output) get audio-only movement.
    if (state === "speaking" && hasReactiveAudioLevel) {
      pulseScale.value = withTiming(1, { duration: 100 });
      pulseOpacity.value = withTiming(1, { duration: 100 });
      return;
    }

    // "speaking" gets its own rhythm, distinct from "listening": quicker and a
    // touch punchier — she's producing sound, not waiting on it — and with no
    // ripple ring (the ripple means "I'm hearing you", which would be backwards
    // while she's the one talking).
    const scaleRange =
      state === "listening" ? [1, 1.15, 1] : state === "speaking" ? [1, 1.12, 1] : [1, 1.05, 1];
    const opacityRange =
      state === "listening" ? [1, 0.7, 1] : state === "speaking" ? [1, 0.75, 1] : [0.8, 1, 0.8];
    const duration = state === "listening" ? 1000 : state === "speaking" ? 700 : 2000;

    pulseScale.value = withRepeat(
      withTiming(scaleRange[1], {
        duration: duration / 2,
        easing: Easing.inOut(Easing.ease),
      }),
      -1,
      true,
    );

    pulseOpacity.value = withRepeat(
      withTiming(opacityRange[1], {
        duration: duration / 2,
        easing: Easing.inOut(Easing.ease),
      }),
      -1,
      true,
    );
  }, [hasReactiveAudioLevel, isFocused, pulseOpacity, pulseScale, state]);

  // Rotation animation
  useEffect(() => {
    if (!isFocused) {
      cancelAnimation(rotation);
      return;
    }
    // Reset before restarting. withRepeat(..., false) replays the same
    // withTiming(360) each cycle, so resuming from a mid-flight angle would run
    // one partial sweep and then sit at 360 animating nothing at all. The jump
    // is invisible — it only ever happens behind a screen transition.
    rotation.value = 0;
    rotation.value = withRepeat(
      withTiming(360, {
        duration: 20000,
        easing: Easing.linear,
      }),
      -1,
      false,
    );
  }, [isFocused, rotation]);

  // Listening ripple effect
  useEffect(() => {
    if (!isFocused) {
      cancelAnimation(rippleScale);
      cancelAnimation(rippleOpacity);
      return;
    }
    if (state === "listening") {
      rippleScale.value = withRepeat(
        withTiming(1.8, {
          duration: 1500,
          easing: Easing.out(Easing.ease),
        }),
        -1,
        false,
      );
      rippleOpacity.value = withRepeat(
        withTiming(0, {
          duration: 1500,
          easing: Easing.out(Easing.ease),
        }),
        -1,
        false,
      );
    }
  }, [isFocused, rippleOpacity, rippleScale, state]);

  // Keep numeric callers compatible; sampled output uses a SharedValue and
  // never re-renders the orb tree per PCM frame.
  useEffect(() => {
    if (typeof audioLevel === "number") numericAudioLevel.value = audioLevel;
  }, [audioLevel, numericAudioLevel]);

  const outerGlowStyle = useAnimatedStyle(() => ({
    transform: [
      { scale: pulseScale.value * (state === "speaking" ? 1 + outputLevel.value * 0.14 : 1) },
    ],
    opacity: pulseOpacity.value * (state === "speaking" ? 0.4 + outputLevel.value * 0.25 : 0.4),
  }));

  const middleRingStyle = useAnimatedStyle(() => ({
    transform: [
      { scale: pulseScale.value * (state === "speaking" ? 1 + outputLevel.value * 0.1 : 1) },
    ],
    opacity: pulseOpacity.value * 0.6,
  }));

  const coreOrbStyle = useAnimatedStyle(() => ({
    transform: [{ rotate: `${rotation.value}deg` }],
  }));

  const rippleStyle = useAnimatedStyle(() => ({
    transform: [{ scale: rippleScale.value }],
    opacity: rippleOpacity.value * 0.8,
  }));

  const pressScale = useSharedValue(1);
  const pressStyle = useAnimatedStyle(() => ({
    transform: [{ scale: pressScale.value }],
  }));

  const handlePressIn = () => {
    pressScale.value = withSpring(0.95, {
      damping: 15,
      stiffness: 150,
    });
  };

  const handlePressOut = () => {
    pressScale.value = withSpring(1, {
      damping: 15,
      stiffness: 150,
    });
  };

  const orbStateLabel =
    state === "listening"
      ? "Eura is listening"
      : state === "thinking"
        ? "Eura is thinking"
        : state === "speaking"
          ? "Eura is speaking"
          : "Eura voice assistant";
  const orbHint = onPress
    ? state === "idle"
      ? "Double tap to activate Eura"
      : "Double tap to stop"
    : undefined;

  return (
    <Pressable
      onPress={onPress}
      onPressIn={handlePressIn}
      onPressOut={handlePressOut}
      style={{ width: orbSize, height: orbSize }}
      accessibilityRole="button"
      accessibilityLabel={orbStateLabel}
      accessibilityHint={orbHint}
    >
      <Animated.View
        style={[
          {
            width: orbSize,
            height: orbSize,
            position: "relative",
          },
          pressStyle,
        ]}
      >
        {/* Outer glow ring — evergreen anchors the assistant's active state. */}
        <Animated.View
          style={[
            {
              position: "absolute",
              width: orbSize,
              height: orbSize,
              borderRadius: orbSize / 2,
              backgroundColor: colors.primary,
            },
            outerGlowStyle,
          ]}
        />

        {/* Middle ring */}
        <Animated.View
          style={[
            {
              position: "absolute",
              width: orbSize - 8,
              height: orbSize - 8,
              top: 4,
              left: 4,
              borderRadius: (orbSize - 8) / 2,
              backgroundColor: colors.primary,
            },
            middleRingStyle,
          ]}
        />

        {/* Core orb — a subtle evergreen-to-plum gradient gives Eura a more editorial presence. */}
        <Animated.View
          style={[
            {
              position: "absolute",
              width: orbSize - 16,
              height: orbSize - 16,
              top: 8,
              left: 8,
              borderRadius: (orbSize - 16) / 2,
              shadowColor: "#000",
              shadowOffset: { width: 0, height: 4 },
              shadowOpacity: 0.3,
              shadowRadius: 8,
              elevation: 8,
            },
            coreOrbStyle,
          ]}
        >
          <LinearGradient
            colors={[colors.primary, colors.cosmicPlum]}
            start={{ x: 0, y: 0 }}
            end={{ x: 1, y: 1 }}
            style={{ width: "100%", height: "100%", borderRadius: (orbSize - 16) / 2 }}
          />
        </Animated.View>

        {/* Inner highlight - soft glow */}
        <View
          style={{
            position: "absolute",
            width: orbSize - 24,
            height: orbSize - 24,
            top: 12,
            left: 12,
            borderRadius: (orbSize - 24) / 2,
            backgroundColor: "rgba(255, 255, 255, 0.3)",
          }}
        />

        {/* Listening ripple effect */}
        {state === "listening" && (
          <Animated.View
            style={[
              {
                position: "absolute",
                width: orbSize,
                height: orbSize,
                borderRadius: orbSize / 2,
                borderWidth: 2,
                borderColor: colors.southernGold,
              },
              rippleStyle,
            ]}
          />
        )}
      </Animated.View>
    </Pressable>
  );
}
