/**
 * ReferenceCard — a picture of the piece Eura just named.
 *
 * When she says "a camp collar shirt would work here", a user who has never seen one cannot act
 * on the advice. This answers that, and nothing else: the image itself. No caption, price, brand,
 * link, "shop" button, or strip of alternatives to choose between. It is a comprehension aid,
 * not a storefront — which is exactly why it is a separate component from
 * `ShopProductCard` rather than a `variant` prop on it. A shared component with a flag would
 * drift back toward the storefront one field at a time.
 *
 * Tapping enlarges the image in an in-app modal. It never opens a product page: handing a URL
 * to the OS backgrounds Eura and useHumeEVI treats that as a full hang-up. The preview keeps
 * the user inside the live session and gives the image room without turning it into an offer.
 */

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Modal, Pressable, View, useWindowDimensions } from "react-native";
import type { ImageLoadEventData } from "expo-image";
import { ImageIcon, X } from "lucide-react-native";
import Animated, {
  Easing,
  Extrapolation,
  cancelAnimation,
  interpolate,
  runOnJS,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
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
 * The image well is SQUARE here (the shop card's is 1.25x), with no text rows below it.
 * So the number cannot be borrowed from `shopCardHeight`; it has to come from here.
 */
export function referenceCardHeight(width: number = REFERENCE_CARD_WIDTH): number {
  return width;
}

export interface ReferenceCardProps {
  card: ReferenceCardData;
  /** Card width in points. The image well is square — this is a reference, not a lookbook. */
  width?: number;
}

export function ReferenceCard({ card, width = REFERENCE_CARD_WIDTH }: ReferenceCardProps) {
  const { colors } = useTheme();
  const { width: screenWidth, height: screenHeight } = useWindowDimensions();
  const [isPreviewOpen, setIsPreviewOpen] = useState(false);
  const [imageAspectRatio, setImageAspectRatio] = useState(1);
  const isClosingRef = useRef(false);
  const transition = useSharedValue(0);
  const maxPreviewWidth = Math.min(screenWidth - 32, 520);
  const maxPreviewHeight = Math.min(screenHeight * 0.72, 680);
  const previewWidth = Math.min(maxPreviewWidth, maxPreviewHeight * imageAspectRatio);
  const previewHeight = previewWidth / imageAspectRatio;

  const handleImageLoad = useCallback((event: ImageLoadEventData) => {
    const { width: sourceWidth, height: sourceHeight } = event.source;
    if (sourceWidth > 0 && sourceHeight > 0) {
      setImageAspectRatio(sourceWidth / sourceHeight);
    }
  }, []);

  const backdropStyle = useAnimatedStyle(() => ({
    opacity: interpolate(transition.value, [0, 1], [0, 1], Extrapolation.CLAMP),
  }));

  const previewStyle = useAnimatedStyle(() => ({
    opacity: interpolate(transition.value, [0, 0.3, 1], [0, 0.86, 1], Extrapolation.CLAMP),
    transform: [
      { scale: interpolate(transition.value, [0, 1], [0.78, 1], Extrapolation.CLAMP) },
      { translateY: interpolate(transition.value, [0, 1], [20, 0], Extrapolation.CLAMP) },
    ],
  }));

  const finishClose = useCallback(() => {
    isClosingRef.current = false;
    setIsPreviewOpen(false);
  }, []);

  const openPreview = useCallback(() => {
    if (!card.image_url) return;
    isClosingRef.current = false;
    transition.value = 0;
    setIsPreviewOpen(true);
    transition.value = withTiming(1, {
      duration: 320,
      easing: Easing.bezier(0.2, 0.8, 0.2, 1),
    });
  }, [card.image_url, transition]);

  const closePreview = useCallback(() => {
    if (!isPreviewOpen || isClosingRef.current) return;
    isClosingRef.current = true;
    transition.value = withTiming(
      0,
      {
        duration: 240,
        easing: Easing.bezier(0.4, 0, 0.6, 1),
      },
      (finished) => {
        if (finished) runOnJS(finishClose)();
      },
    );
  }, [finishClose, isPreviewOpen, transition]);

  useEffect(
    () => () => {
      cancelAnimation(transition);
    },
    [transition],
  );

  return (
    <>
      <Pressable
        style={{ width }}
        onPress={openPreview}
        disabled={!card.image_url}
        accessibilityRole={card.image_url ? "button" : "image"}
        accessibilityLabel={
          card.image_url ? `Enlarge example: ${card.item_name}` : `Example: ${card.item_name}`
        }
        accessibilityHint={card.image_url ? "Opens a larger image preview" : undefined}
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
              onLoad={handleImageLoad}
            />
          ) : (
            <ImageIcon size={28} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
          )}
        </View>
      </Pressable>

      <Modal
        visible={isPreviewOpen}
        transparent
        animationType="none"
        presentationStyle="overFullScreen"
        statusBarTranslucent
        onRequestClose={closePreview}
      >
        <Pressable
          style={{
            flex: 1,
            alignItems: "center",
            justifyContent: "center",
            padding: 16,
          }}
          onPress={closePreview}
          accessibilityLabel="Close image preview"
        >
          <Animated.View
            pointerEvents="none"
            style={[
              {
                position: "absolute",
                inset: 0,
                backgroundColor: "rgba(0,0,0,0.72)",
              },
              backdropStyle,
            ]}
          />
          <Animated.View
            style={[
              {
                width: previewWidth,
                height: previewHeight,
              },
              previewStyle,
            ]}
          >
            <Pressable
              style={{
                flex: 1,
                borderRadius: 22,
                overflow: "hidden",
                backgroundColor: colors.card,
              }}
              onPress={(event) => event.stopPropagation()}
              accessibilityViewIsModal
            >
              {card.image_url && (
                <ProductImage
                  url={card.image_url}
                  style={{ width: "100%", height: "100%" }}
                  contentFit="contain"
                  onLoad={handleImageLoad}
                />
              )}
              <Pressable
                onPress={closePreview}
                style={{
                  position: "absolute",
                  top: 12,
                  right: 12,
                  width: 40,
                  height: 40,
                  borderRadius: 20,
                  alignItems: "center",
                  justifyContent: "center",
                  backgroundColor: colors.card,
                  borderWidth: 1,
                  borderColor: colors.border,
                }}
                hitSlop={8}
                accessibilityRole="button"
                accessibilityLabel="Close image preview"
              >
                <X size={20} color={colors.foreground} />
              </Pressable>
            </Pressable>
          </Animated.View>
        </Pressable>
      </Modal>
    </>
  );
}
