import { AppText as Text } from "../ui/AppText";
/**
 * CameraInvocationSheet — the camera Eura only sees through when she's invited.
 *
 * Voice mode is blind by design: there is no preview behind the orb, so the camera being on screen
 * IS the privacy signal. This sheet is the whole of the camera's existence — it opens on an explicit
 * invocation (the user taps the camera, or Eura asks to see something), the user takes a photo,
 * and "Show Eura" hands that photo over. Closing it puts her back in the dark.
 *
 * Voice stays live the entire time — she can talk you through the shot — so the orb and the mic
 * control ride along on the sheet.
 *
 * CameraDisclosure sits on top of all of it the first time round. This sheet is the only place a
 * camera read can begin, so it is the only place the notice about what persists from one can be
 * guaranteed to land before the behaviour does.
 */

import React, { useCallback, useRef, useState } from "react";
import { View, TouchableOpacity, StyleSheet } from "react-native";
import { Image } from "expo-image";
import { SafeAreaView } from "react-native-safe-area-context";
import { CameraView } from "expo-camera";
import { manipulateAsync, SaveFormat } from "expo-image-manipulator";
import { X, SwitchCamera, Mic, MicOff } from "lucide-react-native";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import { CameraDisclosure } from "./CameraDisclosure";
import { MiraOrb } from "../MiraOrb";
import { HangerLoader } from "../ui/HangerLoader";
import type { AgentState } from "../../hooks/useHumeEVI";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";

/**
 * The photo travels to Eura over the sidecar WebSocket, so its size is latency the user feels while
 * waiting for her to speak. A raw iPhone frame is ~12MP / several MB; 1280px is well past what the
 * vision read and the rate-me scorer need. Downscale before it ever hits the wire.
 */
const INVOCATION_PHOTO_MAX_WIDTH = 1280;
const INVOCATION_PHOTO_QUALITY = 0.7;

interface CameraInvocationSheetProps {
  /** Hand the captured photo to Eura. Resolves when she's been prompted to react. */
  onShowEura: (base64: string) => Promise<void>;
  onClose: () => void;
  /** Eura asked to see something, rather than the user opening the camera themselves. */
  invitedByEura?: boolean;
  agentState: AgentState;
  isAudioEnabled: boolean;
  onToggleAudio: () => void;
}

export function CameraInvocationSheet({
  onShowEura,
  onClose,
  invitedByEura = false,
  agentState,
  isAudioEnabled,
  onToggleAudio,
}: CameraInvocationSheetProps) {
  const { colors } = useTheme();
  const cameraRef = useRef<CameraView>(null);
  const [isFrontCamera, setIsFrontCamera] = useState(true);
  const [photo, setPhoto] = useState<{ uri: string; base64: string } | null>(null);
  const [isCapturing, setIsCapturing] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const orbState =
    agentState === "thinking" ? "thinking" : agentState === "listening" ? "listening" : "idle";

  const handleShutter = useCallback(async () => {
    if (!cameraRef.current || isCapturing) return;
    setIsCapturing(true);
    setError(null);
    try {
      const shot = await cameraRef.current.takePictureAsync({ skipProcessing: true });
      if (!shot?.uri) {
        setError("That photo didn't come through. Try again.");
        return;
      }
      const sized = await manipulateAsync(
        shot.uri,
        [{ resize: { width: INVOCATION_PHOTO_MAX_WIDTH } }],
        { compress: INVOCATION_PHOTO_QUALITY, format: SaveFormat.JPEG, base64: true },
      );
      if (!sized.base64) {
        setError("That photo didn't come through. Try again.");
        return;
      }
      setPhoto({ uri: sized.uri, base64: sized.base64 });
    } catch (err) {
      console.warn("[CameraInvocation] Capture failed:", err);
      setError("That photo didn't come through. Try again.");
    } finally {
      setIsCapturing(false);
    }
  }, [isCapturing]);

  const handleShowEura = useCallback(() => {
    if (!photo || isSending) return;
    setIsSending(true);
    // Hand off and get out of the way IMMEDIATELY. The send, the backend's camera read and the
    // turn that prompts her all happen in the background — making the user watch a spinner while
    // that round-trips is the thing that made this feel slow. LiveScreen owns any error surfacing,
    // since by then this sheet is gone.
    void onShowEura(photo.base64);
    onClose();
  }, [photo, isSending, onShowEura, onClose]);

  const handleRetake = useCallback(() => {
    setPhoto(null);
    setError(null);
  }, []);

  return (
    <Animated.View
      entering={FadeIn.duration(220)}
      exiting={FadeOut.duration(180)}
      style={[StyleSheet.absoluteFillObject, { backgroundColor: colors.background, zIndex: 60 }]}
    >
      {photo ? (
        <Image source={{ uri: photo.uri }} style={StyleSheet.absoluteFill} contentFit="cover" />
      ) : (
        <CameraView
          ref={cameraRef}
          style={StyleSheet.absoluteFill}
          facing={isFrontCamera ? "front" : "back"}
        />
      )}

      <SafeAreaView style={{ flex: 1 }} pointerEvents="box-none">
        {/* Top row — close + what Eura can see right now */}
        <View
          style={{
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "space-between",
            paddingHorizontal: 16,
            paddingTop: 8,
          }}
        >
          <TouchableOpacity
            onPress={onClose}
            disabled={isSending}
            style={{
              width: 44,
              height: 44,
              borderRadius: 22,
              backgroundColor: withAlpha(colors.background, 0.58),
              alignItems: "center",
              justifyContent: "center",
              opacity: isSending ? 0.4 : 1,
            }}
            accessibilityRole="button"
            accessibilityLabel="Close camera"
            accessibilityHint="Eura stops seeing the camera"
          >
            <X color={colors.foreground} size={22} />
          </TouchableOpacity>

          <View
            style={{
              flexDirection: "row",
              alignItems: "center",
              gap: 8,
              paddingHorizontal: 14,
              paddingVertical: 8,
              borderRadius: 20,
              backgroundColor: withAlpha(colors.background, 0.58),
            }}
          >
            <View
              style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: colors.primary }}
            />
            <Text style={{ color: colors.foreground, fontSize: 13, fontWeight: "500" }}>
              {photo ? "Not sent yet" : "Camera on"}
            </Text>
          </View>

          <TouchableOpacity
            onPress={onToggleAudio}
            style={{
              width: 44,
              height: 44,
              borderRadius: 22,
              backgroundColor: isAudioEnabled
                ? withAlpha(colors.background, 0.58)
                : withAlpha(colors.destructive, 0.3),
              alignItems: "center",
              justifyContent: "center",
            }}
            accessibilityRole="button"
            accessibilityLabel={isAudioEnabled ? "Mute microphone" : "Unmute microphone"}
          >
            {isAudioEnabled ? (
              <Mic color={colors.foreground} size={20} />
            ) : (
              <MicOff color={colors.destructive} size={20} />
            )}
          </TouchableOpacity>
        </View>

        {invitedByEura && !photo && (
          <Animated.View
            entering={FadeIn.delay(150)}
            style={{ alignItems: "center", marginTop: 16 }}
          >
            <View
              style={{
                paddingHorizontal: 16,
                paddingVertical: 10,
                borderRadius: 18,
                backgroundColor: withAlpha(colors.primary, 0.9),
              }}
            >
              <Text style={{ color: colors.primaryForeground, fontSize: 14, fontWeight: "600" }}>
                Eura wants to see — take a photo
              </Text>
            </View>
          </Animated.View>
        )}

        {error && (
          <Animated.View entering={FadeIn} style={{ alignItems: "center", marginTop: 16 }}>
            <View
              style={{
                paddingHorizontal: 16,
                paddingVertical: 10,
                borderRadius: 18,
                backgroundColor: withAlpha(colors.destructive, 0.9),
              }}
            >
              <Text style={{ color: colors.destructiveForeground, fontSize: 13 }}>{error}</Text>
            </View>
          </Animated.View>
        )}

        <View style={{ flex: 1 }} pointerEvents="none" />

        {/* Eura stays present while the camera is up — she can talk you through the shot */}
        <View style={{ alignItems: "center", marginBottom: 12 }} pointerEvents="none">
          <MiraOrb state={orbState} size="sm" />
        </View>

        {/* Bottom row — shoot, or decide what to do with the shot */}
        <View style={{ paddingHorizontal: 32, paddingBottom: 24 }}>
          {photo ? (
            <View style={{ flexDirection: "row", alignItems: "center", gap: 12 }}>
              <TouchableOpacity
                onPress={handleRetake}
                disabled={isSending}
                style={{
                  paddingHorizontal: 24,
                  paddingVertical: 16,
                  borderRadius: 28,
                  backgroundColor: withAlpha(colors.background, 0.68),
                  opacity: isSending ? 0.4 : 1,
                }}
                accessibilityRole="button"
                accessibilityLabel="Retake photo"
              >
                <Text style={{ color: colors.foreground, fontSize: 15, fontWeight: "600" }}>
                  Retake
                </Text>
              </TouchableOpacity>

              <TouchableOpacity
                onPress={handleShowEura}
                disabled={isSending}
                style={{
                  flex: 1,
                  flexDirection: "row",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 8,
                  paddingVertical: 16,
                  borderRadius: 28,
                  backgroundColor: colors.primary,
                }}
                accessibilityRole="button"
                accessibilityLabel="Show Eura this photo"
                accessibilityHint="Sends the photo to Eura so she can react"
              >
                {isSending ? (
                  <>
                    <HangerLoader size={20} color={colors.primaryForeground} />
                    <Text
                      style={{ color: colors.primaryForeground, fontSize: 16, fontWeight: "600" }}
                    >
                      Showing Eura...
                    </Text>
                  </>
                ) : (
                  <Text
                    style={{ color: colors.primaryForeground, fontSize: 16, fontWeight: "600" }}
                  >
                    Show Eura
                  </Text>
                )}
              </TouchableOpacity>
            </View>
          ) : (
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "center" }}>
              <View style={{ flex: 1 }} />
              <TouchableOpacity
                onPress={handleShutter}
                disabled={isCapturing}
                style={{
                  width: 76,
                  height: 76,
                  borderRadius: 38,
                  backgroundColor: colors.background,
                  alignItems: "center",
                  justifyContent: "center",
                  borderWidth: 3,
                  borderColor: "rgba(255, 255, 255, 0.35)",
                  opacity: isCapturing ? 0.5 : 1,
                }}
                accessibilityRole="button"
                accessibilityLabel="Take photo"
              >
                <View
                  style={{
                    width: 62,
                    height: 62,
                    borderRadius: 31,
                    backgroundColor: colors.background,
                    borderWidth: 2,
                    borderColor: withAlpha(colors.foreground, 0.15),
                  }}
                />
              </TouchableOpacity>
              <View style={{ flex: 1, alignItems: "flex-end" }}>
                <TouchableOpacity
                  onPress={() => setIsFrontCamera((prev) => !prev)}
                  style={{
                    width: 48,
                    height: 48,
                    borderRadius: 24,
                    backgroundColor: withAlpha(colors.background, 0.58),
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                  accessibilityRole="button"
                  accessibilityLabel="Flip camera"
                >
                  <SwitchCamera color={colors.foreground} size={22} />
                </TouchableOpacity>
              </View>
            </View>
          )}
        </View>
      </SafeAreaView>

      {/* Last child, so it covers the viewfinder and every control on the sheet.
          Renders null once acknowledged. */}
      <CameraDisclosure />
    </Animated.View>
  );
}
