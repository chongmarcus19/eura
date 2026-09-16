import React, { useState } from "react";
import { Modal, ScrollView, TouchableOpacity, View, useWindowDimensions } from "react-native";
import { Image } from "expo-image";
import { Images, Layers3, ShoppingBag, Sparkles, X } from "lucide-react-native";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import { SafeAreaView } from "react-native-safe-area-context";
import { AppText as Text } from "../ui/AppText";
import { ReferenceCard } from "../ui/ReferenceCard";
import { ShopProductCard, shopCardHeight } from "../ui/ShopProductCard";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";
import type { OutfitItem } from "../../hooks/useEuraSidecar";
import { artifactImageUri, type SessionArtifact } from "./sessionArtifacts";
import { LookBoardView } from "./LookBoard";

interface LiveArtifactStageProps {
  artifact: SessionArtifact | null;
  artifacts: SessionArtifact[];
  onSelectArtifact: (id: string) => void;
  onDismissArtifact: () => void;
}

const artifactIcon = (artifact: SessionArtifact, color: string) => {
  switch (artifact.kind) {
    case "shop":
      return <ShoppingBag size={16} color={color} />;
    case "reference":
      return <Images size={16} color={color} />;
    case "look_board":
      return <Layers3 size={16} color={color} />;
    case "visualization":
      return <Sparkles size={16} color={color} />;
    case "outfit":
      return <Layers3 size={16} color={color} />;
  }
};

function OutfitCard({ item, width }: { item: OutfitItem; width: number }) {
  const { colors } = useTheme();
  return (
    <View style={{ width }} accessibilityLabel={item.display_name || "Outfit item"}>
      <View
        style={{
          width,
          height: Math.round(width * 1.25),
          borderRadius: 14,
          overflow: "hidden",
          backgroundColor: colors.secondary,
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {item.image ? (
          <Image
            source={{ uri: `data:image/jpeg;base64,${item.image}` }}
            style={{ width: "100%", height: "100%" }}
            contentFit="cover"
          />
        ) : (
          <Text
            style={{ color: colors.mutedForeground, fontSize: 12, textAlign: "center", padding: 8 }}
            numberOfLines={3}
          >
            {item.display_name}
          </Text>
        )}
      </View>
      <Text
        style={{ color: colors.foreground, fontSize: 12, fontWeight: "500", marginTop: 6 }}
        numberOfLines={2}
      >
        {item.display_name}
      </Text>
    </View>
  );
}

function OutfitArtifactBody({
  artifact,
  cardWidth,
}: {
  artifact: Extract<SessionArtifact, { kind: "outfit" }>;
  cardWidth: number;
}) {
  const { colors } = useTheme();
  const [groupIndex, setGroupIndex] = useState(0);
  const groups = artifact.groups?.length ? artifact.groups : null;
  const items = groups?.[groupIndex]?.items ?? artifact.items;

  return (
    <View>
      {groups && groups.length > 1 && (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={{ paddingHorizontal: 24, gap: 8, marginBottom: 12 }}
        >
          {groups.map((group, index) => (
            <TouchableOpacity
              key={`${group.label}-${index}`}
              onPress={() => setGroupIndex(index)}
              style={{
                borderRadius: 16,
                paddingHorizontal: 12,
                paddingVertical: 7,
                backgroundColor: index === groupIndex ? colors.primary : colors.secondary,
              }}
              accessibilityRole="tab"
              accessibilityState={{ selected: index === groupIndex }}
              accessibilityLabel={group.label || `Outfit option ${index + 1}`}
            >
              <Text
                style={{
                  color: index === groupIndex ? colors.primaryForeground : colors.foreground,
                  fontSize: 12,
                  fontWeight: "600",
                }}
              >
                {group.label || `Option ${index + 1}`}
              </Text>
            </TouchableOpacity>
          ))}
        </ScrollView>
      )}
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={{ paddingHorizontal: 24, gap: 14, alignItems: "flex-start" }}
      >
        {items.map((item, index) => (
          <OutfitCard
            key={`${item.item_id || item.display_name}-${index}`}
            item={item}
            width={cardWidth}
          />
        ))}
      </ScrollView>
    </View>
  );
}

function ArtifactBody({ artifact }: { artifact: SessionArtifact }) {
  const { width } = useWindowDimensions();
  const cardWidth = Math.min(132, Math.floor((width - 72) / 2.35));

  if (artifact.kind === "visualization") {
    return (
      <View style={{ alignItems: "center", paddingHorizontal: 24 }}>
        <Image
          source={{ uri: artifactImageUri(artifact.image) }}
          style={{ width: "100%", maxWidth: 420, height: 250, borderRadius: 18 }}
          contentFit="contain"
          accessibilityLabel="Image Eura created"
        />
      </View>
    );
  }

  if (artifact.kind === "outfit") {
    return <OutfitArtifactBody artifact={artifact} cardWidth={cardWidth} />;
  }

  if (artifact.kind === "look_board") {
    return <LookBoardView board={artifact.board} />;
  }

  const body =
    artifact.kind === "shop"
      ? artifact.products.map((product, index) => (
          <ShopProductCard
            key={`${product.product_url || product.title}-${index}`}
            product={product}
            width={cardWidth}
          />
        ))
      : artifact.cards.map((card, index) => (
          <ReferenceCard
            key={`${card.image_url || card.item_name}-${index}`}
            card={card}
            width={cardWidth}
          />
        ));

  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      style={artifact.kind === "shop" ? { height: shopCardHeight(cardWidth) } : undefined}
      contentContainerStyle={{ paddingHorizontal: 24, gap: 14, alignItems: "flex-start" }}
    >
      {body}
    </ScrollView>
  );
}

export function LiveArtifactStage({
  artifact,
  artifacts,
  onSelectArtifact,
  onDismissArtifact,
}: LiveArtifactStageProps) {
  const { colors } = useTheme();
  const [historyOpen, setHistoryOpen] = useState(false);

  if (!artifact) return null;

  return (
    <>
      <Animated.View
        key={artifact.id}
        entering={FadeIn.duration(250)}
        exiting={FadeOut.duration(180)}
        style={{ width: "100%", maxWidth: 620, alignSelf: "center", marginTop: 24 }}
      >
        <View
          style={{
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "space-between",
            paddingHorizontal: 24,
            marginBottom: 14,
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8, flex: 1 }}>
            {artifactIcon(artifact, colors.mutedForeground)}
            <Text
              style={{ color: colors.mutedForeground, fontSize: 13, fontWeight: "600", flex: 1 }}
              numberOfLines={1}
            >
              {artifact.title}
            </Text>
          </View>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
            {artifacts.length > 1 && (
              <TouchableOpacity
                onPress={() => setHistoryOpen(true)}
                style={{
                  flexDirection: "row",
                  alignItems: "center",
                  gap: 5,
                  paddingHorizontal: 10,
                  height: 32,
                  borderRadius: 16,
                  backgroundColor: withAlpha(colors.secondary, 0.9),
                }}
                accessibilityRole="button"
                accessibilityLabel={`View all ${artifacts.length} session artifacts`}
              >
                <Layers3 size={14} color={colors.foreground} />
                <Text style={{ color: colors.foreground, fontSize: 12 }}>{artifacts.length}</Text>
              </TouchableOpacity>
            )}
            <TouchableOpacity
              onPress={onDismissArtifact}
              style={{
                width: 32,
                height: 32,
                borderRadius: 16,
                backgroundColor: withAlpha(colors.secondary, 0.9),
                alignItems: "center",
                justifyContent: "center",
              }}
              accessibilityRole="button"
              accessibilityLabel="Hide current artifact"
            >
              <X size={15} color={colors.foreground} />
            </TouchableOpacity>
          </View>
        </View>
        <ArtifactBody artifact={artifact} />
      </Animated.View>

      <Modal
        visible={historyOpen}
        animationType="slide"
        presentationStyle="pageSheet"
        onRequestClose={() => setHistoryOpen(false)}
      >
        <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}>
          <View
            style={{
              flexDirection: "row",
              alignItems: "center",
              justifyContent: "space-between",
              paddingHorizontal: 20,
              paddingVertical: 14,
              borderBottomWidth: 1,
              borderBottomColor: colors.border,
            }}
          >
            <View>
              <Text style={{ color: colors.foreground, fontSize: 20, fontWeight: "600" }}>
                This session
              </Text>
              <Text style={{ color: colors.mutedForeground, fontSize: 13, marginTop: 2 }}>
                {artifacts.length} {artifacts.length === 1 ? "artifact" : "artifacts"}
              </Text>
            </View>
            <TouchableOpacity
              onPress={() => setHistoryOpen(false)}
              style={{
                width: 40,
                height: 40,
                borderRadius: 20,
                backgroundColor: colors.secondary,
                alignItems: "center",
                justifyContent: "center",
              }}
              accessibilityRole="button"
              accessibilityLabel="Close session artifacts"
            >
              <X size={19} color={colors.foreground} />
            </TouchableOpacity>
          </View>
          <ScrollView contentContainerStyle={{ padding: 20, gap: 12 }}>
            {[...artifacts].reverse().map((entry) => (
              <TouchableOpacity
                key={entry.id}
                onPress={() => {
                  onSelectArtifact(entry.id);
                  setHistoryOpen(false);
                }}
                style={{
                  flexDirection: "row",
                  alignItems: "center",
                  gap: 12,
                  minHeight: 64,
                  borderRadius: 16,
                  paddingHorizontal: 16,
                  paddingVertical: 12,
                  backgroundColor: colors.card,
                  borderWidth: entry.id === artifact.id ? 1 : 0,
                  borderColor: colors.primary,
                }}
                accessibilityRole="button"
                accessibilityLabel={`Show ${entry.title}`}
              >
                <View
                  style={{
                    width: 36,
                    height: 36,
                    borderRadius: 18,
                    alignItems: "center",
                    justifyContent: "center",
                    backgroundColor: colors.secondary,
                  }}
                >
                  {artifactIcon(entry, colors.foreground)}
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={{ color: colors.foreground, fontSize: 15, fontWeight: "600" }}>
                    {entry.title}
                  </Text>
                  <Text style={{ color: colors.mutedForeground, fontSize: 12, marginTop: 2 }}>
                    {entry.kind === "shop"
                      ? `${entry.products.length} product${entry.products.length === 1 ? "" : "s"}`
                      : entry.kind === "reference"
                        ? `${entry.cards.length} reference${entry.cards.length === 1 ? "" : "s"}`
                        : entry.kind === "look_board"
                          ? entry.board.slots.length + " coordinated pieces"
                          : entry.kind === "outfit"
                            ? `${entry.items.length} piece${entry.items.length === 1 ? "" : "s"}`
                            : "Image"}
                  </Text>
                </View>
              </TouchableOpacity>
            ))}
          </ScrollView>
        </SafeAreaView>
      </Modal>
    </>
  );
}
