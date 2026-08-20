import React from "react";
import { StyleSheet, View } from "react-native";
import Svg, { Circle, G, Path } from "react-native-svg";
import { useTheme } from "../../theme/ThemeContext";

type ConstellationVariant = "live" | "textChat" | "martHeader" | "profileHero";

interface ConstellationBackdropProps {
  variant: ConstellationVariant;
  onSolid?: boolean;
}

const compositions: Record<
  ConstellationVariant,
  {
    viewBox: string;
    paths: Array<{ d: string; dashed?: boolean }>;
    points: Array<{ cx: number; cy: number; r: number }>;
  }
> = {
  live: {
    viewBox: "0 0 390 760",
    paths: [
      { d: "M-82 472 C36 80 348 54 474 360" },
      { d: "M-48 596 C82 224 326 190 450 528", dashed: true },
      { d: "M42 804 C8 398 226 138 438 196" },
    ],
    points: [
      { cx: 42, cy: 222, r: 2.8 },
      { cx: 318, cy: 124, r: 2.2 },
      { cx: 358, cy: 416, r: 3.2 },
      { cx: 76, cy: 626, r: 2.1 },
      { cx: 278, cy: 610, r: 2.5 },
    ],
  },
  textChat: {
    viewBox: "0 0 390 760",
    paths: [
      { d: "M-104 286 C26 52 286 18 462 184" },
      { d: "M-82 708 C72 512 188 526 298 674", dashed: true },
      { d: "M254 812 C188 590 286 402 476 366" },
    ],
    points: [
      { cx: 46, cy: 168, r: 2.4 },
      { cx: 326, cy: 112, r: 2 },
      { cx: 354, cy: 444, r: 2.7 },
      { cx: 72, cy: 622, r: 2 },
    ],
  },
  martHeader: {
    viewBox: "0 0 390 120",
    paths: [
      { d: "M-48 118 C54 -10 246 -10 438 84" },
      { d: "M82 150 C166 34 300 14 430 60", dashed: true },
    ],
    points: [
      { cx: 52, cy: 30, r: 2.2 },
      { cx: 310, cy: 24, r: 2.6 },
      { cx: 364, cy: 92, r: 1.9 },
    ],
  },
  profileHero: {
    viewBox: "0 0 390 128",
    paths: [
      { d: "M-44 130 C46 -4 250 -22 438 88" },
      { d: "M34 156 C116 48 280 22 430 112", dashed: true },
    ],
    points: [
      { cx: 52, cy: 34, r: 2.3 },
      { cx: 304, cy: 28, r: 2.8 },
      { cx: 356, cy: 94, r: 2 },
    ],
  },
};

export function ConstellationBackdrop({ variant, onSolid = false }: ConstellationBackdropProps) {
  const { colors, colorScheme } = useTheme();
  const composition = compositions[variant];
  const color = onSolid ? colors.primaryForeground : colors.primary;
  const opacity = onSolid
    ? 0.11
    : variant === "textChat"
      ? colorScheme === "dark"
        ? 0.065
        : 0.045
      : colorScheme === "dark"
        ? 0.09
        : 0.07;

  return (
    <View
      pointerEvents="none"
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      style={StyleSheet.absoluteFillObject}
    >
      <Svg
        width="100%"
        height="100%"
        viewBox={composition.viewBox}
        preserveAspectRatio="xMidYMid slice"
      >
        <G fill="none" stroke={color} strokeWidth={1.15} strokeOpacity={opacity}>
          {composition.paths.map((path, index) => (
            <Path
              key={`${variant}-path-${index}`}
              d={path.d}
              strokeDasharray={path.dashed ? "7 10" : undefined}
              strokeLinecap="round"
            />
          ))}
        </G>
        <G fill={color} fillOpacity={opacity * 1.35}>
          {composition.points.map((point, index) => (
            <Circle key={`${variant}-point-${index}`} {...point} />
          ))}
        </G>
      </Svg>
    </View>
  );
}
