import React from "react";
import { View } from "react-native";
import { AppText as Text } from "../ui/AppText";
import { HangerLoader } from "../ui/HangerLoader";
import { ConstellationBackdrop } from "../ui/ConstellationBackdrop";
import { useTheme } from "../../theme/ThemeContext";

export function FirstMartBuildScreen() {
  const { colors } = useTheme();

  return (
    <View
      className="flex-1 items-center justify-center overflow-hidden px-8"
      style={{ minHeight: 560, backgroundColor: colors.background }}
      accessibilityLabel="Eura is building your first Mart drop"
    >
      <ConstellationBackdrop variant="live" />
      <HangerLoader size={56} color={colors.primary} accessibilityLabel="Building your Mart" />
      <Text
        className="font-display text-3xl text-center mt-10"
        style={{ color: colors.foreground }}
      >
        Eura is building your Mart...
      </Text>
    </View>
  );
}
