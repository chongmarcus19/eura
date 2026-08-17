import { AppText as Text } from "../ui/AppText";
import React, { useState, useEffect, useRef } from "react";
import { View, TouchableOpacity, Alert, Modal, StyleSheet, StatusBar } from "react-native";
import { Image } from "expo-image";
import { ScrollView } from "react-native";
import Animated, { FadeIn } from "react-native-reanimated";
import * as ImagePicker from "expo-image-picker";
import { CameraView, useCameraPermissions } from "expo-camera";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import {
  Camera as CameraIcon,
  AlertTriangle,
  X,
  ImageIcon,
  SwitchCamera,
} from "lucide-react-native";
import { MiraOrb } from "../MiraOrb";
import { onboardingService } from "../../services/api/onboarding.service";
import type { ColorAnalysisResponse, CaptureGuidanceTip } from "../../services/api/types";
import { ColorPaletteResult } from "./ColorPaletteResult";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";

/** Max retake nudges before we stop showing the nudge (client-side cap). */
const MAX_RETAKE_NUDGES = 2;

interface ColorPaletteStepProps {
  onComplete: (result: ColorAnalysisResponse) => void;
  onManualSelect: () => void;
}

export function ColorPaletteStep({ onComplete, onManualSelect }: ColorPaletteStepProps) {
  const [selfieUri, setSelfieUri] = useState<string | null>(null);
  const [showCamera, setShowCamera] = useState(false);
  const [cameraReady, setCameraReady] = useState(false);
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [analysisResult, setAnalysisResult] = useState<ColorAnalysisResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retakeCount, setRetakeCount] = useState(0);
  const [captureTips, setCaptureTips] = useState<CaptureGuidanceTip[]>([]);
  const [facing, setFacing] = useState<"front" | "back">("front");
  const [permission, requestPermission] = useCameraPermissions();
  const cameraRef = useRef<CameraView>(null);
  const insets = useSafeAreaInsets();
  const { colors } = useTheme();

  // Fetch capture guidance tips on mount
  useEffect(() => {
    onboardingService
      .getCaptureGuidance()
      .then((guidance) => setCaptureTips(guidance.tips))
      .catch(() => {
        // Fallback tips if endpoint is unavailable
        setCaptureTips([
          {
            icon: "sun",
            text: "Face a window with natural daylight",
            detail: "Avoid overhead lights, lamps, or direct sunlight",
          },
          {
            icon: "face",
            text: "Remove heavy makeup if possible",
            detail: "Foundation and lipstick can shift your natural coloring",
          },
          {
            icon: "flash",
            text: "Turn off your flash",
            detail: "Flash changes your skin's natural color. Use natural light instead",
          },
        ]);
      });
  }, []);

  const handleOpenCamera = async () => {
    if (!permission?.granted) {
      const result = await requestPermission();
      if (!result.granted) {
        Alert.alert("Permission Required", "Camera permission is needed to take a selfie.");
        return;
      }
    }
    setCameraReady(false);
    setFacing("front");
    setShowCamera(true);
  };

  const handleFlipCamera = () => {
    setCameraReady(false);
    setFacing((prev) => (prev === "front" ? "back" : "front"));
  };

  const handleCapture = async () => {
    if (!cameraRef.current || !cameraReady) return;
    const photo = await cameraRef.current.takePictureAsync({ quality: 0.9 });
    if (photo) {
      setSelfieUri(photo.uri);
      setShowCamera(false);
      setError(null);
    }
  };

  const handlePickImage = async () => {
    const { status } = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (status !== "granted") {
      Alert.alert("Permission Required", "Photo library permission is needed to select images.");
      return;
    }

    const result = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ["images"],
      allowsEditing: true,
      aspect: [3, 4],
      quality: 0.9,
    });

    if (!result.canceled && result.assets[0]) {
      setSelfieUri(result.assets[0].uri);
      setShowCamera(false);
      setError(null);
    }
  };

  const handleTryDifferent = () => {
    setSelfieUri(null);
    setError(null);
    handleOpenCamera();
  };

  const handleAnalyze = async () => {
    if (!selfieUri) return;

    setIsAnalyzing(true);
    setError(null);

    try {
      // Send image URI directly — service handles multipart/form-data
      const result = await onboardingService.analyzeColorPalette(selfieUri);

      if (result.status === "rejected") {
        // RED tier: show rejection inline, don't navigate to results
        const title = result.rejection?.title || "Photo issue detected";
        const message = result.rejection?.message || "Please try a different photo.";
        setError(`${title}\n${message}`);
        setSelfieUri(null);
      } else {
        // YELLOW/GREEN tier: show results
        setAnalysisResult(result);
      }
    } catch (err: any) {
      console.error("Color analysis failed:", err);
      setSelfieUri(null);
      setError(
        "We couldn't analyze this photo. Make sure your face is clearly visible with good lighting, then try again.",
      );
    } finally {
      setIsAnalyzing(false);
    }
  };

  const handleReAnalyze = () => {
    setRetakeCount((c) => c + 1);
    setAnalysisResult(null);
    setSelfieUri(null);
    setError(null);
    handleOpenCamera();
  };

  // Full-screen camera modal — renders above everything (no parent borders)
  const cameraModal = (
    <Modal visible={showCamera} animationType="slide" statusBarTranslucent>
      <StatusBar barStyle="light-content" />
      <View style={styles.cameraContainer}>
        {/* Camera feed — fills entire screen */}
        <CameraView
          key={facing}
          ref={cameraRef}
          style={StyleSheet.absoluteFillObject}
          facing={facing}
          flash="off"
          mirror={facing === "front"}
          onCameraReady={() => setCameraReady(true)}
        />

        {/* Close button — top left, respects safe area */}
        <TouchableOpacity
          style={[styles.closeButton, { top: insets.top + 10 }]}
          onPress={() => setShowCamera(false)}
        >
          <X size={24} color="#fff" />
        </TouchableOpacity>

        {/* Bottom bar: gallery icon + shutter, respects safe area */}
        <View style={[styles.bottomBar, { bottom: insets.bottom + 20 }]}>
          {/* Gallery icon — bottom left */}
          <TouchableOpacity style={styles.galleryButton} onPress={handlePickImage}>
            <ImageIcon size={24} color="#fff" />
          </TouchableOpacity>

          {/* Shutter button — center */}
          <TouchableOpacity
            style={[styles.shutterButton, !cameraReady && styles.shutterDisabled]}
            onPress={handleCapture}
            disabled={!cameraReady}
          >
            <View style={styles.shutterInner} />
          </TouchableOpacity>

          {/* Flip camera — bottom right */}
          <TouchableOpacity style={styles.galleryButton} onPress={handleFlipCamera}>
            <SwitchCamera size={24} color="#fff" />
          </TouchableOpacity>
        </View>
      </View>
    </Modal>
  );

  // Show results if analysis is complete (YELLOW/GREEN tier)
  if (analysisResult) {
    return (
      <>
        {cameraModal}
        <ColorPaletteResult
          result={analysisResult}
          onConfirm={() => onComplete(analysisResult)}
          onReAnalyze={handleReAnalyze}
          hideRetakeNudge={retakeCount >= MAX_RETAKE_NUDGES}
        />
      </>
    );
  }

  // Analyzing state
  if (isAnalyzing) {
    return (
      <View className="flex-1 items-center justify-center px-6">
        <MiraOrb state="thinking" size="lg" />
        <Text style={{ color: colors.foreground }} className="text-xl font-semibold mt-6">
          Analyzing your colors...
        </Text>
        <Text
          style={{ color: colors.mutedForeground, opacity: 0.7 }}
          className="text-base mt-2 text-center"
        >
          This takes a few seconds
        </Text>
      </View>
    );
  }

  return (
    <>
      {cameraModal}
      <ScrollView className="flex-1 px-6 pt-8" contentContainerStyle={{ flexGrow: 1 }}>
        <Animated.View entering={FadeIn.duration(500)}>
          {/* Header */}
          <Text style={{ color: colors.foreground }} className="font-display text-3xl mb-2">
            Let's find your colors
          </Text>
          <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-base mb-6">
            Take a selfie and Eura will determine which colors look best on you based on your skin
            tone, hair, and eyes.
          </Text>

          {/* Capture guidance tips */}
          {captureTips.length > 0 && (
            <View
              style={{ backgroundColor: withAlpha(colors.primary, 0.08) }}
              className="rounded-2xl p-4 mb-6"
            >
              <Text style={{ color: colors.foreground }} className="text-sm font-medium mb-2">
                For best results:
              </Text>
              {captureTips.map((tip) => (
                <View key={tip.text} className="mb-2">
                  <Text style={{ color: colors.mutedForeground, opacity: 0.8 }} className="text-sm">
                    {tip.text}
                  </Text>
                  <Text style={{ color: colors.mutedForeground, opacity: 0.5 }} className="text-xs">
                    {tip.detail}
                  </Text>
                </View>
              ))}
            </View>
          )}

          {/* Selfie preview or capture buttons */}
          {selfieUri ? (
            <View className="items-center mb-6">
              <Image
                source={{ uri: selfieUri }}
                style={{ width: 192, height: 256, borderRadius: 16 }}
                contentFit="cover"
              />
              <TouchableOpacity onPress={handleTryDifferent} className="mt-3">
                <Text style={{ color: colors.primary }} className="font-medium">
                  Try a different photo
                </Text>
              </TouchableOpacity>

              {/* Analyze button */}
              <TouchableOpacity
                onPress={handleAnalyze}
                style={{ backgroundColor: colors.primary }}
                className="mt-4 rounded-full px-8 py-3"
              >
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="font-semibold text-base"
                >
                  Analyze My Colors
                </Text>
              </TouchableOpacity>
            </View>
          ) : (
            <View className="mb-6">
              <TouchableOpacity
                onPress={handleOpenCamera}
                style={{ backgroundColor: colors.primary }}
                className="rounded-full h-12 flex-row items-center justify-center mb-3"
              >
                <CameraIcon size={20} color={colors.primaryForeground} style={{ marginRight: 8 }} />
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="font-semibold text-base"
                >
                  Take a Selfie
                </Text>
              </TouchableOpacity>

              <TouchableOpacity onPress={handlePickImage} className="items-center">
                <Text style={{ color: colors.primary }} className="font-medium text-sm">
                  or import from library
                </Text>
              </TouchableOpacity>
            </View>
          )}

          {/* Error / rejection message */}
          {error && (
            <View className="bg-red-50 rounded-2xl p-4 mb-4 flex-row">
              <AlertTriangle size={18} color="#DC2626" style={{ marginRight: 8, marginTop: 1 }} />
              <Text className="text-sm text-red-600 flex-1">{error}</Text>
            </View>
          )}

          {/* Skip this step */}
          <TouchableOpacity onPress={onManualSelect} className="mt-2 mb-8">
            <Text
              style={{ color: colors.mutedForeground, opacity: 0.6 }}
              className="text-center text-sm"
            >
              Skip for now — I'll set this up later
            </Text>
          </TouchableOpacity>
        </Animated.View>
      </ScrollView>
    </>
  );
}

const styles = StyleSheet.create({
  cameraContainer: {
    flex: 1,
    backgroundColor: "#000",
  },
  closeButton: {
    position: "absolute",
    left: 20,
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: "rgba(0,0,0,0.4)",
    alignItems: "center",
    justifyContent: "center",
  },
  bottomBar: {
    position: "absolute",
    left: 0,
    right: 0,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 40,
  },
  galleryButton: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: "rgba(0,0,0,0.4)",
    alignItems: "center",
    justifyContent: "center",
  },
  shutterButton: {
    width: 72,
    height: 72,
    borderRadius: 36,
    borderWidth: 4,
    borderColor: "#fff",
    alignItems: "center",
    justifyContent: "center",
  },
  shutterDisabled: {
    opacity: 0.4,
  },
  shutterInner: {
    width: 58,
    height: 58,
    borderRadius: 29,
    backgroundColor: "#fff",
  },
});
