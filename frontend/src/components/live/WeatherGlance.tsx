import React, { useEffect, useMemo } from "react";
import { View } from "react-native";
import Animated, {
  cancelAnimation,
  FadeIn,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withDelay,
  withRepeat,
  withSequence,
  withTiming,
} from "react-native-reanimated";
import type { LucideIcon } from "lucide-react-native";

import { AppText as Text } from "../ui/AppText";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";
import { useWeatherGlance } from "../../hooks/useWeatherGlance";
import { formatGlanceTemperature, pickWeatherIcon } from "./weatherIcon";

/**
 * The ambient weather glance — one icon and a temperature, top-left of the live
 * screen.
 *
 * WHAT IT IS FOR. Eura already factors weather into what she suggests; she has
 * since ambient context shipped. Until now there was no sign of it anywhere in
 * the app, so the work was invisible — the user had no way to know she is
 * styling for 54° and rain rather than guessing. This is the smallest possible
 * tell: not a forecast, not a widget, just evidence that she knows.
 *
 * WHY IT IS QUIET. The orb remains the screen's primary motion. Only the weather
 * glyph has a restrained "line boil": it cuts between five almost-identical
 * drawings like a tiny hand-drawn GIF. Its centre, the temperature and the pill
 * all stay anchored. The effect is off entirely under Reduce Motion.
 *
 * WHY IT NEVER SHOWS A FAILURE STATE. Weather is decoration on a voice screen.
 * With no location set it renders nothing at all. There is no placeholder,
 * spinner, error, or "tap to retry" — an empty corner is better than a seasonal
 * glyph that looks like an unlabeled button. Once a location exists, season can
 * still quietly cover a temporary weather-provider failure.
 */

/** Matches the lucide icons in the mode toggle opposite it (18) and the artifact
 *  row (15) — this sits between them, sized to balance the 13px temperature. */
const ICON_SIZE = 17;

/**
 * Lighter than lucide's 2 default. The backdrop behind this chip is drawn in
 * hairlines, and a 2px-stroke cloud sitting on top of them reads as a button.
 */
const ICON_STROKE = 1.6;

/** Uneven holds keep the loop from reading as a smooth digital wobble. */
const BOIL_FRAME_HOLDS_MS = [150, 190, 130, 175, 215] as const;

interface BoilingWeatherIconProps {
  Icon: LucideIcon;
  color: string;
  reduceMotion: boolean;
}

/**
 * A generic five-frame line boil for every Lucide weather glyph. The frame
 * variants distort around a fixed centre and preserve roughly the same visual
 * area, so the result flickers instead of pulsing. There is deliberately no
 * translation.
 */
function BoilingWeatherIcon({ Icon, color, reduceMotion }: BoilingWeatherIconProps) {
  const frame = useSharedValue(0);

  useEffect(() => {
    if (reduceMotion) {
      cancelAnimation(frame);
      frame.value = 0;
      return;
    }

    frame.value = withRepeat(
      withSequence(
        withDelay(BOIL_FRAME_HOLDS_MS[0], withTiming(1, { duration: 1 })),
        withDelay(BOIL_FRAME_HOLDS_MS[1], withTiming(2, { duration: 1 })),
        withDelay(BOIL_FRAME_HOLDS_MS[2], withTiming(3, { duration: 1 })),
        withDelay(BOIL_FRAME_HOLDS_MS[3], withTiming(4, { duration: 1 })),
        withDelay(BOIL_FRAME_HOLDS_MS[4], withTiming(0, { duration: 1 })),
      ),
      -1,
      false,
    );

    return () => cancelAnimation(frame);
  }, [frame, reduceMotion]);

  const boilStyle = useAnimatedStyle(() => {
    const currentFrame = Math.round(frame.value);

    if (currentFrame === 1) {
      return {
        transform: [
          { rotate: "-0.9deg" },
          { skewX: "0.65deg" },
          { skewY: "0deg" },
          { scaleX: 1.018 },
          { scaleY: 0.982 },
        ],
      };
    }
    if (currentFrame === 2) {
      return {
        transform: [
          { rotate: "0.55deg" },
          { skewX: "0deg" },
          { skewY: "-0.7deg" },
          { scaleX: 0.986 },
          { scaleY: 1.014 },
        ],
      };
    }
    if (currentFrame === 3) {
      return {
        transform: [
          { rotate: "-0.35deg" },
          { skewX: "-0.8deg" },
          { skewY: "0deg" },
          { scaleX: 1.012 },
          { scaleY: 0.988 },
        ],
      };
    }
    if (currentFrame === 4) {
      return {
        transform: [
          { rotate: "0.8deg" },
          { skewX: "0deg" },
          { skewY: "0.55deg" },
          { scaleX: 0.992 },
          { scaleY: 1.008 },
        ],
      };
    }
    return {
      transform: [
        { rotate: "0deg" },
        { skewX: "0deg" },
        { skewY: "0deg" },
        { scaleX: 1 },
        { scaleY: 1 },
      ],
    };
  });

  return (
    <View
      style={{
        width: ICON_SIZE,
        height: ICON_SIZE,
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <Animated.View style={boilStyle}>
        <Icon size={ICON_SIZE} strokeWidth={ICON_STROKE} color={color} />
      </Animated.View>
    </View>
  );
}

export function WeatherGlance() {
  const { colors } = useTheme();
  const reduceMotion = useReducedMotion();
  const { data } = useWeatherGlance();

  // Recomputed per render rather than memoised on the hour: this component
  // re-renders rarely (only when the glance changes), and reading the clock is
  // free. Memoising on `data` alone would freeze a 6pm sun past nightfall.
  const hasLocation = data?.hasLocation === true;
  const Icon = hasLocation ? pickWeatherIcon(data, new Date().getHours()) : null;
  const temperature = hasLocation ? formatGlanceTemperature(data) : null;

  /**
   * Read aloud as one phrase. An icon has no accessible name of its own, and
   * VoiceOver would otherwise announce a bare "54 degrees" with no indication of
   * what the number is — so the server's own description carries it.
   */
  const accessibilityLabel = useMemo(() => {
    if (!Icon) return undefined;
    const parts = [data?.description, temperature ? `${temperature} Fahrenheit` : null].filter(
      Boolean,
    );
    if (data?.label) parts.push(`in ${data.label}`);
    return parts.length ? `Weather: ${parts.join(", ")}` : "Current season";
  }, [data?.description, data?.label, Icon, temperature]);

  // Nothing honest to show — render nothing rather than a placeholder.
  if (!Icon) return null;

  return (
    <Animated.View
      // Keyed on the icon so a change from sun to rain fades rather than swaps.
      key={Icon.displayName ?? "glance"}
      entering={FadeIn.duration(reduceMotion ? 1 : 420)}
      style={{
        position: "absolute",
        // Deliberately level with the voice/text toggle at top: 60, right: 16 —
        // the two are a pair, one at each shoulder of the screen.
        top: 60,
        left: 16,
        zIndex: 9999,
      }}
      /*
        box-none, NOT none. Both pass taps through to whatever is behind — and
        there is nothing behind it today — but `pointerEvents="none"` also drops
        the view out of the iOS accessibility tree, which would make the one
        piece of information on this corner of the screen invisible to VoiceOver.
        box-none keeps the element addressable while still never taking a tap.
      */
      pointerEvents="box-none"
      // Grouped, so VoiceOver reads the whole pill as one phrase rather than
      // announcing the icon and the temperature as two separate elements.
      accessible
      accessibilityRole="text"
      accessibilityLabel={accessibilityLabel}
    >
      <View
        style={{
          flexDirection: "row",
          alignItems: "center",
          gap: 6,
          height: 40,
          paddingHorizontal: temperature ? 12 : 11,
          borderRadius: 20,
          backgroundColor: withAlpha(colors.secondary, 0.9),
        }}
      >
        <BoilingWeatherIcon Icon={Icon} color={colors.foreground} reduceMotion={reduceMotion} />
        {temperature && (
          <Text style={{ color: colors.foreground, fontSize: 13, fontWeight: "500" }}>
            {temperature}
          </Text>
        )}
      </View>
    </Animated.View>
  );
}
