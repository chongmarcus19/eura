import React, { useEffect } from "react";
import { StyleProp, View, ViewStyle } from "react-native";
import Svg, { Path } from "react-native-svg";
import Animated, {
  Easing,
  useAnimatedStyle,
  useAnimatedProps,
  useSharedValue,
  withRepeat,
  withTiming,
} from "react-native-reanimated";

import { useTheme } from "../../theme/ThemeContext";

const AnimatedPath = Animated.createAnimatedComponent(Path);

type HangerLoaderProps = {
  size?: number;
  color?: string;
  style?: StyleProp<ViewStyle>;
  accessibilityLabel?: string;
};

/** A compact, fashion-native loading mark: Eura traces a hanger, then begins again. */
export function HangerLoader({
  size = 24,
  color,
  style,
  accessibilityLabel = "Loading",
}: HangerLoaderProps) {
  const { colors } = useTheme();
  const progress = useSharedValue(0);
  const strokeColor = color ?? colors.primary;
  const strokeWidth = size <= 24 ? 3.6 : size >= 48 ? 3.4 : 3.2;

  useEffect(() => {
    progress.value = withRepeat(
      withTiming(1, { duration: 1400, easing: Easing.inOut(Easing.cubic) }),
      -1,
      false,
    );
  }, [progress]);

  const activePathProps = useAnimatedProps(() => {
    const traceProgress = Math.min(progress.value / 0.62, 1);
    const fadeProgress = Math.max((progress.value - 0.82) / 0.18, 0);
    return {
      strokeDashoffset: 120 * (1 - traceProgress),
      opacity: Math.min(traceProgress / 0.14, 1) * (1 - fadeProgress * 0.92),
    };
  });

  const hangerMotionStyle = useAnimatedStyle(() => {
    const motion = Math.sin(progress.value * Math.PI * 2);
    return {
      transform: [{ translateY: motion * 3 }, { rotate: `${motion * 5}deg` }],
    };
  });

  return (
    <View
      style={[{ width: size, height: size, alignItems: "center", justifyContent: "center" }, style]}
      accessibilityRole="progressbar"
      accessibilityLabel={accessibilityLabel}
    >
      <Animated.View style={hangerMotionStyle}>
        <Svg width={size} height={size} viewBox="0 0 64 64" accessible={false}>
          <Path
            d="M30 17c0-5.5 8-6 8-.5 0 3.5-3.3 4.9-6 6.9v4.3L13.5 45.5h37L32 27.7"
            fill="none"
            stroke={strokeColor}
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={strokeWidth}
            opacity={0.62}
          />
          <AnimatedPath
            d="M30 17c0-5.5 8-6 8-.5 0 3.5-3.3 4.9-6 6.9v4.3L13.5 45.5h37L32 27.7"
            fill="none"
            stroke={strokeColor}
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={strokeWidth + 0.55}
            strokeDasharray={120}
            animatedProps={activePathProps}
          />
        </Svg>
      </Animated.View>
    </View>
  );
}
