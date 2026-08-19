import { AppText as Text } from "../ui/AppText";
/**
 * ShopProductStrip — the product picks from a shop turn, on screen while Eura names them.
 *
 * A horizontal strip rather than the outfit sheet's grid: these are alternatives to choose
 * between, not pieces of one look, and the strip keeps the orb and subtitles visible while she
 * talks. Tapping a card opens the retailer — that's the whole interaction. No purchase flow, no
 * bookmarking, no analytics; this is a surfacing change.
 *
 * Renders nothing when there are no products, so a coaching turn, a search that came back empty,
 * and EURA_SHOP_ENABLED being off all look the same on screen: no strip at all.
 *
 * THIS FILE OWNS THE OVERLAY, NOT THE CARD. The card itself moved to ui/ShopProductCard when the
 * text door started rendering the same picks inline in a chat bubble — one component, so the two
 * surfaces can't drift on what a pick looks like or which URLs are safe to open. What stays here
 * is everything that is specific to talking to her: the bottom sheet, the slide animation, the
 * dismiss control, and the count line she is speaking over.
 */

import React from "react";
import { View, TouchableOpacity, ScrollView } from "react-native";
import Animated, { SlideInDown, SlideOutDown } from "react-native-reanimated";
import { X } from "lucide-react-native";
import { useTheme } from "../../theme/ThemeContext";
import { ShopProductCard, SHOP_CARD_WIDTH } from "../ui/ShopProductCard";
import type { ShopProduct } from "../../hooks/useEuraSidecar";

export interface ShopProductStripProps {
  products: ShopProduct[] | null;
  onDismiss: () => void;
}

export function ShopProductStrip({ products, onDismiss }: ShopProductStripProps) {
  const { colors } = useTheme();

  if (!products || products.length === 0) return null;

  return (
    <Animated.View
      entering={SlideInDown.duration(400)}
      exiting={SlideOutDown.duration(300)}
      style={{
        position: "absolute",
        bottom: 0,
        left: 0,
        right: 0,
        backgroundColor: colors.card,
        borderTopLeftRadius: 24,
        borderTopRightRadius: 24,
        paddingTop: 16,
        paddingBottom: 32,
        zIndex: 30,
        shadowColor: "#000",
        shadowOffset: { width: 0, height: -4 },
        shadowOpacity: 0.3,
        shadowRadius: 12,
        elevation: 10,
      }}
    >
      <View
        style={{
          flexDirection: "row",
          alignItems: "center",
          justifyContent: "space-between",
          paddingHorizontal: 20,
          marginBottom: 12,
        }}
      >
        <Text style={{ color: colors.mutedForeground, fontSize: 13, fontWeight: "600" }}>
          {products.length === 1 ? "What I found" : `${products.length} I'd look at`}
        </Text>
        <TouchableOpacity
          onPress={onDismiss}
          style={{
            width: 32,
            height: 32,
            borderRadius: 16,
            backgroundColor: colors.secondary,
            alignItems: "center",
            justifyContent: "center",
          }}
          hitSlop={8}
          accessibilityRole="button"
          accessibilityLabel="Dismiss product suggestions"
        >
          <X size={16} color={colors.foreground} />
        </TouchableOpacity>
      </View>

      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={{ paddingHorizontal: 20, gap: 12 }}
      >
        {products.map((product, index) => (
          <ShopProductCard
            // Products carry no id from the engine; the retailer URL is the stable identity,
            // and the index keeps the key unique if two picks share one listing.
            key={`${product.product_url || product.title}-${index}`}
            product={product}
            width={SHOP_CARD_WIDTH}
          />
        ))}
      </ScrollView>
    </Animated.View>
  );
}
