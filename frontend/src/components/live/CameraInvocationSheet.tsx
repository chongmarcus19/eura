import { AppText as Text } from "../ui/AppText";
/**
 * CameraInvocationSheet — the camera Eura only sees through when she's invited.
 *
 * Voice mode is blind by design. This sheet is the whole of the camera's existence — it opens on
 * an explicit invocation (the user taps the camera, or Eura asks to see something), the user takes
 * a photo, and "Add to context" gives Eura that context for the next spoken turn. Closing it puts
 * her back in the dark; "Ask Eura now" remains an explicit immediate-response option.
 *
 * Voice stays live the entire time so Eura can talk the user through the shot. The mic control is
 * the only voice chrome this focused camera surface needs.
 *
 * PhotoDisclosure sits on top the first time round, shared with the library-photo route.
 */

import React, { useCallback, useRef, useState } from "react";
import { View, TouchableOpacity, StyleSheet } from "react-native";
import { Image } from "expo-image";
import { SafeAreaView } from "react-native-safe-area-context";
import { CameraView } from "expo-camera";
import { Check, X, SwitchCamera, Mic, MicOff } from "lucide-react-native";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import { PhotoDisclosure } from "./PhotoDisclosure";
import { prepareInvocationPhoto, type InvocationPhoto } from "./invocationPhoto";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";

interface CameraInvocationSheetProps {
  /** Accept the captured photo. Voice adds quiet context; text mode attaches it to the draft. */
  onConfirm: (photo: InvocationPhoto) => Promise<void> | void;
  /** Explicitly ask for an immediate voice response instead of quiet context. */
  onAskEuraNow?: (photo: InvocationPhoto) => Promise<void> | void;
  onClose: () => void;
  purpose?: "voice" | "attachment";
  /** Eura asked to see something, rather than the user opening the camera themselves. */
  invitedByEura?: boolean;
  isAudioEnabled?: boolean;
  onToggleAudio?: () => void;
}

export function CameraInvocationSheet({
  onConfirm,
  onAskEuraNow,
  onClose,
  purpose = "voice",
  invitedByEura = false,
  isAudioEnabled = true,
  onToggleAudio,
}: CameraInvocationSheetProps) {
  const { colors } = useTheme();
  const cameraRef = useRef<CameraView>(null);
  const [isFrontCamera, setIsFrontCamera] = useState(true);
  const [photo, setPhoto] = useState<InvocationPhoto | null>(null);
  const [isCapturing, setIsCapturing] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
      setPhoto(await prepareInvocationPhoto(shot.uri, "camera"));
    } catch (err) {
      console.warn("[CameraInvocation] Capture failed:", err);
      setError("That photo didn't come through. Try again.");
    } finally {
      setIsCapturing(false);
    }
  }, [isCapturing]);

  const handleConfirm = useCallback(
    (askNow = false) => {
      if (!photo || isSending) return;
      setIsSending(true);
      // Confirm and get out of the way immediately. Voice continues its send in the background;
      // text mode synchronously places the capture in the draft. Neither path needs a spinner here.
      void (askNow && onAskEuraNow ? onAskEuraNow(photo) : onConfirm(photo));
      onClose();
    },
    [photo, isSending, onConfirm, onAskEuraNow, onClose],
  );

  const handleRetake = useCallback(() => {
    setPhoto(null);
    setError(null);
  }, []);

  return (
    <Animated.View
      entering={FadeIn.duration(220)}
      exiting={FadeOut.duration(180)}
      style={[StyleSheet.absoluteFillObject, { backgroundColor: "#000000", zIndex: 60 }]}
    >
      {photo ? (
        <Image source={{ uri: photo.uri }} style={StyleSheet.absoluteFill} contentFit="cover" />
      ) : (
        <CameraView
          ref={cameraRef}
          style={StyleSheet.absoluteFill}
          facing={isFrontCamera ? "front" : "back"}
          mirror={isFrontCamera}
        />
      )}

      <SafeAreaView style={{ flex: 1 }} pointerEvents="box-none">
        {/* Camera is self-explanatory: only close and the still-live mic remain up top. */}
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
              backgroundColor: "rgba(0, 0, 0, 0.46)",
              alignItems: "center",
              justifyContent: "center",
              opacity: isSending ? 0.4 : 1,
            }}
            accessibilityRole="button"
            accessibilityLabel="Close camera"
            accessibilityHint={
              purpose === "attachment"
                ? "Closes the camera without attaching a photo"
                : "Eura stops seeing the camera"
            }
          >
            <X color="#FFFFFF" size={22} />
          </TouchableOpacity>

          <View style={{ flex: 1 }} />

          {purpose === "voice" && onToggleAudio ? (
            <TouchableOpacity
              onPress={onToggleAudio}
              style={{
                width: 44,
                height: 44,
                borderRadius: 22,
                backgroundColor: isAudioEnabled
                  ? "rgba(0, 0, 0, 0.46)"
                  : withAlpha(colors.destructive, 0.64),
                alignItems: "center",
                justifyContent: "center",
              }}
              accessibilityRole="button"
              accessibilityLabel={isAudioEnabled ? "Mute microphone" : "Unmute microphone"}
            >
              {isAudioEnabled ? (
                <Mic color="#FFFFFF" size={20} />
              ) : (
                <MicOff color="#FFFFFF" size={20} />
              )}
            </TouchableOpacity>
          ) : (
            <View style={{ width: 44, height: 44 }} />
          )}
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
                backgroundColor: "rgba(0, 0, 0, 0.58)",
              }}
            >
              <Text style={{ color: "#FFFFFF", fontSize: 14, fontWeight: "600" }}>
                Take a photo for Eura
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

        {/* Bottom row — shoot, or explicitly decide whether to share the shot. */}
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
                  backgroundColor: "rgba(0, 0, 0, 0.58)",
                  opacity: isSending ? 0.4 : 1,
                }}
                accessibilityRole="button"
                accessibilityLabel="Retake photo"
              >
                <Text style={{ color: "#FFFFFF", fontSize: 15, fontWeight: "600" }}>Retake</Text>
              </TouchableOpacity>

              <View
                style={{ flex: purpose === "voice" ? 1 : undefined, alignItems: "center", gap: 4 }}
              >
                <TouchableOpacity
                  onPress={() => handleConfirm(false)}
                  disabled={isSending}
                  style={{
                    alignSelf: "stretch",
                    width: purpose === "attachment" ? 56 : undefined,
                    height: purpose === "attachment" ? 56 : undefined,
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: 8,
                    paddingVertical: 16,
                    borderRadius: 28,
                    backgroundColor: colors.primary,
                  }}
                  accessibilityRole="button"
                  accessibilityLabel={
                    purpose === "attachment" ? "Use this photo" : "Add photo to Eura's context"
                  }
                  accessibilityHint={
                    purpose === "attachment"
                      ? "Adds the photo to your message without sending it"
                      : "Lets Eura use the photo when you speak next"
                  }
                >
                  {purpose === "attachment" ? (
                    <Check color={colors.primaryForeground} size={25} strokeWidth={2.5} />
                  ) : (
                    <Text
                      style={{ color: colors.primaryForeground, fontSize: 16, fontWeight: "600" }}
                    >
                      Add to context
                    </Text>
                  )}
                </TouchableOpacity>
                {purpose === "voice" && onAskEuraNow ? (
                  <TouchableOpacity
                    onPress={() => handleConfirm(true)}
                    disabled={isSending}
                    style={{
                      paddingHorizontal: 10,
                      paddingVertical: 6,
                      opacity: isSending ? 0.4 : 1,
                    }}
                    accessibilityRole="button"
                    accessibilityLabel="Ask Eura about this photo now"
                    accessibilityHint="Sends the photo and starts an immediate response"
                  >
                    <Text style={{ color: "#FFFFFF", fontSize: 13, fontWeight: "600" }}>
                      Ask Eura now
                    </Text>
                  </TouchableOpacity>
                ) : null}
              </View>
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
                  // The shutter is a camera control, not a themed surface. Keeping it white in
                  // both themes makes it immediately recognizable against the live preview.
                  backgroundColor: "rgba(0, 0, 0, 0.16)",
                  alignItems: "center",
                  justifyContent: "center",
                  borderWidth: 3,
                  borderColor: "#FFFFFF",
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
                    backgroundColor: "#FFFFFF",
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
                    backgroundColor: "rgba(0, 0, 0, 0.46)",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                  accessibilityRole="button"
                  accessibilityLabel="Flip camera"
                >
                  <SwitchCamera color="#FFFFFF" size={22} />
                </TouchableOpacity>
              </View>
            </View>
          )}
        </View>
      </SafeAreaView>

      {/* Last child, so it covers the viewfinder and every control on the sheet.
          Renders null once acknowledged. */}
      {purpose === "voice" && <PhotoDisclosure />}
    </Animated.View>
  );
}
