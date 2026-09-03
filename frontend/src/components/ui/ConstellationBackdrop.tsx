import React from "react";
import { StyleSheet, View } from "react-native";
import Svg, { G, Line, Path } from "react-native-svg";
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
    paths: Array<{ d: string; dashed?: boolean; accent?: boolean }>;
    marks: Array<{ x1: number; y1: number; x2: number; y2: number }>;
  }
> = {
  live: {
    viewBox: "0 0 390 760",
    paths: [
      { d: "M-38 210 C74 132 146 142 218 220 C281 288 337 304 430 254" },
      { d: "M48 802 C38 628 70 471 157 351 C226 257 300 206 434 189" },
      { d: "M272 -34 C256 76 271 144 329 206" },
      {
        d: "M-20 532 C82 436 164 386 290 392 C350 395 392 419 438 462",
        dashed: true,
        accent: true,
      },
    ],
    marks: [
      { x1: 93, y1: 447, x2: 103, y2: 437 },
      { x1: 292, y1: 391, x2: 305, y2: 391 },
      { x1: 154, y1: 351, x2: 163, y2: 360 },
    ],
  },
  textChat: {
    viewBox: "0 0 390 760",
    paths: [
      { d: "M-52 188 C64 116 158 132 226 224 C278 294 350 310 446 250" },
      { d: "M34 802 C28 620 78 462 174 344 C244 258 320 212 448 204" },
      { d: "M284 -42 C260 82 278 152 342 216" },
      {
        d: "M-34 548 C70 448 170 398 292 408 C354 413 402 442 450 492",
        dashed: true,
        accent: true,
      },
    ],
    marks: [
      { x1: 84, y1: 456, x2: 95, y2: 445 },
      { x1: 293, y1: 407, x2: 307, y2: 408 },
      { x1: 169, y1: 344, x2: 179, y2: 354 },
    ],
  },
  martHeader: {
    viewBox: "0 0 390 120",
    paths: [
      { d: "M-42 112 C62 25 160 20 246 69 C312 107 362 103 438 60" },
      { d: "M278 -28 C267 29 282 69 332 102" },
      { d: "M70 136 C145 59 259 42 430 82", dashed: true, accent: true },
    ],
    marks: [
      { x1: 151, y1: 58, x2: 158, y2: 68 },
      { x1: 279, y1: 49, x2: 291, y2: 47 },
    ],
  },
  profileHero: {
    viewBox: "0 0 390 128",
    paths: [
      { d: "M-46 116 C48 24 154 17 242 67 C309 105 368 107 442 63" },
      { d: "M284 -30 C268 31 286 77 340 110" },
      { d: "M48 151 C132 59 258 39 436 88", dashed: true, accent: true },
    ],
    marks: [
      { x1: 142, y1: 58, x2: 150, y2: 69 },
      { x1: 286, y1: 47, x2: 299, y2: 46 },
    ],
  },
};

export function ConstellationBackdrop({ variant, onSolid = false }: ConstellationBackdropProps) {
  const { colors, colorScheme } = useTheme();
  const composition = compositions[variant];
  const baseColor = onSolid ? colors.primaryForeground : colors.mutedForeground;
  const accentColor = onSolid ? colors.primaryForeground : colors.primary;
  const baseOpacity = onSolid ? 0.1 : colorScheme === "dark" ? 0.1 : 0.075;
  const detailOpacity = onSolid ? 0.15 : colorScheme === "dark" ? 0.14 : 0.1;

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
        <G
          fill="none"
          stroke={baseColor}
          strokeWidth={1.1}
          strokeOpacity={baseOpacity}
          strokeLinecap="round"
        >
          {composition.paths
            .filter((path) => !path.accent)
            .map((path, index) => (
              <Path
                key={`${variant}-base-path-${index}`}
                d={path.d}
                strokeDasharray={path.dashed ? "7 10" : undefined}
              />
            ))}
        </G>
        <G
          fill="none"
          stroke={accentColor}
          strokeWidth={1.1}
          strokeOpacity={detailOpacity}
          strokeLinecap="round"
        >
          {composition.paths
            .filter((path) => path.accent)
            .map((path, index) => (
              <Path
                key={`${variant}-detail-path-${index}`}
                d={path.d}
                strokeDasharray={path.dashed ? "8 9" : undefined}
              />
            ))}
          {composition.marks.map((mark, index) => (
            <Line key={`${variant}-mark-${index}`} {...mark} />
          ))}
        </G>
      </Svg>
    </View>
  );
}

/**
 * Canonical full-screen garment-construction background for the voice surface.
 * The compatibility variants above now use this same pattern-cut vocabulary:
 * curved construction lines, dashed seam allowances, and registration ticks.
 */
export function AtelierBackdrop() {
  const { colors, colorScheme } = useTheme();
  const baseOpacity = colorScheme === "dark" ? 0.1 : 0.075;
  const detailOpacity = colorScheme === "dark" ? 0.14 : 0.1;

  return (
    <View
      pointerEvents="none"
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      style={StyleSheet.absoluteFillObject}
    >
      <Svg width="100%" height="100%" viewBox="0 0 390 760" preserveAspectRatio="xMidYMid slice">
        <G
          fill="none"
          stroke={colors.mutedForeground}
          strokeWidth={1.1}
          strokeOpacity={baseOpacity}
          strokeLinecap="round"
        >
          <Path d="M-38 210 C74 132 146 142 218 220 C281 288 337 304 430 254" />
          <Path d="M48 802 C38 628 70 471 157 351 C226 257 300 206 434 189" />
          <Path d="M272 -34 C256 76 271 144 329 206" />
        </G>
        <G
          fill="none"
          stroke={colors.primary}
          strokeWidth={1.1}
          strokeOpacity={detailOpacity}
          strokeLinecap="round"
        >
          <Path
            d="M-20 532 C82 436 164 386 290 392 C350 395 392 419 438 462"
            strokeDasharray="8 9"
          />
          <Line x1={93} y1={447} x2={103} y2={437} />
          <Line x1={292} y1={391} x2={305} y2={391} />
          <Line x1={154} y1={351} x2={163} y2={360} />
        </G>
      </Svg>
    </View>
  );
}
