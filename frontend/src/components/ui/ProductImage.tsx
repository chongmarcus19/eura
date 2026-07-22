/**
 * ProductImage — remote retailer image with a backend-proxy fallback.
 *
 * Lifted verbatim out of MartScreen (where it was a private `MartImage`) so the Live screen's
 * shop cards get the same behavior. The proxy cooldown is module-level ON PURPOSE: it is one
 * shared circuit breaker across every surface, so a proxy outage is discovered once rather than
 * once per screen.
 */

import React, { useState } from "react";
import { Image } from "expo-image";
import { getAccessToken } from "../../services/api";
import { API_BASE_URL } from "../../services/api/config";

/** Module-level proxy state: disabled on first failure, re-enabled after cooldown. */
let proxyAvailable = true;
let proxyDisabledAt = 0;
const PROXY_COOLDOWN_MS = 5 * 60 * 1000; // Re-try proxy after 5 minutes

function isProxyAvailable(): boolean {
  if (proxyAvailable) return true;
  if (Date.now() - proxyDisabledAt > PROXY_COOLDOWN_MS) {
    proxyAvailable = true;
    return true;
  }
  return false;
}

/** Image component that tries backend proxy first, falls back to raw URL on error. */
export function ProductImage({
  url,
  style,
  ...rest
}: {
  url: string;
  style?: any;
  [key: string]: any;
}) {
  const [useProxy, setUseProxy] = useState(isProxyAvailable);
  const token = getAccessToken();
  // Only use proxy if token is available — avoids sending Bearer null
  const canProxy = useProxy && token != null;
  const src = canProxy ? `${API_BASE_URL}/mart/image-proxy?url=${encodeURIComponent(url)}` : url;

  return (
    <Image
      source={{
        uri: src,
        headers: canProxy ? { Authorization: `Bearer ${token}` } : undefined,
      }}
      style={style}
      contentFit="cover"
      cachePolicy="memory-disk"
      recyclingKey={url}
      transition={200}
      placeholder={{ blurhash: "L6PZfSi_.AyE_3t7t7R**0o#DgR4" }}
      onError={() => {
        if (useProxy) {
          proxyAvailable = false;
          proxyDisabledAt = Date.now();
          setUseProxy(false);
        }
      }}
      {...rest}
    />
  );
}
