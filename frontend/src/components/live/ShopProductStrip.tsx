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
 */

import React, { useCallback } from "react";
import { View, TouchableOpacity, ScrollView, Alert } from "react-native";
import Animated, { SlideInDown, SlideOutDown } from "react-native-reanimated";
import { X, ImageIcon, ExternalLink } from "lucide-react-native";
import * as WebBrowser from "expo-web-browser";
import { useTheme } from "../../theme/ThemeContext";
import { ProductImage } from "../ui/ProductImage";
import type { ShopProduct } from "../../hooks/useEuraSidecar";

const CARD_WIDTH = 140;

/**
 * `product_url` is third-party data — it comes off a SerpAPI result, not out of our own API. An
 * arbitrary scheme handed to the OS is a deeplink into whatever app claims it, so only ever open
 * plain web links.
 */
function isOpenableWebUrl(url: string): boolean {
  return /^https?:\/\//i.test(url.trim());
}

export interface ShopProductStripProps {
  products: ShopProduct[] | null;
  onDismiss: () => void;
}

export function ShopProductStrip({ products, onDismiss }: ShopProductStripProps) {
  const { colors } = useTheme();

  const openProduct = useCallback(async (product: ShopProduct) => {
    const url = product.product_url;
    if (!url || !isOpenableWebUrl(url)) return;
    try {
      // IN-APP browser, never `Linking.openURL`. Handing the URL to the OS foregrounds Safari,
      // which puts this app in `background` — and useHumeEVI's AppState handler calls
      // `disconnect()` on `background`, which is a full hang-up (isSessionActive -> false), not a
      // suspend. So `Linking.openURL` here would end the conversation the instant a user tapped a
      // card, and take the cards down with it (the sidecar disconnect clears shopProducts).
      // SFSafariViewController presents inside the app, so the call survives the detour.
      //
      // Deliberately WITHOUT MartScreen's `catch { Linking.openURL(url) }` fallback: on the Mart
      // screen there is no live call to protect, here there is, and hanging up on her is a worse
      // outcome than an un-opened link.
      await WebBrowser.openBrowserAsync(url);
    } catch (err) {
      // A dead retailer link is a bad card, not a bad session — she keeps talking.
      console.warn("[ShopProductStrip] Could not open product URL:", err);
      Alert.alert("Couldn't open that", "The link for this one didn't work.");
    }
  }, []);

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
        {products.map((product, index) => {
          // One source of truth for "is this card tappable" — the press handler, the disabled
          // state and the little link glyph must all agree, or a card offers an affordance it
          // won't honour.
          const canOpen = isOpenableWebUrl(product.product_url || "");
          return (
            <TouchableOpacity
              // Products carry no id from the engine; the retailer URL is the stable identity,
              // and the index keeps the key unique if two picks share one listing.
              key={`${product.product_url || product.title}-${index}`}
              onPress={() => openProduct(product)}
              activeOpacity={0.7}
              disabled={!canOpen}
              style={{ width: CARD_WIDTH }}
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
                  width: CARD_WIDTH,
                  height: CARD_WIDTH * 1.25,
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
                  <Text
                    style={{ color: colors.mutedForeground, fontSize: 11, flex: 1 }}
                    numberOfLines={1}
                  >
                    {/* Secondhand is a feature for this user, not a caveat — same posture the
                      narration takes when Eura says "this one's on Grailed". */}
                    {product.source_type === "resale" ? `${product.source} · used` : product.source}
                  </Text>
                ) : null}
                {canOpen ? <ExternalLink size={11} color={colors.mutedForeground} /> : null}
              </View>
            </TouchableOpacity>
          );
        })}
      </ScrollView>
    </Animated.View>
  );
}
