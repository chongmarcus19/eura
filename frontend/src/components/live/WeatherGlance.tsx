import React, { useEffect, useMemo } from "react";
import { View } from "react-native";
import Animated, {
  Easing,
  FadeIn,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withRepeat,
  withSequence,
  withTiming,
} from "react-native-reanimated";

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
 * WHY IT IS QUIET. This screen has exactly one thing that should move, and it is
 * the orb. A weather chip that pulses, spins or slides competes with the only
 * affordance that matters ("tap Eura to talk"). So the motion here is a slow
 * drift of two pixels over four seconds — noticeable if you look at it, invisible
 * if you are looking at the orb — and it is off entirely under Reduce Motion.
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

/** Slow enough not to catch the eye, and a period that will not sync with the
 *  orb's own breathing and start to look like one animation. */
const DRIFT_DURATION_MS = 2100;
const DRIFT_DISTANCE = 2;

export function WeatherGlance() {
  const { colors } = useTheme();
  const reduceMotion = useReducedMotion();
  const { data } = useWeatherGlance();

  const drift = useSharedValue(0);

  // Recomputed per render rather than memoised on the hour: this component
  // re-renders rarely (only when the glance changes), and reading the clock is
  // free. Memoising on `data` alone would freeze a 6pm sun past nightfall.
  const hasLocation = data?.hasLocation === true;
  const Icon = hasLocation ? pickWeatherIcon(data, new Date().getHours()) : null;
  const temperature = hasLocation ? formatGlanceTemperature(data) : null;

  useEffect(() => {
    if (reduceMotion || !Icon) {
      drift.value = 0;
      return;
    }
    drift.value = withRepeat(
      withSequence(
        withTiming(-DRIFT_DISTANCE, {
          duration: DRIFT_DURATION_MS,
          easing: Easing.inOut(Easing.quad),
        }),
        withTiming(0, { duration: DRIFT_DURATION_MS, easing: Easing.inOut(Easing.quad) }),
      ),
      -1,
      false,
    );
  }, [drift, Icon, reduceMotion]);

  const driftStyle = useAnimatedStyle(() => ({
    transform: [{ translateY: drift.value }],
  }));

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
      style={[
        {
          position: "absolute",
          // Deliberately level with the voice/text toggle at top: 60, right: 16 —
          // the two are a pair, one at each shoulder of the screen.
          top: 60,
          left: 16,
          zIndex: 9999,
        },
        driftStyle,
      ]}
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
        <Icon size={ICON_SIZE} strokeWidth={ICON_STROKE} color={colors.foreground} />
        {temperature && (
          <Text style={{ color: colors.foreground, fontSize: 13, fontWeight: "500" }}>
            {temperature}
          </Text>
        )}
      </View>
    </Animated.View>
  );
}
