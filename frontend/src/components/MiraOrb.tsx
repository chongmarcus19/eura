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
import { colors as palette } from "../theme/colors";
import { useTheme } from "../theme/ThemeContext";

// One tempo for everything the listening state animates — the pulse below reads
// it as `duration`, the ripple as its full travel — so the two can never drift
// apart the way 1000ms against 1500ms did.
const LISTENING_CYCLE_MS = 1600;

export const MIRA_ORB_SIZES = {
  sm: 48,
  md: 80,
  lg: 128,
} as const;

interface MiraOrbProps {
  state?: "idle" | "listening" | "thinking" | "speaking";
  size?: keyof typeof MIRA_ORB_SIZES;
  onPress?: () => void;
  audioLevel?: number | SharedValue<number>;
}

interface EuraOrbMarkProps {
  size?: number;
}

/**
 * A quiet, non-interactive signature for places that are authored by Eura.
 * This deliberately borrows the production orb's rings and gradient without
 * its pulse, glow, or button semantics, so it reads as identity rather than a
 * control that starts voice mode.
 *
 * FIXED TO THE DARK PALETTE, on purpose — this is the one element in the app
 * that is a MARK rather than UI. Reading it from the active theme gave two
 * different logos: dark evergreen-to-plum on cream in light mode, light
 * sage-to-lilac on charcoal in dark. A wordmark that changes colour between
 * themes is not the same wordmark, so both now render the dark-mode treatment.
 */
export function EuraOrbMark({ size = 26 }: EuraOrbMarkProps) {
  const coreInset = Math.max(3, Math.round(size * 0.12));

  return (
    <View
      accessible
      accessibilityRole="image"
      accessibilityLabel="Eura"
      style={{
        width: size,
        height: size,
        borderRadius: size / 2,
        backgroundColor: palette.dark.background,
        borderColor: palette.dark.primary,
        borderWidth: 1,
      }}
    >
      <LinearGradient
        colors={[palette.dark.primary, palette.dark.cosmicPlum]}
        start={{ x: 0, y: 0 }}
        end={{ x: 1, y: 1 }}
        style={{
          position: "absolute",
          top: coreInset,
          right: coreInset,
          bottom: coreInset,
          left: coreInset,
          borderRadius: size / 2,
        }}
      />
      <View
        style={{
          position: "absolute",
          width: Math.max(3, Math.round(size * 0.16)),
          height: Math.max(3, Math.round(size * 0.16)),
          top: Math.round(size * 0.25),
          left: Math.round(size * 0.3),
          borderRadius: size / 2,
          backgroundColor: "rgba(255, 255, 255, 0.52)",
        }}
      />
    </View>
  );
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
  const ambientHaloScale = useSharedValue(1);
  const ambientHaloOpacity = useSharedValue(0);
  const numericAudioLevel = useSharedValue(typeof audioLevel === "number" ? audioLevel : 0);
  const outputLevel = typeof audioLevel === "number" ? numericAudioLevel : audioLevel;
  const hasReactiveAudioLevel = typeof audioLevel !== "number";

  const orbSize = MIRA_ORB_SIZES[size];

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
    //
    // "listening" is deliberately the QUIETEST of the three. It is the one state
    // the onboarding beats never render — they only ever pass speaking/idle/thinking
    // — so it was the only thing making the first live session look like a different
    // orb than the intro the user had just watched. Its measured microphone level
    // now supplies the expressiveness, while this small baseline motion keeps
    // silence from looking frozen. See the ripple below for the other half.
    const targetScale =
      state === "listening"
        ? 1.04
        : state === "thinking"
          ? 0.965
          : state === "speaking"
            ? 1.1
            : 1.035;
    const targetOpacity =
      state === "listening"
        ? 0.78
        : state === "thinking"
          ? 0.72
          : state === "speaking"
            ? 0.78
            : 0.95;
    const duration =
      state === "listening"
        ? LISTENING_CYCLE_MS
        : state === "thinking"
          ? 1800
          : state === "speaking"
            ? 800
            : 4000;

    pulseScale.value = withRepeat(
      withTiming(targetScale, {
        duration: duration / 2,
        easing: Easing.inOut(Easing.ease),
      }),
      -1,
      true,
    );

    pulseOpacity.value = withRepeat(
      withTiming(targetOpacity, {
        duration: duration / 2,
        easing: Easing.inOut(Easing.ease),
      }),
      -1,
      true,
    );
  }, [hasReactiveAudioLevel, isFocused, pulseOpacity, pulseScale, state]);

  // Keep the idle energy local to Eura instead of animating the decorative
  // background. This moves slowly enough to read as breath, not loading.
  useEffect(() => {
    cancelAnimation(ambientHaloScale);
    cancelAnimation(ambientHaloOpacity);
    if (!isFocused || state !== "idle") {
      ambientHaloScale.value = 1;
      ambientHaloOpacity.value = 0;
      return;
    }

    ambientHaloScale.value = 1.02;
    ambientHaloOpacity.value = 0.14;
    ambientHaloScale.value = withRepeat(
      withTiming(1.18, { duration: 2200, easing: Easing.inOut(Easing.cubic) }),
      -1,
      true,
    );
    ambientHaloOpacity.value = withRepeat(
      withTiming(0.04, { duration: 2200, easing: Easing.inOut(Easing.cubic) }),
      -1,
      true,
    );
  }, [ambientHaloOpacity, ambientHaloScale, isFocused, state]);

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

  // Listening ripple effect.
  //
  // 1.25x, not the 1.8x it shipped with. At size="lg" that ring travelled from
  // 128px out to 230px — wider than anything the intro ever draws, on the one
  // screen a user reaches straight out of the intro, so the first live session
  // read as a different design rather than the same one continuing. 1.25x keeps
  // the ring inside the orb's own visual weight (128px -> 160px) while still
  // clearly expanding. Tempo matches the listening pulse above so the two breathe
  // together instead of beating against each other at 1500 vs 1600ms.
  useEffect(() => {
    cancelAnimation(rippleScale);
    cancelAnimation(rippleOpacity);
    if (!isFocused || (state !== "listening" && state !== "thinking")) {
      rippleScale.value = 1;
      rippleOpacity.value = 0;
      return;
    }
    if (state === "listening") {
      rippleScale.value = 1;
      rippleOpacity.value = 0.65;
      rippleScale.value = withRepeat(
        withTiming(1.25, {
          duration: LISTENING_CYCLE_MS,
          easing: Easing.out(Easing.ease),
        }),
        -1,
        false,
      );
      rippleOpacity.value = withRepeat(
        withTiming(0, {
          duration: LISTENING_CYCLE_MS,
          easing: Easing.out(Easing.ease),
        }),
        -1,
        false,
      );
      return;
    }

    // Thinking reverses the listening gesture: the ring gathers toward Eura
    // instead of broadcasting outward.
    rippleScale.value = 1.18;
    rippleOpacity.value = 0.5;
    rippleScale.value = withRepeat(
      withTiming(0.78, { duration: 1400, easing: Easing.inOut(Easing.cubic) }),
      -1,
      false,
    );
    rippleOpacity.value = withRepeat(
      withTiming(0, { duration: 1400, easing: Easing.in(Easing.cubic) }),
      -1,
      false,
    );
  }, [isFocused, rippleOpacity, rippleScale, state]);

  // Keep numeric callers compatible; sampled output uses a SharedValue and
  // never re-renders the orb tree per PCM frame.
  useEffect(() => {
    if (typeof audioLevel === "number") numericAudioLevel.value = audioLevel;
  }, [audioLevel, numericAudioLevel]);

  const outerGlowStyle = useAnimatedStyle(() => ({
    transform: [
      {
        scale:
          pulseScale.value *
          (state === "speaking"
            ? 1 + outputLevel.value * 0.14
            : state === "listening"
              ? 1 + outputLevel.value * 0.1
              : 1),
      },
    ],
    opacity:
      pulseOpacity.value *
      (state === "speaking"
        ? 0.38 + outputLevel.value * 0.28
        : state === "listening"
          ? 0.34 + outputLevel.value * 0.22
          : 0.4),
  }));

  const middleRingStyle = useAnimatedStyle(() => ({
    transform: [
      {
        scale:
          pulseScale.value *
          (state === "speaking"
            ? 1 + outputLevel.value * 0.1
            : state === "listening"
              ? 1 + outputLevel.value * 0.065
              : 1),
      },
    ],
    opacity: pulseOpacity.value * 0.6,
  }));

  const coreOrbStyle = useAnimatedStyle(() => ({
    transform: [{ rotate: `${rotation.value}deg` }],
  }));

  const rippleStyle = useAnimatedStyle(() => ({
    transform: [{ scale: rippleScale.value }],
    // 0.45, down from 0.8. A shorter ring at full strength just reads as a
    // thick band; the softer peak is what makes it a breath rather than a pulse.
    opacity: rippleOpacity.value * (state === "thinking" ? 0.34 : 0.45),
  }));

  const ambientHaloStyle = useAnimatedStyle(() => ({
    transform: [{ scale: ambientHaloScale.value }],
    opacity: ambientHaloOpacity.value,
  }));

  const pressScale = useSharedValue(1);
  const pressStyle = useAnimatedStyle(() => ({
    transform: [{ scale: pressScale.value }],
  }));

  const handlePressIn = () => {
    pressScale.value = withTiming(0.94, {
      duration: 90,
      easing: Easing.out(Easing.cubic),
    });
  };

  const handlePressOut = () => {
    pressScale.value = withSpring(1, {
      damping: 17,
      stiffness: 240,
      mass: 0.7,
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
      onPressIn={onPress ? handlePressIn : undefined}
      onPressOut={onPress ? handlePressOut : undefined}
      style={{ width: orbSize, height: orbSize }}
      accessibilityRole={onPress ? "button" : "image"}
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
        {/* A faint, self-contained breath; the background remains independent. */}
        {state === "idle" && (
          <Animated.View
            style={[
              {
                position: "absolute",
                width: orbSize,
                height: orbSize,
                borderRadius: orbSize / 2,
                borderWidth: 1,
                borderColor: colors.primary,
                shadowColor: colors.primary,
                shadowOpacity: 0.3,
                shadowRadius: 12,
              },
              ambientHaloStyle,
            ]}
          />
        )}

        {/* Outer glow ring — evergreen anchors the assistant's active state. */}
        <Animated.View
          style={[
            {
              position: "absolute",
              width: orbSize,
              height: orbSize,
              borderRadius: orbSize / 2,
              // Keep evergreen at the edge of every state so this remains recognizably Eura.
              // Thinking shifts only the inner layer toward plum; a fully purple orb felt like a
              // different assistant rather than the same assistant doing different work.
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
              backgroundColor: state === "thinking" ? colors.cosmicPlum : colors.primary,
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
            colors={
              state === "thinking"
                ? [colors.cosmicPlum, colors.primary]
                : [colors.primary, colors.cosmicPlum]
            }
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

        {/* Listening travels outward; thinking gathers inward. */}
        {(state === "listening" || state === "thinking") && (
          <Animated.View
            style={[
              {
                position: "absolute",
                width: orbSize,
                height: orbSize,
                borderRadius: orbSize / 2,
                borderWidth: 2,
                borderColor: state === "thinking" ? colors.cosmicPlum : colors.southernGold,
              },
              rippleStyle,
            ]}
          />
        )}
      </Animated.View>
    </Pressable>
  );
}
