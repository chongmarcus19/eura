import React, { useRef, useState, useCallback } from "react";
import {
  View,
  Text,
  TouchableOpacity,
  Modal,
  Animated as RNAnimated,
  StyleSheet,
  Platform,
  StatusBar,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Camera, CameraView } from "expo-camera";
import { X, SwitchCamera, Flame } from "lucide-react-native";
import { useTheme } from "../theme/ThemeContext";
import { CaptureShutter } from "../components/CaptureShutter";
import { analyzeAndAddItems } from "../services/api/closet.service";
import { logDailySnap } from "../services/api/dailySnap.service";
import * as FileSystem from "expo-file-system/legacy";

interface DailySnapScreenProps {
  visible: boolean;
  onClose: () => void;
  streak: number;
}

export function DailySnapScreen({ visible, onClose, streak }: DailySnapScreenProps) {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const cameraRef = useRef<CameraView>(null);
  const [facing, setFacing] = useState<"front" | "back">("front");
  const [isCapturing, setIsCapturing] = useState(false);
  const [status, setStatus] = useState<"ready" | "captured" | "processing" | "done">("ready");
  const [itemsAdded, setItemsAdded] = useState(0);
  const flashOpacity = useRef(new RNAnimated.Value(0)).current;

  const handleCapture = useCallback(async () => {
    if (!cameraRef.current || isCapturing) return;
    setIsCapturing(true);

    try {
      // Flash effect
      await new Promise<void>((resolve) => {
        RNAnimated.timing(flashOpacity, {
          toValue: 0.8,
          duration: 75,
          useNativeDriver: true,
        }).start(() => resolve());
      });

      const result = await cameraRef.current!.takePictureAsync({ quality: 0.85 });

      RNAnimated.timing(flashOpacity, {
        toValue: 0,
        duration: 200,
        useNativeDriver: true,
      }).start();

      if (!result) {
        setIsCapturing(false);
        return;
      }

      setStatus("processing");

      // Process the photo
      const base64 = await FileSystem.readAsStringAsync(result.uri, {
        encoding: FileSystem.EncodingType.Base64,
      });

      const analyzeResult = await analyzeAndAddItems(base64);
      setItemsAdded(analyzeResult.count);

      // Log the daily snap
      await logDailySnap().catch(() => {});

      // Clean up temp file
      FileSystem.deleteAsync(result.uri, { idempotent: true }).catch(() => {});

      setStatus("done");
    } catch (err) {
      console.error("Daily snap capture failed:", err);
      RNAnimated.timing(flashOpacity, {
        toValue: 0,
        duration: 200,
        useNativeDriver: true,
      }).start();
      setStatus("ready");
    } finally {
      setIsCapturing(false);
    }
  }, [isCapturing, flashOpacity]);

  const handleClose = () => {
    setStatus("ready");
    setItemsAdded(0);
    onClose();
  };

  const handleFlip = () => {
    setFacing((prev) => (prev === "front" ? "back" : "front"));
  };

  if (!visible) return null;

  return (
    <Modal visible={visible} animationType="slide" presentationStyle="fullScreen">
      <View style={{ flex: 1, backgroundColor: "#0D0D0F" }}>
        {/* Camera */}
        <CameraView ref={cameraRef} style={StyleSheet.absoluteFill} facing={facing} />

        {/* Flash overlay */}
        <RNAnimated.View
          style={{
            ...StyleSheet.absoluteFillObject,
            backgroundColor: "#FFFFFF",
            opacity: flashOpacity,
          }}
          pointerEvents="none"
        />

        <View
          style={{ flex: 1, paddingTop: insets.top, paddingBottom: insets.bottom }}
          pointerEvents="box-none"
        >
          {/* Top bar */}
          <View
            style={{
              flexDirection: "row",
              justifyContent: "space-between",
              alignItems: "center",
              paddingHorizontal: 20,
              paddingTop: 12,
            }}
          >
            <TouchableOpacity
              onPress={handleClose}
              hitSlop={{ top: 16, bottom: 16, left: 16, right: 16 }}
              style={{
                width: 40,
                height: 40,
                borderRadius: 20,
                backgroundColor: "rgba(13, 13, 15, 0.4)",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <X size={20} color="#F7F6F3" />
            </TouchableOpacity>

            {streak > 0 && (
              <View
                style={{
                  flexDirection: "row",
                  alignItems: "center",
                  backgroundColor: "rgba(162, 167, 242, 0.25)",
                  paddingHorizontal: 12,
                  paddingVertical: 6,
                  borderRadius: 16,
                }}
              >
                <Flame size={14} color={colors.primary} />
                <Text
                  style={{ color: colors.primary, fontSize: 13, fontWeight: "600", marginLeft: 4 }}
                >
                  {streak}
                </Text>
              </View>
            )}

            <TouchableOpacity
              onPress={handleFlip}
              style={{
                width: 40,
                height: 40,
                borderRadius: 20,
                backgroundColor: "rgba(13, 13, 15, 0.4)",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <SwitchCamera size={20} color="#F7F6F3" />
            </TouchableOpacity>
          </View>

          {/* Center content */}
          <View style={{ flex: 1, justifyContent: "center", alignItems: "center" }}>
            {status === "ready" && (
              <Text
                style={{
                  color: "#F7F6F3",
                  fontSize: 20,
                  fontWeight: "600",
                  textAlign: "center",
                  textShadowColor: "rgba(0,0,0,0.5)",
                  textShadowOffset: { width: 0, height: 1 },
                  textShadowRadius: 4,
                }}
              >
                What are you wearing?
              </Text>
            )}
            {status === "processing" && (
              <View style={{ alignItems: "center" }}>
                <Text
                  style={{
                    color: "#F7F6F3",
                    fontSize: 18,
                    fontWeight: "600",
                    textShadowColor: "rgba(0,0,0,0.5)",
                    textShadowOffset: { width: 0, height: 1 },
                    textShadowRadius: 4,
                  }}
                >
                  Adding to your closet...
                </Text>
              </View>
            )}
            {status === "done" && (
              <View style={{ alignItems: "center" }}>
                <Text
                  style={{
                    color: "#F7F6F3",
                    fontSize: 24,
                    fontWeight: "700",
                    textShadowColor: "rgba(0,0,0,0.5)",
                    textShadowOffset: { width: 0, height: 1 },
                    textShadowRadius: 4,
                  }}
                >
                  {itemsAdded} {itemsAdded === 1 ? "item" : "items"} added
                </Text>
                <TouchableOpacity
                  onPress={handleClose}
                  style={{
                    marginTop: 20,
                    backgroundColor: colors.primary,
                    paddingHorizontal: 32,
                    paddingVertical: 14,
                    borderRadius: 24,
                  }}
                >
                  <Text
                    style={{ color: colors.primaryForeground, fontSize: 16, fontWeight: "600" }}
                  >
                    Done
                  </Text>
                </TouchableOpacity>
              </View>
            )}
          </View>

          {/* Bottom bar — shutter */}
          {status === "ready" && (
            <View style={{ alignItems: "center", paddingBottom: 40 }}>
              <CaptureShutter onPress={handleCapture} disabled={isCapturing} />
            </View>
          )}
        </View>
      </View>
    </Modal>
  );
}
