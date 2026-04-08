import React, { useEffect, useState } from "react";
import { View, Text, TouchableOpacity, ActivityIndicator } from "react-native";
import Animated, { SlideInDown, SlideOutUp } from "react-native-reanimated";
import { Check, AlertTriangle } from "lucide-react-native";

export interface BackgroundProcessing {
  isActive: boolean;
  totalPhotos: number;
  completedPhotos: number;
  totalItemsAdded: number;
  failedPhotos: number;
  status: "processing" | "success" | "partial_failure";
}

interface AddModePillProps {
  processing: BackgroundProcessing;
  onViewPress: () => void;
  onDismiss: () => void;
}

export function AddModePill({ processing, onViewPress, onDismiss }: AddModePillProps) {
  const [visible, setVisible] = useState(true);

  // Auto-dismiss after success/partial_failure
  useEffect(() => {
    if (processing.status === "success") {
      const timer = setTimeout(() => {
        setVisible(false);
        onDismiss();
      }, 4000);
      return () => clearTimeout(timer);
    }
    if (processing.status === "partial_failure") {
      const timer = setTimeout(() => {
        setVisible(false);
        onDismiss();
      }, 6000);
      return () => clearTimeout(timer);
    }
  }, [processing.status, onDismiss]);

  if (!visible) return null;

  const isProcessing = processing.status === "processing";
  const isSuccess = processing.status === "success";
  const isPartialFailure = processing.status === "partial_failure";

  const bgColor = isPartialFailure
    ? "rgba(245, 158, 11, 0.9)"
    : isSuccess
      ? "rgba(34, 197, 94, 0.9)"
      : "rgba(13, 13, 15, 0.75)";

  return (
    <Animated.View
      entering={SlideInDown.duration(300)}
      exiting={SlideOutUp.duration(200)}
      style={{
        position: "absolute",
        top: 110,
        alignSelf: "center",
        zIndex: 9998,
        borderRadius: 20,
        backgroundColor: bgColor,
        paddingHorizontal: 16,
        paddingVertical: 10,
        flexDirection: "row",
        alignItems: "center",
        gap: 8,
        shadowColor: "#000",
        shadowOffset: { width: 0, height: 2 },
        shadowOpacity: 0.3,
        shadowRadius: 4,
        elevation: 5,
      }}
    >
      {isProcessing && (
        <>
          <ActivityIndicator size="small" color="#F7F6F3" />
          <Text style={{ color: "#F7F6F3", fontSize: 14, fontWeight: "500" }}>
            Adding {processing.completedPhotos}/{processing.totalPhotos} items...
          </Text>
        </>
      )}

      {isSuccess && (
        <>
          <Check size={16} color="#FFFFFF" />
          <Text style={{ color: "#FFFFFF", fontSize: 14, fontWeight: "500" }}>
            {processing.totalItemsAdded} items added
          </Text>
          <TouchableOpacity onPress={onViewPress}>
            <Text
              style={{
                color: "#FFFFFF",
                fontSize: 14,
                fontWeight: "700",
                textDecorationLine: "underline",
              }}
            >
              View
            </Text>
          </TouchableOpacity>
        </>
      )}

      {isPartialFailure && (
        <>
          <AlertTriangle size={16} color="#FFFFFF" />
          <Text style={{ color: "#FFFFFF", fontSize: 14, fontWeight: "500" }}>
            {processing.totalItemsAdded} items added, {processing.failedPhotos} failed
          </Text>
        </>
      )}
    </Animated.View>
  );
}
