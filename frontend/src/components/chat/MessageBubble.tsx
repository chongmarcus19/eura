import { AppText as Text } from "../ui/AppText";
import React, { useMemo, useState } from "react";
import { View, TouchableOpacity, ScrollView } from "react-native";
import { Image } from "expo-image";
import Animated, { FadeIn, useReducedMotion } from "react-native-reanimated";
import { useTheme } from "../../theme/ThemeContext";
import { ShopProductCard, shopCardHeight } from "../ui/ShopProductCard";
import { ReferenceCard, REFERENCE_CARD_WIDTH, referenceCardHeight } from "../ui/ReferenceCard";
import type {
  Message,
  ShopProduct,
  ShopProductsAttachment,
  ReferenceCard as ReferenceCardData,
  ReferenceCardsAttachment,
} from "../../services/api/types";

/**
 * The voice door caps the wire at 5 (backend `MAX_SHOP_CARDS`) and so does the text door. Enforced
 * again on render because this payload is PERSISTED on the message: a bubble from before either
 * cap existed is still in someone's history, and a chat turn is not a place to scroll a catalogue.
 */
const MAX_SHOP_CARDS = 5;
/** Narrower than the voice strip's 140 — a chat bubble is ~280pt wide, so two cards and a peek. */
const CHAT_CARD_WIDTH = 116;
/** Fixed height for the strip — see the note at its ScrollView, and `shopCardHeight`. */
const CHAT_CARD_HEIGHT = shopCardHeight(CHAT_CARD_WIDTH);
const REFERENCE_CARD_HEIGHT = referenceCardHeight(REFERENCE_CARD_WIDTH);

interface OutfitItemData {
  item_id: string;
  display_name: string;
  category?: string;
  color?: string;
  image?: string; // base64
}

interface OutfitGroupData {
  label: string;
  items: OutfitItemData[];
  score?: number;
  reasoning?: string;
}

interface MessageBubbleProps {
  message: Message;
  onSuggestionPress?: (label: string) => void;
  onActionPress?: (action: { type: string; label: string; payload: any }) => void;
  animateEntrance?: boolean;
}

export function MessageBubble({
  message,
  onSuggestionPress,
  onActionPress,
  animateEntrance = false,
}: MessageBubbleProps) {
  const { colors } = useTheme();
  const isUser = message.role === "user";
  const reduceMotion = useReducedMotion();

  // Parse outfit attachment for inline display (single or multi-outfit)
  const { outfitItems, outfitGroups } = useMemo(() => {
    if (isUser || !message.attachments)
      return {
        outfitItems: [] as OutfitItemData[],
        outfitGroups: null as OutfitGroupData[] | null,
      };
    const outfitAttachment = message.attachments.find(
      (a) => a.type === "outfit" && typeof a.data === "string",
    );
    if (!outfitAttachment?.data) return { outfitItems: [], outfitGroups: null };
    try {
      const payload = JSON.parse(outfitAttachment.data);
      // Multi-outfit shape: { outfits: [{label, items, score, reasoning}, ...] }
      if (Array.isArray(payload?.outfits) && payload.outfits.length > 1) {
        const groups: OutfitGroupData[] = payload.outfits
          .filter((g: any) => Array.isArray(g.items) && g.items.length > 0)
          .map((g: any) => ({
            label: g.label || "Option",
            items: g.items.filter((it: any) => it.item_id),
            score: g.score,
            reasoning: g.reasoning,
          }));
        if (groups.length > 1) {
          return { outfitItems: [], outfitGroups: groups };
        }
      }
      // Single outfit shape: { items: [...] }
      const items = Array.isArray(payload?.items) ? payload.items : [];
      return { outfitItems: items.filter((it: any) => it.item_id), outfitGroups: null };
    } catch {
      return { outfitItems: [], outfitGroups: null };
    }
  }, [isUser, message.attachments]);

  // The reference card — the piece she NAMED in this reply. Parsed defensively for the same
  // reason the picks below are: a malformed attachment must cost the card, never the message the
  // user is reading.
  const referenceCards = useMemo<ReferenceCardData[]>(() => {
    if (isUser || !message.attachments) return [];
    const attachment = message.attachments.find(
      (a) => a.type === "reference_card" && typeof a.data === "string",
    );
    if (!attachment?.data) return [];
    try {
      const payload = JSON.parse(attachment.data) as ReferenceCardsAttachment;
      if (!Array.isArray(payload?.cards)) return [];
      // An imageless or nameless card renders as an empty box — worse than nothing at all.
      return payload.cards.filter((c) => c && c.image_url && c.item_name);
    } catch {
      return [];
    }
  }, [isUser, message.attachments]);

  // Parse the shop-turn attachment — the picks from a text-mode "find me a navy blazer". Same
  // shape the sidecar pushes on a voice turn (backend card_contract.py), so the same card renders
  // it. Mirrors the outfit branch above, including the swallow-on-failure: a malformed payload
  // must cost the products, never the message the user is reading.
  const shopProducts = useMemo<ShopProduct[]>(() => {
    if (isUser || !message.attachments) return [];
    const attachment = message.attachments.find(
      (a) => a.type === "products" && typeof a.data === "string",
    );
    if (!attachment?.data) return [];
    try {
      const payload = JSON.parse(attachment.data) as ShopProductsAttachment;
      if (!Array.isArray(payload?.products)) return [];
      // A card with neither a title nor a brand renders as an empty tile, which is worse than one
      // fewer — the same rule both backend doors apply before they send.
      return payload.products.filter((p) => p && (p.title || p.brand)).slice(0, MAX_SHOP_CARDS);
    } catch {
      return [];
    }
  }, [isUser, message.attachments]);

  const [activeTab, setActiveTab] = useState(0);

  return (
    <Animated.View
      entering={
        animateEntrance
          ? reduceMotion
            ? FadeIn.duration(120)
            : FadeIn.duration(180).withInitialValues({
                opacity: 0,
                transform: [{ translateX: isUser ? 8 : -8 }],
              })
          : undefined
      }
      style={{
        alignItems: isUser ? "flex-end" : "flex-start",
        marginVertical: 4,
        marginHorizontal: 16,
      }}
    >
      {/* Message bubble */}
      <View
        style={{
          backgroundColor: isUser ? colors.primary : colors.secondary,
          borderRadius: 18,
          borderBottomRightRadius: isUser ? 4 : 18,
          borderBottomLeftRadius: isUser ? 18 : 4,
          paddingHorizontal: 14,
          paddingVertical: 10,
          maxWidth: "85%",
        }}
      >
        {/* Text content */}
        {message.content ? (
          <Text
            style={{
              color: isUser ? colors.primaryForeground : colors.foreground,
              fontSize: 15,
              lineHeight: 21,
            }}
          >
            {message.content}
          </Text>
        ) : null}

        {/* Image attachments */}
        {message.attachments
          ?.filter((a) => a.type === "image" && typeof a.data === "string" && a.data.length > 0)
          .map((attachment, idx) => (
            <Image
              key={idx}
              source={{
                uri: attachment.data.startsWith("data:")
                  ? attachment.data
                  : `data:image/jpeg;base64,${attachment.data}`,
              }}
              style={{
                width: 180,
                height: 220,
                borderRadius: 12,
                marginTop: message.content ? 8 : 0,
              }}
              contentFit="cover"
            />
          ))}

        {/* Inline outfit card — multi-outfit with pill tabs or single */}
        {(outfitItems.length > 0 || outfitGroups) &&
          (() => {
            const displayItems = outfitGroups ? outfitGroups[activeTab]?.items || [] : outfitItems;
            // Dynamic card sizing: fit all items in one row without scrolling
            // Bubble content width ≈ 280px. Subtract gaps (8px each), divide remaining by item count.
            const itemCount = displayItems.length || 1;
            const availableWidth = 280;
            const gapTotal = (itemCount - 1) * 8;
            const dynamicW = Math.min(80, Math.floor((availableWidth - gapTotal) / itemCount));
            const dynamicH = Math.round(dynamicW * 1.25);
            const cardSize = outfitGroups ? { w: 64, h: 80 } : { w: dynamicW, h: dynamicH };
            return (
              <View style={{ marginTop: message.content ? 12 : 0, flexShrink: 1 }}>
                {/* Pill tabs for multi-outfit */}
                {outfitGroups && (
                  <ScrollView
                    horizontal
                    showsHorizontalScrollIndicator={false}
                    style={{ marginBottom: 8 }}
                  >
                    {outfitGroups.map((group, i) => (
                      <TouchableOpacity
                        key={i}
                        onPress={() => setActiveTab(i)}
                        style={{
                          paddingHorizontal: 12,
                          paddingVertical: 5,
                          borderRadius: 14,
                          backgroundColor: i === activeTab ? colors.primary : colors.muted,
                          marginRight: 6,
                        }}
                      >
                        <Text
                          style={{
                            color: i === activeTab ? colors.primaryForeground : colors.foreground,
                            fontSize: 12,
                            fontWeight: "600",
                          }}
                        >
                          {group.label}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </ScrollView>
                )}

                <View
                  style={{
                    flexDirection: "row",
                    flexWrap: "wrap",
                    gap: 8,
                    justifyContent: "center",
                  }}
                >
                  {displayItems.map((item: OutfitItemData, index: number) => (
                    <View
                      key={`${item.item_id}-${index}`}
                      style={{ width: cardSize.w, alignItems: "center" }}
                    >
                      <View
                        style={{
                          width: cardSize.w,
                          height: cardSize.h,
                          borderRadius: 10,
                          backgroundColor: colors.muted,
                          overflow: "hidden",
                          marginBottom: 4,
                        }}
                      >
                        {item.image ? (
                          <Image
                            source={{ uri: `data:image/jpeg;base64,${item.image}` }}
                            style={{ width: "100%", height: "100%" }}
                            contentFit="cover"
                          />
                        ) : (
                          <View
                            style={{
                              flex: 1,
                              alignItems: "center",
                              justifyContent: "center",
                              padding: 4,
                            }}
                          >
                            <Text
                              style={{
                                color: colors.mutedForeground,
                                fontSize: 10,
                                textAlign: "center",
                              }}
                              numberOfLines={2}
                            >
                              {item.display_name}
                            </Text>
                          </View>
                        )}
                      </View>
                      <Text
                        style={{ color: colors.foreground, fontSize: 10, textAlign: "center" }}
                        numberOfLines={1}
                      >
                        {item.display_name}
                      </Text>
                    </View>
                  ))}
                </View>
              </View>
            );
          })()}

        {/* Shop picks — the products she just named, inline in the bubble. A horizontal scroll
            rather than the outfit grid, for the reason the voice strip is one too: these are
            alternatives to choose between, not pieces of one look. Deliberately NOT a bottom
            sheet — in text mode the picks belong to the message that produced them, so they
            scroll away with it instead of covering the conversation. */}
        {shopProducts.length > 0 && (
          // THE HEIGHT LIVES ON THIS VIEW, NOT ON THE SCROLLVIEW, and that is the whole fix.
          // A horizontal ScrollView has no intrinsic cross-axis size, so in a FlatList row —
          // unbounded height — it claims everything below it and the bubble runs off the screen,
          // burying the input. The obvious `style={{ height }}` on the ScrollView does NOT work
          // here: babel.config.js sets `jsxImportSource: 'nativewind'`, so every element goes
          // through NativeWind's runtime, which owns `style` on a wrapped ScrollView. Measured on
          // the simulator — with the height on the ScrollView the strip laid out at 444pt and its
          // own onLayout never fired at all; moved onto this plain View it lays out at 227.
          <View
            style={{
              marginTop: message.content ? 12 : 0,
              height: CHAT_CARD_HEIGHT,
              overflow: "hidden",
            }}
          >
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              contentContainerStyle={{ gap: 10, paddingRight: 4, alignItems: "flex-start" }}
            >
              {shopProducts.map((product, index) => (
                <ShopProductCard
                  // Products carry no id from the engine; the retailer URL is the stable
                  // identity, and the index keeps the key unique if two picks share a listing.
                  key={`${product.product_url || product.title}-${index}`}
                  product={product}
                  width={CHAT_CARD_WIDTH}
                />
              ))}
            </ScrollView>
          </View>
        )}

        {/* The pieces she named, inline. Backend order is head-to-toe with alternatives for one
            slot adjacent — render as received, never re-sorted. */}
        {referenceCards.length > 0 && (
          // Definite height on THIS VIEW, not on the ScrollView — the same fix, and the same
          // NativeWind caveat, as the shop strip above. Without it an outfit reply produced a
          // bubble that ran off the bottom of the screen and buried every message after it.
          <View
            style={{
              marginTop: message.content ? 12 : 0,
              height: REFERENCE_CARD_HEIGHT,
              overflow: "hidden",
            }}
          >
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              contentContainerStyle={{ gap: 10, paddingRight: 4, alignItems: "flex-start" }}
            >
              {referenceCards.map((card, index) => (
                <ReferenceCard key={`${card.image_url || card.item_name}-${index}`} card={card} />
              ))}
            </ScrollView>
          </View>
        )}
      </View>

      {/* Suggestion chips (assistant only) */}
      {!isUser && message.suggestions && message.suggestions.length > 0 && (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          style={{ marginTop: 8, maxWidth: "80%" }}
        >
          {message.suggestions.map((suggestion, idx) => (
            <TouchableOpacity
              key={idx}
              onPress={() => onSuggestionPress?.(suggestion.label)}
              style={{
                borderWidth: 1,
                borderColor: colors.primary,
                borderRadius: 16,
                paddingHorizontal: 12,
                paddingVertical: 6,
                marginRight: 8,
              }}
            >
              <Text style={{ color: colors.primary, fontSize: 13 }}>{suggestion.label}</Text>
            </TouchableOpacity>
          ))}
        </ScrollView>
      )}

      {/* Action buttons (assistant only) — skip outfit_preview since it's inline */}
      {!isUser &&
        message.actions &&
        message.actions.filter((a) => a.type !== "outfit_preview").length > 0 && (
          <View
            style={{
              flexDirection: "row",
              flexWrap: "wrap",
              marginTop: 8,
              maxWidth: "80%",
              gap: 8,
            }}
          >
            {message.actions
              .filter((a) => a.type !== "outfit_preview")
              .map((action, idx) => (
                <TouchableOpacity
                  key={idx}
                  onPress={() => onActionPress?.(action)}
                  style={{
                    backgroundColor: colors.primary,
                    borderRadius: 16,
                    paddingHorizontal: 14,
                    paddingVertical: 8,
                  }}
                >
                  <Text
                    style={{ color: colors.primaryForeground, fontSize: 13, fontWeight: "500" }}
                  >
                    {action.label}
                  </Text>
                </TouchableOpacity>
              ))}
          </View>
        )}
    </Animated.View>
  );
}
