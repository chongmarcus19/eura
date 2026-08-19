/**
 * ReferenceCard — a picture of the piece Eura just named.
 *
 * When she says "a camp collar shirt would work here", a user who has never seen one cannot act
 * on the advice. This answers that, and nothing else: image, name, brand. No price, no "shop"
 * button, no strip of alternatives to choose between. It is a comprehension aid that happens to
 * be tappable, not a storefront — which is exactly why it is a separate component from
 * `ShopProductCard` rather than a `variant` prop on it. A shared component with a flag would
 * drift back toward the storefront one field at a time.
 *
 * WHAT IT DELIBERATELY REUSES: `openProductUrl` and `isOpenableWebUrl` from ShopProductCard, and
 * `ProductImage`. The open rule is load-bearing and non-obvious — handing the URL to the OS
 * foregrounds Safari, which backgrounds this app, and useHumeEVI's AppState handler treats
 * `background` as a full hang-up. So tapping a card would END THE CALL. A second copy of that
 * rule is a second place for it to be got wrong.
 */

import React, { useCallback } from "react";
import { View, TouchableOpacity } from "react-native";
import { ImageIcon } from "lucide-react-native";
import { AppText as Text } from "./AppText";
import { useTheme } from "../../theme/ThemeContext";
import { ProductImage } from "./ProductImage";
import { isOpenableWebUrl, openProductUrl } from "./ShopProductCard";
import type { ReferenceCard as ReferenceCardData } from "../../services/api/types";

export const REFERENCE_CARD_WIDTH = 120;

/**
 * Rendered height of a card at `width`.
 *
 * EXPORTED FOR THE SAME REASON `shopCardHeight` is, and to fix the same bug it fixes. A
 * horizontal ScrollView has no intrinsic cross-axis size, so inside a parent whose height is
 * unbounded — a FlatList row, which is what a chat bubble is — it claims all the space there is
 * and the bubble runs past the bottom of the screen, burying every message after it. Shipped
 * exactly that way: an outfit reply produced an endless bubble.
 *
 * The image well is SQUARE here (the shop card's is 1.25x), and there is no price row — this
 * card is image, name, brand and nothing else, which is the whole point of it being a separate
 * component. So the number cannot be borrowed from `shopCardHeight`; it has to come from here.
 *
 * Text block: title (up to two 12pt lines + 6 margin) and brand (10pt + 1 margin).
 */
export function referenceCardHeight(width: number = REFERENCE_CARD_WIDTH): number {
  const imageWell = width; // square
  const titleLines = 6 + 2 * 17;
  const brandLine = 1 + 14;
  return imageWell + titleLines + brandLine;
}

export interface ReferenceCardProps {
  card: ReferenceCardData;
  /** Card width in points. The image well is square — this is a reference, not a lookbook. */
  width?: number;
}

export function ReferenceCard({ card, width = REFERENCE_CARD_WIDTH }: ReferenceCardProps) {
  const { colors } = useTheme();
  const canOpen = isOpenableWebUrl(card.product_url || "");
  const onPress = useCallback(() => {
    void openProductUrl(card);
  }, [card]);

  return (
    <TouchableOpacity
      onPress={onPress}
      activeOpacity={0.7}
      disabled={!canOpen}
      style={{ width }}
      accessibilityRole={canOpen ? "link" : "image"}
      // Named as an example rather than as a product, so a screen reader hears what the card
      // MEANS. It is the same distinction the visual treatment makes.
      accessibilityLabel={`Example: ${card.item_name}${card.brand ? `, ${card.brand}` : ""}`}
      accessibilityHint={canOpen ? "Opens the product page" : undefined}
    >
      <View
        style={{
          backgroundColor: colors.secondary,
          width,
          height: width,
          borderRadius: 12,
          overflow: "hidden",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {card.image_url ? (
          <ProductImage
            url={card.image_url}
            style={{ width: "100%", height: "100%" }}
            contentFit="contain"
          />
        ) : (
          <ImageIcon size={28} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
        )}
      </View>

      <Text
        style={{ color: colors.foreground, fontSize: 12, fontWeight: "500", marginTop: 6 }}
        numberOfLines={2}
      >
        {card.item_name}
      </Text>

      {card.brand ? (
        <Text
          style={{ color: colors.mutedForeground, fontSize: 10, marginTop: 1 }}
          numberOfLines={1}
        >
          {card.brand}
        </Text>
      ) : null}
    </TouchableOpacity>
  );
}
