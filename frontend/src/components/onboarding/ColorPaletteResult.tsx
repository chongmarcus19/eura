import { AppText as Text } from "../ui/AppText";
import React from "react";
import { View, ScrollView, TouchableOpacity } from "react-native";
import Animated, { FadeIn, FadeInDown } from "react-native-reanimated";
import { Lightbulb } from "lucide-react-native";
import type { ColorAnalysisResponse } from "../../services/api/types";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";

/** Map season names to gradient-like background colors */
const SEASON_COLORS: Record<string, string> = {
  "Warm Spring": "#F5E6CC",
  "Cool Spring": "#E0E8F0",
  "Light Spring": "#FFF5E6",
  "Bright Spring": "#FFE8D6",
  "Soft Summer": "#E8E0E8",
  "Cool Summer": "#D8E2EC",
  "Light Summer": "#F0EBF0",
  "Soft Autumn": "#E8DDD0",
  "Warm Autumn": "#E6D5C0",
  "Deep Autumn": "#D4C0A8",
  "Cool Winter": "#D0D8E4",
  "Deep Winter": "#C0C8D8",
  "Bright Winter": "#E0E4F0",
};

/** Translate analysis axis values into plain-language badge labels */
function humanizeBadge(axis: "undertone" | "depth" | "chroma", value: string): string {
  const lower = value.toLowerCase();
  const labels: Record<string, Record<string, string>> = {
    undertone: {
      warm: "Warm tones",
      cool: "Cool tones",
      neutral: "Neutral tones",
      "neutral-warm": "Neutral-warm tones",
      "neutral-cool": "Neutral-cool tones",
    },
    depth: {
      light: "Light coloring",
      medium: "Medium coloring",
      "medium-light": "Medium-light coloring",
      "medium-deep": "Medium-deep coloring",
      deep: "Deep coloring",
    },
    chroma: {
      soft: "Muted tones suit you",
      muted: "Muted tones suit you",
      bright: "Bright tones suit you",
      vivid: "Vivid tones suit you",
      clear: "Clear tones suit you",
    },
  };
  return labels[axis]?.[lower] || `${value} ${axis}`;
}

/** Approximate CSS color name to hex for common palette colors */
function colorNameToHex(name: string): string {
  const map: Record<string, string> = {
    taupe: "#B38B6D",
    olive: "#808000",
    rust: "#B7410E",
    "muted teal": "#5F8A8B",
    "warm gray": "#9E9689",
    camel: "#C19A6B",
    "burnt sienna": "#E97451",
    navy: "#000080",
    ivory: "#FFFFF0",
    coral: "#FF7F50",
    burgundy: "#800020",
    emerald: "#50C878",
    mauve: "#E0B0FF",
    sage: "#BCB88A",
    "dusty rose": "#DCAE96",
    blush: "#DE5D83",
    lavender: "#E6E6FA",
    peach: "#FFCBA4",
    teal: "#008080",
    plum: "#8E4585",
    charcoal: "#36454F",
    cream: "#FFFDD0",
    gold: "#FFD700",
    "bright white": "#FFFFFF",
    "cool gray": "#8C92AC",
    black: "#000000",
    white: "#FFFFFF",
    red: "#FF0000",
    blue: "#0000FF",
    green: "#008000",
    pink: "#FFC0CB",
    orange: "#FFA500",
    yellow: "#FFFF00",
    purple: "#800080",
    brown: "#A52A2A",
    beige: "#F5F5DC",
    tan: "#D2B48C",
    khaki: "#C3B091",
    "forest green": "#228B22",
    "royal blue": "#4169E1",
    "baby blue": "#89CFF0",
    "sky blue": "#87CEEB",
    "hot pink": "#FF69B4",
    "rose gold": "#B76E79",
    silver: "#C0C0C0",
    copper: "#B87333",
    "warm white": "#FFF8E7",
    "cool white": "#F0F0FF",
    "soft olive": "#A9A76C",
    "warm taupe": "#B09A7E",
    "soft blue": "#91A8D0",
    "cool taupe": "#9B8E82",
    "soft plum": "#8E6B8A",
    turquoise: "#40E0D0",
    mustard: "#FFDB58",
    "burnt orange": "#CC5500",
    terracotta: "#E2725B",
    chocolate: "#7B3F00",
    "cobalt blue": "#0047AB",
    "true red": "#BF1932",
    "emerald green": "#50C878",
    "icy pink": "#F0B5C0",
    "hot magenta": "#FF00FF",
    "electric blue": "#7DF9FF",
    "icy violet": "#9B7DDF",
    "deep teal": "#003B46",
    "cool pink": "#E8B4B8",
    periwinkle: "#CCCCFF",
    "powder blue": "#B0E0E6",
    "soft lavender": "#D6CADD",
    "mint green": "#98FB98",
    "soft pink": "#FFB6C1",
    "pearl gray": "#C9C0BB",
    "light coral": "#F08080",
    "warm beige": "#D2B48C",
    "bright peach": "#FFBE98",
    "vivid green": "#00CC00",
    "warm coral": "#FF6F52",
    "golden yellow": "#FFDF00",
    "warm green": "#7BA05B",
    "bright apricot": "#FBCEB1",
    "clear aqua": "#00FFFF",
  };

  const lower = name.toLowerCase().trim();
  if (map[lower]) return map[lower];

  // Fallback: try to match the last word (base color) in the name
  // e.g. "bright orange" → "orange", "vivid yellow" → "yellow", "intense red" → "red"
  const words = lower.split(/\s+/);
  for (let i = words.length - 1; i >= 0; i--) {
    if (map[words[i]]) return map[words[i]];
  }
  // Try joining last two words (e.g. "deep forest green" → "forest green")
  if (words.length >= 2) {
    const lastTwo = `${words[words.length - 2]} ${words[words.length - 1]}`;
    if (map[lastTwo]) return map[lastTwo];
  }

  // Last resort: deterministic color from the name
  let hash = 0;
  for (let i = 0; i < lower.length; i++) {
    hash = lower.charCodeAt(i) + ((hash << 5) - hash);
  }
  const h = Math.abs(hash) % 360;
  return `hsl(${h}, 50%, 60%)`;
}

interface ColorPaletteResultProps {
  result: ColorAnalysisResponse;
  onConfirm: () => void;
  onReAnalyze: () => void;
  /** When true, hide the retake nudge (client-side cap reached). */
  hideRetakeNudge?: boolean;
}

export function ColorPaletteResult({
  result,
  onConfirm,
  onReAnalyze,
  hideRetakeNudge = false,
}: ColorPaletteResultProps) {
  const { colors } = useTheme();
  const bgColor = SEASON_COLORS[result.season ?? ""] || "#F0EBF0";
  const bestColors = result.best_colors ?? [];
  const avoidColors = result.avoid_colors ?? [];
  const warnings = result.warnings ?? [];
  const showDual = result.show_dual_palette && result.alternative_season;
  const altColors = result.alternative_best_colors ?? [];
  const showRetakeNudge = !hideRetakeNudge && result.retake_nudge;

  const reasoning = result.reasoning ?? "";

  // Filter alternative colors to only show ones not already in best colors
  const bestColorsLower = new Set(bestColors.map((c) => c.toLowerCase()));
  const uniqueAltColors = altColors.filter((c) => !bestColorsLower.has(c.toLowerCase()));

  return (
    <ScrollView className="flex-1 px-6 pt-2" contentContainerStyle={{ paddingBottom: 32 }}>
      {/* Season Card — keeps dark text since background is always pastel */}
      <Animated.View
        entering={FadeIn.duration(600)}
        className="rounded-3xl p-6 mb-6 items-center"
        style={{ backgroundColor: bgColor }}
      >
        <Text
          style={{ color: "rgba(28,28,32,0.6)" }}
          className="text-sm font-medium mb-1 uppercase tracking-wider"
        >
          Your Season
        </Text>
        <Text style={{ color: "#0D0D0F" }} className="font-display text-3xl mb-3">
          {result.season}
        </Text>

        {/* Badges */}
        <View className="flex-row flex-wrap gap-2 mb-4">
          {result.undertone && (
            <View className="bg-white/60 rounded-full px-3 py-1">
              <Text style={{ color: "#1C1C20" }} className="text-xs font-medium">
                {humanizeBadge("undertone", result.undertone)}
              </Text>
            </View>
          )}
          {result.depth && (
            <View className="bg-white/60 rounded-full px-3 py-1">
              <Text style={{ color: "#1C1C20" }} className="text-xs font-medium">
                {humanizeBadge("depth", result.depth)}
              </Text>
            </View>
          )}
          {result.chroma && (
            <View className="bg-white/60 rounded-full px-3 py-1">
              <Text style={{ color: "#1C1C20" }} className="text-xs font-medium">
                {humanizeBadge("chroma", result.chroma)}
              </Text>
            </View>
          )}
        </View>
      </Animated.View>

      {/* Reasoning */}
      {reasoning.length > 0 && (
        <Animated.View entering={FadeInDown.delay(200).duration(400)} className="mb-5">
          <Text
            style={{ color: colors.mutedForeground, opacity: 0.7 }}
            className="text-sm leading-5 italic"
          >
            "{reasoning}"
          </Text>
        </Animated.View>
      )}

      {/* Best Colors */}
      {bestColors.length > 0 && (
        <Animated.View entering={FadeInDown.delay(300).duration(400)} className="mb-6">
          <Text style={{ color: colors.foreground }} className="text-lg font-semibold mb-3">
            Your Best Colors
          </Text>
          <View className="flex-row flex-wrap gap-3">
            {bestColors.map((color) => (
              <View key={color} className="items-center">
                <View
                  className="w-12 h-12 rounded-full"
                  style={{
                    backgroundColor: colorNameToHex(color),
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                />
                <Text
                  style={{ color: colors.mutedForeground, opacity: 0.7 }}
                  className="text-xs mt-1 max-w-[56px] text-center"
                >
                  {color}
                </Text>
              </View>
            ))}
          </View>
        </Animated.View>
      )}

      {/* Colors to Avoid */}
      {avoidColors.length > 0 && (
        <Animated.View entering={FadeInDown.delay(400).duration(400)} className="mb-6">
          <Text
            style={{ color: colors.mutedForeground, opacity: 0.6 }}
            className="text-base font-medium mb-2"
          >
            Colors to Avoid
          </Text>
          <View className="flex-row flex-wrap gap-2">
            {avoidColors.map((color) => (
              <View
                key={color}
                style={{ backgroundColor: colors.secondary }}
                className="flex-row items-center rounded-full px-3 py-1.5"
              >
                <View
                  className="w-4 h-4 rounded-full mr-2"
                  style={{
                    backgroundColor: colorNameToHex(color),
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                />
                <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-xs">
                  {color}
                </Text>
              </View>
            ))}
          </View>
        </Animated.View>
      )}

      {/* Dual palette: only show colors unique to the alternative season */}
      {showDual && uniqueAltColors.length > 0 && (
        <Animated.View entering={FadeInDown.delay(450).duration(400)} className="mb-6">
          <Text style={{ color: colors.mutedForeground, opacity: 0.5 }} className="text-sm mb-2">
            {result.alternative_season} also adds:
          </Text>
          <View className="flex-row flex-wrap gap-2">
            {uniqueAltColors.map((color) => (
              <View
                key={color}
                style={{ backgroundColor: colors.secondary }}
                className="flex-row items-center rounded-full px-2.5 py-1"
              >
                <View
                  className="w-4 h-4 rounded-full mr-1.5"
                  style={{
                    backgroundColor: colorNameToHex(color),
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                />
                <Text
                  style={{ color: colors.mutedForeground, opacity: 0.5 }}
                  className="text-[10px]"
                >
                  {color}
                </Text>
              </View>
            ))}
          </View>
        </Animated.View>
      )}

      {/* Retake nudge — single muted line directly above actions */}
      {showRetakeNudge && (
        <Animated.View entering={FadeInDown.delay(480).duration(400)} className="mb-3">
          <TouchableOpacity onPress={onReAnalyze} className="flex-row items-center justify-center">
            <Lightbulb
              size={12}
              color={withAlpha(colors.mutedForeground, 0.35)}
              style={{ marginRight: 4 }}
            />
            <Text style={{ color: colors.mutedForeground, opacity: 0.35 }} className="text-xs">
              Retake in natural daylight for even better results
            </Text>
          </TouchableOpacity>
        </Animated.View>
      )}

      {/* Actions */}
      <Animated.View entering={FadeInDown.delay(500).duration(400)}>
        <TouchableOpacity
          onPress={onConfirm}
          style={{ backgroundColor: colors.primary }}
          className="rounded-full h-12 items-center justify-center mb-3"
        >
          <Text style={{ color: colors.primaryForeground }} className="font-semibold text-base">
            This looks right!
          </Text>
        </TouchableOpacity>

        <TouchableOpacity onPress={onReAnalyze} className="items-center mt-1">
          <Text style={{ color: colors.primary }} className="font-medium text-sm">
            Re-analyze
          </Text>
        </TouchableOpacity>
      </Animated.View>
    </ScrollView>
  );
}
