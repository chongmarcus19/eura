import React, { useEffect, useState } from "react";
import { View } from "react-native";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import { AppText as Text } from "../ui/AppText";
import { MiraOrb } from "../MiraOrb";
import { ConstellationBackdrop } from "../ui/ConstellationBackdrop";
import { useTheme } from "../../theme/ThemeContext";

const BUILD_LINES = [
  "Reading your direction",
  "Pulling pieces that fit it",
  "Building your first drop",
];

export function FirstMartBuildScreen({ message }: { message?: string }) {
  const { colors } = useTheme();
  const [lineIndex, setLineIndex] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setLineIndex((current) => (current + 1) % BUILD_LINES.length);
    }, 4200);
    return () => clearInterval(timer);
  }, []);

  return (
    <View
      className="flex-1 items-center justify-center overflow-hidden px-8"
      style={{ minHeight: 560, backgroundColor: colors.background }}
      accessibilityLabel="Eura is building your first Mart drop"
    >
      <ConstellationBackdrop variant="live" />
      <MiraOrb state="thinking" size="lg" />
      <Text
        className="font-display text-3xl text-center mt-10"
        style={{ color: colors.foreground }}
      >
        Eura is building your Mart
      </Text>
      <Animated.View
        key={lineIndex}
        entering={FadeIn.duration(350)}
        exiting={FadeOut.duration(250)}
      >
        <Text className="text-base text-center mt-4" style={{ color: colors.mutedForeground }}>
          {lineIndex === 0 && message ? message : BUILD_LINES[lineIndex]}
        </Text>
      </Animated.View>
      <Text
        className="text-sm text-center mt-8"
        style={{ color: colors.mutedForeground, opacity: 0.72 }}
      >
        Your first drop takes a little longer. After this, Mart opens with your saved drop.
      </Text>
    </View>
  );
}
