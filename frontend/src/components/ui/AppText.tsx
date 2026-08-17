import React from "react";
import {
  StyleSheet,
  Text as NativeText,
  TextInput as NativeTextInput,
  type StyleProp,
  type TextInputProps,
  type TextProps,
  type TextStyle,
} from "react-native";
import { cssInterop } from "nativewind";

const fontByWeight: Record<string, string> = {
  "100": "BricolageGrotesque_200ExtraLight",
  "200": "BricolageGrotesque_200ExtraLight",
  "300": "BricolageGrotesque_300Light",
  "400": "BricolageGrotesque_400Regular",
  normal: "BricolageGrotesque_400Regular",
  "500": "BricolageGrotesque_500Medium",
  "600": "BricolageGrotesque_600SemiBold",
  "700": "BricolageGrotesque_700Bold",
  "800": "BricolageGrotesque_800ExtraBold",
  "900": "BricolageGrotesque_800ExtraBold",
  bold: "BricolageGrotesque_700Bold",
};

function withBricolage(style?: StyleProp<TextStyle>): TextStyle {
  const flattenedStyle = StyleSheet.flatten(style) ?? {};
  const { fontFamily, fontWeight, ...remainingStyle } = flattenedStyle;
  const resolvedFontFamily = fontFamily ?? fontByWeight[String(fontWeight ?? "400")];

  return {
    ...remainingStyle,
    fontFamily: resolvedFontFamily,
    ...(resolvedFontFamily === "Righteous_400Regular"
      ? {
          // Righteous has a slight right glyph overhang on iOS. The buffer prevents
          // the final character from being clipped when a title is tightly measured.
          paddingHorizontal: 3,
          textTransform: remainingStyle.textTransform ?? "uppercase",
        }
      : {}),
  };
}

export function AppText({ style, ...props }: TextProps) {
  return <NativeText {...props} style={withBricolage(style)} />;
}

export function AppTextInput({ style, ...props }: TextInputProps) {
  return <NativeTextInput {...props} style={withBricolage(style)} />;
}

cssInterop(AppText, { className: "style" });
cssInterop(AppTextInput, { className: "style" });
