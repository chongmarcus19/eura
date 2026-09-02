import { AppText as Text } from "../ui/AppText";
import React, { useCallback, useEffect, useState } from "react";
import { View, StyleSheet, Linking, TouchableOpacity } from "react-native";
import AsyncStorage from "@react-native-async-storage/async-storage";
import Animated, { FadeIn } from "react-native-reanimated";
import { SafeAreaView } from "react-native-safe-area-context";
import { Button } from "../ui/Button";
import { useTheme } from "../../theme/ThemeContext";
import { PRIVACY_KEYS } from "../../services/api/config";

const PRIVACY_POLICY_URL = "https://eura.style/privacy.html";
type Status = "loading" | "needed" | "acknowledged";

/** One disclosure for both live routes that let Eura look: camera and photo library. */
export function PhotoDisclosure() {
  const { colors } = useTheme();
  const [status, setStatus] = useState<Status>("loading");

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const seen = await AsyncStorage.getItem(PRIVACY_KEYS.PHOTO_DISCLOSURE_SEEN);
        if (!cancelled) setStatus(seen === "true" ? "acknowledged" : "needed");
      } catch (err) {
        console.warn("[PhotoDisclosure] Could not read the flag, showing it:", err);
        if (!cancelled) setStatus("needed");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleAcknowledge = useCallback(async () => {
    setStatus("acknowledged");
    try {
      await AsyncStorage.setItem(PRIVACY_KEYS.PHOTO_DISCLOSURE_SEEN, "true");
    } catch (err) {
      console.warn("[PhotoDisclosure] Could not persist acknowledgement:", err);
    }
  }, []);

  if (status === "acknowledged") return null;

  return (
    <Animated.View
      entering={FadeIn.duration(160)}
      style={[StyleSheet.absoluteFillObject, { backgroundColor: colors.background, zIndex: 70 }]}
    >
      {status === "loading" ? null : (
        <SafeAreaView style={{ flex: 1, justifyContent: "center", paddingHorizontal: 28 }}>
          <View
            accessibilityViewIsModal
            style={{
              backgroundColor: colors.popover,
              borderColor: colors.border,
              borderWidth: 1,
              borderRadius: 24,
              padding: 28,
            }}
          >
            <Text
              accessibilityRole="header"
              className="font-display text-2xl mb-4"
              style={{ color: colors.popoverForeground }}
            >
              Before she looks
            </Text>
            <Text className="text-base mb-3" style={{ color: colors.popoverForeground }}>
              When Eura looks, she keeps a cutting of each garment she can make out, and a numeric
              fingerprint of it. The photo itself is discarded.
            </Text>
            <Text className="text-base mb-3" style={{ color: colors.popoverForeground }}>
              That happens in the background every time she looks, without asking again — so she can
              recognise your clothes later instead of asking you what you own.
            </Text>
            <Text className="text-base mb-6" style={{ color: colors.mutedForeground }}>
              There is nothing to manage: no wardrobe screen, no inventory, nothing to upload.
              Deleting your account deletes all of it.
            </Text>
            <Button
              onPress={handleAcknowledge}
              accessibilityLabel="Acknowledge photo privacy notice"
            >
              Got it
            </Button>
            <TouchableOpacity
              onPress={() => void Linking.openURL(PRIVACY_POLICY_URL)}
              accessibilityRole="link"
              accessibilityLabel="Read the privacy policy"
              style={{ marginTop: 16, alignSelf: "center", padding: 4 }}
            >
              <Text className="text-sm underline" style={{ color: colors.mutedForeground }}>
                Read the privacy policy
              </Text>
            </TouchableOpacity>
          </View>
        </SafeAreaView>
      )}
    </Animated.View>
  );
}
