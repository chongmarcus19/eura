import React, { useEffect, useMemo, useRef, useState } from "react";
import { FlatList, NativeScrollEvent, NativeSyntheticEvent, View } from "react-native";

import { useTheme } from "../../theme/ThemeContext";
import { ProductImage } from "../ui/ProductImage";

function galleryImages(primary: string, alternates?: string[]): string[] {
  const images: string[] = [];
  for (const candidate of [primary, ...(alternates ?? [])]) {
    const url = candidate?.trim();
    if (url && !images.includes(url)) images.push(url);
  }
  return images;
}

export function ProductImageCarousel({
  primary,
  images: alternateImages,
}: {
  primary: string;
  images?: string[];
}) {
  const { colors } = useTheme();
  const images = useMemo(() => galleryImages(primary, alternateImages), [alternateImages, primary]);
  const listRef = useRef<FlatList<string>>(null);
  const [layout, setLayout] = useState({ width: 0, height: 0 });
  const [activeIndex, setActiveIndex] = useState(0);
  const { width, height } = layout;
  const containerAspectRatio = width > 0 && height > 0 ? width / height : undefined;

  useEffect(() => {
    setActiveIndex(0);
    listRef.current?.scrollToOffset({ offset: 0, animated: false });
  }, [primary]);

  const handleScrollEnd = (event: NativeSyntheticEvent<NativeScrollEvent>) => {
    if (!width) return;
    setActiveIndex(
      Math.min(
        images.length - 1,
        Math.max(0, Math.round(event.nativeEvent.contentOffset.x / width)),
      ),
    );
  };

  return (
    <View
      style={{ width: "100%", height: "100%" }}
      onLayout={(event) => {
        const next = event.nativeEvent.layout;
        setLayout({ width: next.width, height: next.height });
      }}
    >
      {images.length === 1 ? (
        <ProductImage
          url={images[0]}
          style={{ width: "100%", height: "100%" }}
          adaptiveContainerAspectRatio={containerAspectRatio ?? 1}
          accessibilityLabel="Product image"
        />
      ) : width > 0 ? (
        <FlatList
          ref={listRef}
          data={images}
          horizontal
          pagingEnabled
          bounces={false}
          showsHorizontalScrollIndicator={false}
          keyExtractor={(url) => url}
          onMomentumScrollEnd={handleScrollEnd}
          getItemLayout={(_, index) => ({ length: width, offset: width * index, index })}
          renderItem={({ item, index }) => (
            <View style={{ width, height: "100%", alignItems: "center", justifyContent: "center" }}>
              <ProductImage
                url={item}
                style={{ width, height: "100%" }}
                adaptiveContainerAspectRatio={containerAspectRatio}
                accessibilityLabel={`Product image ${index + 1} of ${images.length}`}
              />
            </View>
          )}
        />
      ) : null}

      {images.length > 1 && (
        <View
          pointerEvents="none"
          className="absolute bottom-3 left-0 right-0 flex-row justify-center gap-1.5"
          accessibilityElementsHidden
          importantForAccessibility="no-hide-descendants"
        >
          {images.map((url, index) => (
            <View
              key={url}
              style={{
                width: index === activeIndex ? 16 : 6,
                height: 6,
                borderRadius: 3,
                backgroundColor: index === activeIndex ? colors.primary : "rgba(255,255,255,0.72)",
              }}
            />
          ))}
        </View>
      )}
    </View>
  );
}
