import { AppText as Text } from "../components/ui/AppText";
import React from "react";
import { View, TouchableOpacity } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useNavigation } from "@react-navigation/native";
import { ArrowLeft } from "lucide-react-native";
import { useTheme } from "../theme/ThemeContext";
import { ColorPaletteStep } from "../components/onboarding/ColorPaletteStep";
import type { ColorAnalysisResponse } from "../services/api/types";
import { onboardingService } from "../services/api/onboarding.service";

export function ColorPaletteScreen() {
  const { colors } = useTheme();
  const navigation = useNavigation();

  const handleComplete = async (result: ColorAnalysisResponse) => {
    // Save the palette via the existing onboarding service
    try {
      await onboardingService.saveColorPaletteManual({
        season: result.season ?? null,
        best_colors: result.best_colors ?? [],
        avoid_colors: result.avoid_colors ?? [],
        undertone: result.undertone ?? null,
      });
    } catch (error) {
      console.error("[ColorPaletteScreen] Failed to save palette:", error);
    }
    navigation.goBack();
  };

  const handleSkip = () => {
    navigation.goBack();
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView style={{ flex: 1 }}>
        {/* Header */}
        <View
          style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
          className="px-4 py-3 flex-row items-center"
        >
          <TouchableOpacity
            onPress={() => navigation.goBack()}
            className="w-10 h-10 items-center justify-center"
          >
            <ArrowLeft color={colors.foreground} size={24} />
          </TouchableOpacity>
          <Text
            style={{ color: colors.foreground }}
            className="flex-1 text-lg font-semibold text-center"
          >
            Color Palette
          </Text>
          <View className="w-10" />
        </View>

        {/* Reuse onboarding color palette flow */}
        <ColorPaletteStep onComplete={handleComplete} onManualSelect={handleSkip} />
      </SafeAreaView>
    </View>
  );
}
