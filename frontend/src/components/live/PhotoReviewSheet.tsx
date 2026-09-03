import { AppText as Text } from "../ui/AppText";
import React, { useCallback, useState } from "react";
import { StyleSheet, TouchableOpacity, View } from "react-native";
import { Image } from "expo-image";
import { SafeAreaView } from "react-native-safe-area-context";
import { Images, X } from "lucide-react-native";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";
import { PhotoDisclosure } from "./PhotoDisclosure";
import type { InvocationPhoto } from "./invocationPhoto";

interface PhotoReviewSheetProps {
  photo: InvocationPhoto;
  onShowEura: (photo: InvocationPhoto) => Promise<void>;
  onAskEuraNow: (photo: InvocationPhoto) => Promise<void>;
  onChooseAnother: () => void;
  onClose: () => void;
}

/** Library-photo confirmation. Picking is not sharing; this explicit action is. */
export function PhotoReviewSheet({
  photo,
  onShowEura,
  onAskEuraNow,
  onChooseAnother,
  onClose,
}: PhotoReviewSheetProps) {
  const { colors } = useTheme();
  const [isSending, setIsSending] = useState(false);

  const handleShow = useCallback(
    (askNow = false) => {
      if (isSending) return;
      setIsSending(true);
      void (askNow ? onAskEuraNow(photo) : onShowEura(photo));
      onClose();
    },
    [isSending, onAskEuraNow, onClose, onShowEura, photo],
  );

  return (
    <Animated.View
      entering={FadeIn.duration(220)}
      exiting={FadeOut.duration(180)}
      style={[StyleSheet.absoluteFillObject, { backgroundColor: colors.background, zIndex: 60 }]}
    >
      <Image source={{ uri: photo.uri }} style={StyleSheet.absoluteFill} contentFit="contain" />
      <SafeAreaView style={{ flex: 1 }} pointerEvents="box-none">
        <View style={{ paddingHorizontal: 16, paddingTop: 8, alignItems: "flex-start" }}>
          <TouchableOpacity
            onPress={onClose}
            disabled={isSending}
            style={{
              width: 44,
              height: 44,
              borderRadius: 22,
              backgroundColor: withAlpha(colors.background, 0.72),
              alignItems: "center",
              justifyContent: "center",
            }}
            accessibilityRole="button"
            accessibilityLabel="Cancel photo"
          >
            <X size={22} color={colors.foreground} />
          </TouchableOpacity>
        </View>
        <View style={{ flex: 1 }} />
        <View style={{ paddingHorizontal: 24, paddingBottom: 24 }}>
          <View style={{ flexDirection: "row", gap: 12 }}>
            <TouchableOpacity
              onPress={onChooseAnother}
              disabled={isSending}
              style={{
                flexDirection: "row",
                alignItems: "center",
                justifyContent: "center",
                gap: 7,
                paddingHorizontal: 18,
                paddingVertical: 16,
                borderRadius: 28,
                backgroundColor: withAlpha(colors.background, 0.82),
              }}
              accessibilityRole="button"
              accessibilityLabel="Choose another photo"
            >
              <Images size={18} color={colors.foreground} />
              <Text style={{ color: colors.foreground, fontSize: 14, fontWeight: "600" }}>
                Choose another
              </Text>
            </TouchableOpacity>
            <TouchableOpacity
              onPress={() => handleShow(false)}
              disabled={isSending}
              style={{
                flex: 1,
                alignItems: "center",
                justifyContent: "center",
                paddingVertical: 16,
                borderRadius: 28,
                backgroundColor: colors.primary,
              }}
              accessibilityRole="button"
              accessibilityLabel="Add this photo to Eura's context"
              accessibilityHint="Lets Eura use this photo when you speak next"
            >
              <Text style={{ color: colors.primaryForeground, fontSize: 16, fontWeight: "600" }}>
                Add to context
              </Text>
            </TouchableOpacity>
          </View>
          <TouchableOpacity
            onPress={() => handleShow(true)}
            disabled={isSending}
            style={{
              alignSelf: "center",
              marginTop: 10,
              paddingHorizontal: 12,
              paddingVertical: 6,
            }}
            accessibilityRole="button"
            accessibilityLabel="Ask Eura about this photo now"
            accessibilityHint="Sends the photo and starts an immediate response"
          >
            <Text style={{ color: colors.foreground, fontSize: 13, fontWeight: "600" }}>
              Ask Eura now
            </Text>
          </TouchableOpacity>
        </View>
      </SafeAreaView>
      <PhotoDisclosure />
    </Animated.View>
  );
}
