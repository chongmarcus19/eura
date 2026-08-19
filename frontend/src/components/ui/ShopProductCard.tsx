/**
 * ShopProductCard — one product pick, rendered identically wherever it appears.
 *
 * Eura surfaces the same card on two completely different surfaces: the voice strip that slides
 * up while she names her picks out loud (`live/ShopProductStrip`), and inline in a text-chat
 * bubble when the same search happens through the text door (`chat/MessageBubble`). The backend
 * already sends ONE payload to both (services/mart/card_contract.py), so the phone renders it
 * with one component — a second copy would drift on exactly the details that matter here: which
 * URLs are safe to open, which browser opens them, and what a missing image looks like.
 *
 * Sized by the caller. The voice strip is a bottom sheet with room for 140pt cards; a chat
 * bubble is ~280pt wide and fits two. That is a layout decision belonging to each surface — the
 * card itself only needs to know how wide it has been made.
 */

import React, { useCallback } from "react";
import { View, TouchableOpacity, Alert } from "react-native";
import { ImageIcon, ExternalLink } from "lucide-react-native";
import * as WebBrowser from "expo-web-browser";
import { AppText as Text } from "./AppText";
import { useTheme } from "../../theme/ThemeContext";
import { ProductImage } from "./ProductImage";
import type { ShopProduct } from "../../services/api/types";

export const SHOP_CARD_WIDTH = 140;

/**
 * The card's full height at a given width, image well included.
 *
 * EXPORTED BECAUSE A CONTAINER HAS TO KNOW IT. A horizontal ScrollView has no intrinsic
 * cross-axis size, so inside a parent whose height is unbounded — a FlatList row, which is what a
 * chat bubble is — it claims all the space there is and the row grows past the bottom of the
 * screen, burying the text input. (The voice strip escapes this only by accident of being an
 * absolutely-positioned sheet, where height is content-driven.) The fix is a definite height on
 * the container, and that number has to come from here: a second place that knows the card's
 * proportions is exactly the drift this shared component exists to prevent.
 *
 * The text block is: brand (11pt + 8 margin), title (up to two 13pt lines + 2 margin), and the
 * price row (13pt + 4 margin). Cards without a brand or with a one-line title are SHORTER than
 * this, which is why the container aligns to flex-start rather than stretching them.
 */
export function shopCardHeight(width: number = SHOP_CARD_WIDTH): number {
  const imageWell = Math.round(width * 1.25);
  const brandLine = 8 + 14;
  const titleLines = 2 + 2 * 18;
  const priceRow = 4 + 18;
  return imageWell + brandLine + titleLines + priceRow;
}

/**
 * `product_url` is third-party data — it comes off a retailer listing, not out of our own API. An
 * arbitrary scheme handed to the OS is a deeplink into whatever app claims it, so only ever open
 * plain web links.
 *
 * THE SINGLE DEFINITION. The press handler, the disabled state and the little link glyph all read
 * it, and so does every surface that renders a card — a second copy is a card that offers an
 * affordance it won't honour, or worse, one that opens something it shouldn't.
 */
export function isOpenableWebUrl(url: string): boolean {
  return /^https?:\/\//i.test(url.trim());
}

/**
 * Open a pick's retailer page.
 *
 * IN-APP browser, never `Linking.openURL`. Handing the URL to the OS foregrounds Safari, which
 * puts this app in `background` — and useHumeEVI's AppState handler calls `disconnect()` on
 * `background`, which is a full hang-up (isSessionActive -> false), not a suspend. So
 * `Linking.openURL` here would end the conversation the instant a user tapped a card, and take
 * the cards down with it (the sidecar disconnect clears shopProducts). SFSafariViewController
 * presents inside the app, so the call survives the detour.
 *
 * Deliberately WITHOUT MartScreen's `catch { Linking.openURL(url) }` fallback: on the Mart screen
 * there is no live call to protect, here there may be, and hanging up on her is a worse outcome
 * than an un-opened link. The text bubble keeps the same rule — a chat turn can sit alongside a
 * live session, and the user should not have to know which surface they tapped.
 */
export async function openProductUrl(product: { product_url: string }): Promise<void> {
  const url = product.product_url;
  if (!url || !isOpenableWebUrl(url)) return;
  try {
    await WebBrowser.openBrowserAsync(url);
  } catch (err) {
    // A dead retailer link is a bad card, not a bad session — she keeps talking.
    console.warn("[ShopProductCard] Could not open product URL:", err);
    Alert.alert("Couldn't open that", "The link for this one didn't work.");
  }
}

export interface ShopProductCardProps {
  product: ShopProduct;
  /** Card width in points. Height follows at 1.25x for the image well. */
  width?: number;
}

export function ShopProductCard({ product, width = SHOP_CARD_WIDTH }: ShopProductCardProps) {
  const { colors } = useTheme();
  const canOpen = isOpenableWebUrl(product.product_url || "");
  const onPress = useCallback(() => {
    void openProductUrl(product);
  }, [product]);

  return (
    <TouchableOpacity
      onPress={onPress}
      activeOpacity={0.7}
      disabled={!canOpen}
      style={{ width }}
      accessibilityRole="link"
      accessibilityLabel={
        `${product.title}${product.brand ? `, ${product.brand}` : ""}` +
        `${product.price ? `, ${product.price}` : ""}` +
        `${product.source ? `, at ${product.source}` : ""}`
      }
      accessibilityHint={canOpen ? "Opens the product page" : undefined}
    >
      <View
        style={{
          backgroundColor: colors.secondary,
          width,
          height: Math.round(width * 1.25),
          borderRadius: 16,
          overflow: "hidden",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {product.image_url ? (
          <ProductImage
            url={product.image_url}
            style={{ width: "100%", height: "100%" }}
            contentFit="contain"
          />
        ) : (
          <ImageIcon size={32} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
        )}
      </View>

      {product.brand ? (
        <Text
          style={{ color: colors.mutedForeground, fontSize: 11, marginTop: 8 }}
          numberOfLines={1}
        >
          {product.brand}
        </Text>
      ) : null}

      <Text
        style={{ color: colors.foreground, fontSize: 13, fontWeight: "500", marginTop: 2 }}
        numberOfLines={2}
      >
        {product.title}
      </Text>

      <View style={{ flexDirection: "row", alignItems: "center", gap: 6, marginTop: 4 }}>
        {product.price ? (
          <Text style={{ color: colors.foreground, fontSize: 13, fontWeight: "600" }}>
            {product.price}
          </Text>
        ) : null}
        {product.source ? (
          <Text style={{ color: colors.mutedForeground, fontSize: 11, flex: 1 }} numberOfLines={1}>
            {/* Secondhand is a feature for this user, not a caveat — same posture the narration
              takes when Eura says "this one's on Grailed". */}
            {product.source_type === "resale" ? `${product.source} · used` : product.source}
          </Text>
        ) : null}
        {canOpen ? <ExternalLink size={11} color={colors.mutedForeground} /> : null}
      </View>
    </TouchableOpacity>
  );
}
