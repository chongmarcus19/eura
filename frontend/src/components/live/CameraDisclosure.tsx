import { AppText as Text } from "../ui/AppText";
/**
 * CameraDisclosure — the one time we tell the user what Eura keeps from a photo.
 *
 * Eura's internal closet is silent by design: every camera invocation fires a background job that
 * segments the visible garments and keeps a crop plus a FashionCLIP embedding of each, and the user
 * never sees an inventory, an upload screen, or anything to manage. That is a deliberate product
 * decision and it is the right one — but "the user never sees it" was true of the DISCLOSURE too,
 * which is a different thing. Until this component, nothing anywhere in the app said that anything
 * persists from a camera read. The Info.plist purpose strings are permission-prompt copy; they say
 * why the camera turns on, not what survives it.
 *
 * So this is shown once, over the camera, BEFORE the first photo can be taken. It is not a consent
 * gate in the legal sense — inviting the camera is the consent — it is the notice that makes that
 * invitation informed.
 *
 * The copy has to stay substantively identical to the "Photographs, and what we keep out of them"
 * section of https://eura.style/privacy.html. Two different descriptions of one behaviour is worse
 * than one imperfect description, so if you change the page, change this, and vice versa.
 */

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

/**
 * Renders nothing once the user has acknowledged. While the flag is still being read it renders an
 * OPAQUE scrim rather than nothing — failing towards "cover the camera" is the only safe direction,
 * since the alternative is briefly showing a live viewfinder we have not yet disclosed.
 */
export function CameraDisclosure() {
  const { colors } = useTheme();
  const [status, setStatus] = useState<Status>("loading");

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const seen = await AsyncStorage.getItem(PRIVACY_KEYS.CAMERA_DISCLOSURE_SEEN);
        if (!cancelled) setStatus(seen === "true" ? "acknowledged" : "needed");
      } catch (err) {
        // A storage failure must not swallow the disclosure. Showing it twice is a
        // papercut; never showing it is the thing we are fixing.
        console.warn("[CameraDisclosure] Could not read the flag, showing it:", err);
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
      await AsyncStorage.setItem(PRIVACY_KEYS.CAMERA_DISCLOSURE_SEEN, "true");
    } catch (err) {
      // Persisting is best-effort. If it fails they see this again next time, which
      // is the correct way round to be wrong.
      console.warn("[CameraDisclosure] Could not persist acknowledgement:", err);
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

            <Button onPress={handleAcknowledge} accessibilityLabel="Got it, open the camera">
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
