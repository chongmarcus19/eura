/**
 * ProductImage — remote retailer image with a backend-proxy fallback.
 *
 * Lifted verbatim out of MartScreen (where it was a private `MartImage`) so the Live screen's
 * shop cards get the same behavior.
 *
 * WHY THE BREAKER COUNTS INSTEAD OF LATCHING
 * ------------------------------------------
 * This used to be one module-level boolean flipped by the FIRST `onError` anywhere in the app:
 * a single dead retailer image disabled the proxy for every card on every surface for five
 * minutes. That is the "images work sometimes" signature — the failure had nothing to do with the
 * images that went blank, and nothing about the affected card explained it.
 *
 * A dead image and a dead proxy look identical from inside one <Image>: both are just onError. The
 * difference is CORRELATION — a broken proxy fails every URL, a broken image fails only its own.
 * So the breaker counts CONSECUTIVE failures across DISTINCT urls and trips only at three, and any
 * single success resets the count. Scattered bad images can never trip it; a real proxy outage
 * trips on the third card and is still discovered once for the whole app, which is what the
 * module-level state was for.
 *
 * The per-URL set is what makes "distinct" real: three retries of one broken image are one
 * failure, not three.
 */

import React, { useState } from "react";
import { Image, type ImageLoadEventData } from "expo-image";
import { StyleSheet, View } from "react-native";
import { Image as ImageIcon } from "lucide-react-native";
import { getAccessToken } from "../../services/api";
import { API_BASE_URL } from "../../services/api/config";
import { useTheme } from "../../theme/ThemeContext";
import { martService, type ProductImageFit } from "../../services/api/mart.service";

/** Consecutive distinct-URL proxy failures before we stop trusting the proxy at all. */
const PROXY_FAILURE_THRESHOLD = 3;
const PROXY_COOLDOWN_MS = 5 * 60 * 1000; // Re-try proxy after 5 minutes

let proxyDisabledAt = 0;
let consecutiveFailures = 0;
const failedUrls = new Set<string>();
const sourceAspectRatios = new Map<string, number>();
const imageFitClassifications = new Map<string, ProductImageFit>();

/** Preserve the whole product when `cover` would discard more than 18% of either axis. */
export function productImageFit(
  sourceAspectRatio: number,
  containerAspectRatio: number,
): "cover" | "contain" {
  if (sourceAspectRatio <= 0 || containerAspectRatio <= 0) return "cover";
  const visibleFraction =
    sourceAspectRatio > containerAspectRatio
      ? containerAspectRatio / sourceAspectRatio
      : sourceAspectRatio / containerAspectRatio;
  return visibleFraction < 0.82 ? "contain" : "cover";
}

function isProxyAvailable(): boolean {
  if (consecutiveFailures < PROXY_FAILURE_THRESHOLD) return true;
  if (Date.now() - proxyDisabledAt > PROXY_COOLDOWN_MS) {
    consecutiveFailures = 0;
    failedUrls.clear();
    return true;
  }
  return false;
}

/** One image failed through the proxy. Trips the breaker only on the third DISTINCT url. */
function noteProxyFailure(url: string): void {
  if (failedUrls.has(url)) return; // a retry of the same image is not new evidence
  failedUrls.add(url);
  consecutiveFailures += 1;
  if (consecutiveFailures >= PROXY_FAILURE_THRESHOLD) proxyDisabledAt = Date.now();
}

/** One image loaded through the proxy — so the proxy is fine, whatever happened before. */
function noteProxySuccess(): void {
  consecutiveFailures = 0;
  failedUrls.clear();
}

/** Image component that tries backend proxy first, falls back to raw URL, then to a placeholder. */
export function ProductImage({
  url,
  style,
  onLoad,
  contentFit = "cover",
  adaptiveContainerAspectRatio,
  smartBackgroundFit = false,
  ...rest
}: {
  url: string;
  style?: any;
  onLoad?: (event: ImageLoadEventData) => void;
  contentFit?: React.ComponentProps<typeof Image>["contentFit"];
  adaptiveContainerAspectRatio?: number;
  smartBackgroundFit?: boolean;
  [key: string]: any;
}) {
  const { colors } = useTheme();
  const [useProxy, setUseProxy] = useState(isProxyAvailable);
  // THE TERMINAL STATE. Previously a raw-URL failure had nowhere to go and the card kept the
  // blurhash placeholder forever, which reads as "still loading" rather than "no image" — the
  // user waits for something that is never coming. ShopProductCard already renders this exact
  // icon for a product with no `image_url`; a product whose image will not load should look the
  // same, because to the person holding the phone it IS the same.
  //
  // KEYED ON THE URL, NOT A BOOLEAN. These cards live in horizontal ScrollViews and React reuses
  // the component instance when the strip re-renders with different picks — a boolean would
  // survive that and show the "no image" icon over a perfectly good image from the next search.
  // Comparing against the current url makes the reset automatic and stateless.
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const [measuredSource, setMeasuredSource] = useState<{ url: string; aspectRatio: number } | null>(
    () => {
      const cached = sourceAspectRatios.get(url);
      return cached ? { url, aspectRatio: cached } : null;
    },
  );
  const [classifiedFit, setClassifiedFit] = useState<{ url: string; fit: ProductImageFit } | null>(
    () => {
      const cached = imageFitClassifications.get(url);
      return cached ? { url, fit: cached } : null;
    },
  );
  const failed = failedUrl === url;
  const token = getAccessToken();
  // Only use proxy if token is available — avoids sending Bearer null
  const canProxy = useProxy && token != null;
  const src = canProxy ? `${API_BASE_URL}/mart/image-proxy?url=${encodeURIComponent(url)}` : url;
  const sourceAspectRatio =
    measuredSource?.url === url ? measuredSource.aspectRatio : sourceAspectRatios.get(url);
  const contentClassification =
    classifiedFit?.url === url ? classifiedFit.fit : imageFitClassifications.get(url);
  const awaitingClassification = Boolean(smartBackgroundFit && canProxy && !contentClassification);
  const resolvedContentFit =
    smartBackgroundFit && contentClassification !== "studio"
      ? "cover"
      : adaptiveContainerAspectRatio && sourceAspectRatio
        ? productImageFit(sourceAspectRatio, adaptiveContainerAspectRatio)
        : contentFit;
  const useEdgeExtension = Boolean(
    adaptiveContainerAspectRatio && resolvedContentFit === "contain",
  );

  if (failed) {
    return (
      <ImageIcon
        size={32}
        color={colors.mutedForeground}
        style={{ opacity: 0.3, alignSelf: "center" }}
      />
    );
  }

  const image = (
    <Image
      source={{
        uri: src,
        headers: canProxy ? { Authorization: `Bearer ${token}` } : undefined,
      }}
      style={[style, awaitingClassification && { opacity: 0 }]}
      contentFit={resolvedContentFit}
      cachePolicy="memory-disk"
      recyclingKey={url}
      transition={200}
      placeholder={{ blurhash: "L6PZfSi_.AyE_3t7t7R**0o#DgR4" }}
      onLoad={(event) => {
        if (canProxy) noteProxySuccess();
        const { width, height } = event.source;
        if (adaptiveContainerAspectRatio && width > 0 && height > 0) {
          const aspectRatio = width / height;
          sourceAspectRatios.set(url, aspectRatio);
          setMeasuredSource((previous) =>
            previous?.url === url && previous.aspectRatio === aspectRatio
              ? previous
              : { url, aspectRatio },
          );
        }
        if (smartBackgroundFit && canProxy && !imageFitClassifications.has(url)) {
          void martService
            .getProductImageFit(url)
            .then((fit) => {
              // Unknown usually means a transient backend/cache/network miss, not
              // an enduring property of the image. Retry it on a future mount.
              if (fit !== "unknown") imageFitClassifications.set(url, fit);
              setClassifiedFit({ url, fit });
            })
            .catch(() => {
              // Resolve the pending visual state even when an older backend build does
              // not expose classification yet. The aspect-ratio fallback remains safe.
              setClassifiedFit({ url, fit: "unknown" });
            });
        }
        onLoad?.(event);
      }}
      onError={() => {
        if (canProxy) {
          noteProxyFailure(url);
          setUseProxy(false); // this card retries direct, regardless of the breaker
          return;
        }
        setFailedUrl(url); // direct failed too — nothing left to try
      }}
      {...rest}
    />
  );

  if (!useEdgeExtension) return image;

  return (
    <View style={[style, { overflow: "hidden", backgroundColor: "#FFFFFF" }]}>
      <Image
        source={{
          uri: src,
          headers: canProxy ? { Authorization: `Bearer ${token}` } : undefined,
        }}
        style={[StyleSheet.absoluteFillObject, { opacity: 0.2 }]}
        contentFit="cover"
        blurRadius={32}
        cachePolicy="memory-disk"
        recyclingKey={`${url}:edge`}
      />
      <View
        pointerEvents="none"
        style={[StyleSheet.absoluteFillObject, { backgroundColor: "rgba(255,255,255,0.68)" }]}
      />
      {React.cloneElement(image, { style: StyleSheet.absoluteFillObject })}
    </View>
  );
}
