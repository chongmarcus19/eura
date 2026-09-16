import React, { useMemo, useState } from "react";
import { Modal, TouchableOpacity, View, useWindowDimensions } from "react-native";
import { Image } from "expo-image";
import { X } from "lucide-react-native";
import type { LookBoard, LookBoardSlot } from "../../services/api/types";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";
import { AppText as Text } from "../ui/AppText";

interface LookBoardProps {
  board: LookBoard;
}

type Placement = { left: number; top: number; width: number; height: number };

function placement(slot: LookBoardSlot["slot"], hasFull: boolean): Placement {
  const full: Record<LookBoardSlot["slot"], Placement> = {
    full: { left: 21, top: 5, width: 58, height: 58 },
    outerwear: { left: 4, top: 8, width: 37, height: 41 },
    top: { left: 54, top: 8, width: 41, height: 35 },
    bottom: { left: 52, top: 42, width: 42, height: 34 },
    feet: { left: 29, top: 68, width: 43, height: 23 },
    accessory: { left: 72, top: 68, width: 24, height: 22 },
  };
  const separates: Record<LookBoardSlot["slot"], Placement> = {
    outerwear: { left: 3, top: 4, width: 40, height: 42 },
    top: { left: 42, top: 4, width: 40, height: 36 },
    accessory: { left: 82, top: 9, width: 16, height: 24 },
    full: { left: 22, top: 5, width: 56, height: 58 },
    bottom: { left: 34, top: 39, width: 43, height: 38 },
    feet: { left: 31, top: 74, width: 45, height: 20 },
  };
  return (hasFull ? full : separates)[slot];
}

function sourceLabel(slot: LookBoardSlot): string {
  return slot.source === "owned" ? "From your wardrobe" : "Visual example";
}

export function LookBoardView({ board }: LookBoardProps) {
  const { colors } = useTheme();
  const { width: windowWidth } = useWindowDimensions();
  const boardWidth = Math.min(420, windowWidth - 40);
  const boardHeight = Math.round(boardWidth * 1.25);
  const hasFull = board.slots.some((slot) => slot.slot === "full");
  const [selected, setSelected] = useState<LookBoardSlot | null>(null);
  const [failed, setFailed] = useState<Record<string, boolean>>({});
  const ordered = useMemo(() => {
    const order = ["outerwear", "top", "full", "bottom", "feet", "accessory"];
    return [...board.slots].sort((a, b) => order.indexOf(a.slot) - order.indexOf(b.slot));
  }, [board.slots]);

  return (
    <>
      <View
        style={{
          width: boardWidth,
          height: boardHeight,
          alignSelf: "center",
          borderRadius: 24,
          overflow: "hidden",
          backgroundColor: colors.card,
          borderWidth: 1,
          borderColor: colors.border,
        }}
        accessibilityLabel={board.title + ", coordinated outfit"}
      >
        {ordered.map((slot) => {
          const p = placement(slot.slot, hasFull);
          const imageUri = slot.display_image_url || slot.image_url;
          const key = slot.slot + ":" + slot.item_name;
          const usableImage = Boolean(imageUri) && !failed[key];
          return (
            <TouchableOpacity
              key={key}
              activeOpacity={usableImage ? 0.82 : 1}
              onPress={() => usableImage && setSelected(slot)}
              style={{
                position: "absolute",
                left: (boardWidth * p.left) / 100,
                top: (boardHeight * p.top) / 100,
                width: (boardWidth * p.width) / 100,
                height: (boardHeight * p.height) / 100,
                borderRadius: 16,
                overflow: "hidden",
                backgroundColor: colors.secondary,
                borderWidth: 1,
                borderColor: withAlpha(colors.border, 0.8),
              }}
              accessibilityRole={usableImage ? "button" : "text"}
              accessibilityLabel={slot.slot + ": " + slot.item_name + ". " + sourceLabel(slot)}
              accessibilityHint={usableImage ? "Opens a larger view" : undefined}
            >
              {usableImage ? (
                <Image
                  source={{ uri: imageUri }}
                  style={{ width: "100%", flex: 1 }}
                  contentFit="contain"
                  transition={120}
                  onError={() => setFailed((current) => ({ ...current, [key]: true }))}
                />
              ) : (
                <View
                  style={{ flex: 1, alignItems: "center", justifyContent: "center", padding: 8 }}
                >
                  <Text
                    style={{ color: colors.mutedForeground, fontSize: 11, textAlign: "center" }}
                    numberOfLines={4}
                  >
                    {slot.item_name}
                  </Text>
                </View>
              )}
              <View
                style={{
                  paddingHorizontal: 7,
                  paddingVertical: 6,
                  backgroundColor: withAlpha(colors.background, 0.93),
                }}
              >
                <Text
                  style={{ color: colors.foreground, fontSize: 10, fontWeight: "600" }}
                  numberOfLines={2}
                >
                  {slot.item_name}
                </Text>
                <Text style={{ color: colors.mutedForeground, fontSize: 8.5 }} numberOfLines={1}>
                  {sourceLabel(slot)}
                </Text>
              </View>
            </TouchableOpacity>
          );
        })}
      </View>

      <Modal
        visible={selected != null}
        transparent
        animationType="fade"
        onRequestClose={() => setSelected(null)}
      >
        <View
          style={{
            flex: 1,
            backgroundColor: withAlpha(colors.background, 0.96),
            alignItems: "center",
            justifyContent: "center",
            padding: 24,
          }}
        >
          <TouchableOpacity
            onPress={() => setSelected(null)}
            style={{
              position: "absolute",
              right: 22,
              top: 58,
              width: 42,
              height: 42,
              borderRadius: 21,
              backgroundColor: colors.secondary,
              alignItems: "center",
              justifyContent: "center",
            }}
            accessibilityRole="button"
            accessibilityLabel="Close enlarged outfit item"
          >
            <X size={20} color={colors.foreground} />
          </TouchableOpacity>
          {selected && (
            <View style={{ width: "100%", maxWidth: 460, alignItems: "center" }}>
              <Image
                source={{ uri: selected.display_image_url || selected.image_url }}
                style={{ width: "100%", height: 430 }}
                contentFit="contain"
                accessibilityLabel={selected.item_name}
              />
              <Text
                style={{
                  color: colors.foreground,
                  fontSize: 18,
                  fontWeight: "600",
                  textAlign: "center",
                  marginTop: 18,
                }}
              >
                {selected.item_name}
              </Text>
              <Text style={{ color: colors.mutedForeground, fontSize: 13, marginTop: 5 }}>
                {sourceLabel(selected)}
              </Text>
            </View>
          )}
        </View>
      </Modal>
    </>
  );
}
