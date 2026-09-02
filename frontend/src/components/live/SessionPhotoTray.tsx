import { AppText as Text } from "../ui/AppText";
import React, { useEffect, useMemo, useState } from "react";
import { Modal, ScrollView, TouchableOpacity, View, useWindowDimensions } from "react-native";
import { Image } from "expo-image";
import { ArrowLeft, Images, RotateCcw, X } from "lucide-react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";
import type { InvocationPhoto } from "./invocationPhoto";

interface SessionPhotoTrayProps {
  photos: InvocationPhoto[];
  onReshare: (photo: InvocationPhoto) => void;
  disabled?: boolean;
}

export function SessionPhotoTray({ photos, onReshare, disabled = false }: SessionPhotoTrayProps) {
  const { colors } = useTheme();
  const { width } = useWindowDimensions();
  const [open, setOpen] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const current = photos.at(-1) ?? null;
  const selected = useMemo(
    () => photos.find((photo) => photo.id === selectedId) ?? null,
    [photos, selectedId],
  );

  useEffect(() => {
    if (!open) setSelectedId(null);
  }, [open]);

  if (!current) return null;
  const tileWidth = Math.floor((Math.min(width, 620) - 52) / 3);

  return (
    <>
      <TouchableOpacity
        onPress={() => setOpen(true)}
        style={{
          alignSelf: "center",
          flexDirection: "row",
          alignItems: "center",
          gap: 8,
          borderRadius: 18,
          paddingHorizontal: 10,
          paddingVertical: 6,
          marginBottom: 10,
          backgroundColor: withAlpha(colors.secondary, 0.94),
        }}
        accessibilityRole="button"
        accessibilityLabel={`View ${photos.length} ${photos.length === 1 ? "photo" : "photos"} shared this session`}
      >
        <Image source={{ uri: current.uri }} style={{ width: 28, height: 28, borderRadius: 8 }} />
        <Images size={15} color={colors.foreground} />
        <Text style={{ color: colors.foreground, fontSize: 12, fontWeight: "600" }}>
          {photos.length} {photos.length === 1 ? "photo" : "photos"}
        </Text>
      </TouchableOpacity>

      <Modal
        visible={open}
        animationType="slide"
        presentationStyle="pageSheet"
        onRequestClose={() => (selected ? setSelectedId(null) : setOpen(false))}
      >
        <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}>
          <View
            style={{
              flexDirection: "row",
              alignItems: "center",
              justifyContent: "space-between",
              minHeight: 62,
              paddingHorizontal: 16,
              borderBottomWidth: 1,
              borderBottomColor: colors.border,
            }}
          >
            {selected ? (
              <TouchableOpacity
                onPress={() => setSelectedId(null)}
                style={{ width: 40, height: 40, alignItems: "center", justifyContent: "center" }}
                accessibilityRole="button"
                accessibilityLabel="Back to session photos"
              >
                <ArrowLeft size={21} color={colors.foreground} />
              </TouchableOpacity>
            ) : (
              <View style={{ width: 40 }} />
            )}
            <View style={{ alignItems: "center", flex: 1 }}>
              <Text style={{ color: colors.foreground, fontSize: 18, fontWeight: "600" }}>
                {selected ? "Shared photo" : "Photos shared this session"}
              </Text>
              {!selected && (
                <Text style={{ color: colors.mutedForeground, fontSize: 12, marginTop: 2 }}>
                  Eura is looking at the latest one
                </Text>
              )}
            </View>
            <TouchableOpacity
              onPress={() => setOpen(false)}
              style={{ width: 40, height: 40, alignItems: "center", justifyContent: "center" }}
              accessibilityRole="button"
              accessibilityLabel="Close session photos"
            >
              <X size={20} color={colors.foreground} />
            </TouchableOpacity>
          </View>

          {selected ? (
            <View style={{ flex: 1, padding: 20 }}>
              <Image
                source={{ uri: selected.uri }}
                style={{
                  flex: 1,
                  width: "100%",
                  borderRadius: 18,
                  backgroundColor: colors.secondary,
                }}
                contentFit="contain"
              />
              {selected.id === current.id ? (
                <Text style={{ color: colors.mutedForeground, textAlign: "center", marginTop: 16 }}>
                  This is Eura&apos;s current photo.
                </Text>
              ) : (
                <TouchableOpacity
                  onPress={() => {
                    onReshare(selected);
                    setOpen(false);
                  }}
                  disabled={disabled}
                  style={{
                    marginTop: 16,
                    minHeight: 52,
                    borderRadius: 26,
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: 8,
                    backgroundColor: colors.primary,
                    opacity: disabled ? 0.45 : 1,
                  }}
                  accessibilityRole="button"
                  accessibilityLabel="Ask Eura about this photo again"
                  accessibilityState={{ disabled }}
                >
                  <RotateCcw size={18} color={colors.primaryForeground} />
                  <Text style={{ color: colors.primaryForeground, fontWeight: "600" }}>
                    Ask about this again
                  </Text>
                </TouchableOpacity>
              )}
            </View>
          ) : (
            <ScrollView
              contentContainerStyle={{
                padding: 16,
                flexDirection: "row",
                flexWrap: "wrap",
                gap: 10,
              }}
            >
              {[...photos].reverse().map((photo) => {
                const isCurrent = photo.id === current.id;
                return (
                  <TouchableOpacity
                    key={photo.id}
                    onPress={() => setSelectedId(photo.id)}
                    style={{ width: tileWidth }}
                    accessibilityRole="button"
                    accessibilityLabel={isCurrent ? "Current photo" : "Photo shared earlier"}
                  >
                    <Image
                      source={{ uri: photo.uri }}
                      style={{
                        width: tileWidth,
                        height: tileWidth,
                        borderRadius: 14,
                        borderWidth: isCurrent ? 2 : 0,
                        borderColor: colors.primary,
                        backgroundColor: colors.secondary,
                      }}
                      contentFit="cover"
                    />
                    <Text
                      style={{
                        color: isCurrent ? colors.primary : colors.mutedForeground,
                        fontSize: 11,
                        fontWeight: isCurrent ? "700" : "500",
                        marginTop: 5,
                      }}
                    >
                      {isCurrent ? "Current" : "Shared earlier"}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </ScrollView>
          )}
        </SafeAreaView>
      </Modal>
    </>
  );
}
