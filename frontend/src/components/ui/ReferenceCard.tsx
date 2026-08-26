/**
 * ReferenceCard — a picture of the piece Eura just named.
 *
 * When she says "a camp collar shirt would work here", a user who has never seen one cannot act
 * on the advice. This answers that, and nothing else: image and the words she used. No price, no
 * brand, no link, no "shop" button, no strip of alternatives to choose between. It is a
 * comprehension aid, not a storefront — which is exactly why it is a separate component from
 * `ShopProductCard` rather than a `variant` prop on it. A shared component with a flag would
 * drift back toward the storefront one field at a time.
 *
 * IT IS INERT, DELIBERATELY (2026-08-26). It used to be tappable, and the tap opened the
 * product page — which is what made a picture an offer. The backend no longer sends
 * `product_url` or `brand` at all, so there is nothing left to open and nothing left to
 * mismatch. The `openProductUrl` / `isOpenableWebUrl` import went with it: relying on the
 * component degrading quietly when the URL is empty would leave an affordance that does
 * nothing, and would leave the door open for the field to come back. A card that is not a
 * TouchableOpacity cannot be tapped by accident.
 *
 * (The rule that made the tap dangerous is worth keeping on the record even though the tap is
 * gone: handing a URL to the OS foregrounds Safari, which backgrounds this app, and
 * useHumeEVI's AppState handler treats `background` as a full hang-up. Tapping a card ENDED
 * THE CALL. `ShopProductCard` still owns that rule, and is still the only place it lives.)
 */

import React from "react";
import { View } from "react-native";
import { ImageIcon } from "lucide-react-native";
import { AppText as Text } from "./AppText";
import { useTheme } from "../../theme/ThemeContext";
import { ProductImage } from "./ProductImage";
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
 * card is image and name and nothing else, which is the whole point of it being a separate
 * component. So the number cannot be borrowed from `shopCardHeight`; it has to come from here.
 *
 * Text block: label only (up to two 12pt lines + 6 margin). The 15pt brand line this used to
 * reserve went with the brand field — leaving it would have left a visible gap under every
 * card and pushed every bubble 15pt taller than its content.
 */
export function referenceCardHeight(width: number = REFERENCE_CARD_WIDTH): number {
  const imageWell = width; // square
  const titleLines = 6 + 2 * 17;
  return imageWell + titleLines;
}

export interface ReferenceCardProps {
  card: ReferenceCardData;
  /** Card width in points. The image well is square — this is a reference, not a lookbook. */
  width?: number;
}

export function ReferenceCard({ card, width = REFERENCE_CARD_WIDTH }: ReferenceCardProps) {
  const { colors } = useTheme();

  return (
    <View
      style={{ width }}
      accessibilityRole="image"
      // Named as an example rather than as a product, so a screen reader hears what the card
      // MEANS. It is the same distinction the visual treatment makes.
      accessibilityLabel={`Example: ${card.item_name}`}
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
    </View>
  );
}
