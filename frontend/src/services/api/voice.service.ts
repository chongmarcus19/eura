/**
 * Voice transport credentials — audit S5.
 *
 * The EVI socket used to be opened with the raw Hume account key, read from
 * EXPO_PUBLIC_HUME_API_KEY. EXPO_PUBLIC_* values are inlined into the JS bundle
 * at build time, so the key was extractable from any installed .ipa and was
 * additionally sent as a URL query parameter. A TestFlight build is a
 * distributed binary — the moment it reaches testers, the account key is out,
 * and rotating it means shipping a new build.
 *
 * The backend now mints a 30-minute token instead (services/hume/access_token.py).
 *
 * WHY THIS CACHES. The token is fetched BEFORE the socket can open, which puts
 * an HTTP round-trip in front of voice connect — the most latency-sensitive path
 * in the product. So we hold it in memory and only re-fetch inside the refresh
 * margin. The backend caches too; this layer exists to avoid the network hop at
 * all, not just the mint.
 */

import { http } from "./client";

interface HumeTokenResponse {
  access_token: string;
  expires_in: number;
}

/**
 * Re-fetch this far ahead of expiry. Comfortably larger than a socket handshake,
 * so a token handed out here does not die mid-connect.
 */
const REFRESH_MARGIN_MS = 60_000;

let cachedToken: string | null = null;
let cachedExpiresAt = 0;

/**
 * Set when a socket was rejected. Clearing our own cache is not enough — the
 * BACKEND caches too, so without this the next fetch would be handed the same
 * dead token straight back out of its process cache.
 */
let mustForceRefresh = false;

/**
 * Fetch (or reuse) a Hume EVI access token.
 *
 * @param forceRefresh Skip the cache and ask the backend to mint a new one. Pass
 *   this after Hume rejects a socket — that is the one case where the cached
 *   expiry is provably wrong (revoked credentials, clock skew, a backend
 *   restart with a token we never saw).
 */
export async function getHumeAccessToken(forceRefresh = false): Promise<string> {
  const force = forceRefresh || mustForceRefresh;

  if (!force && cachedToken && Date.now() < cachedExpiresAt - REFRESH_MARGIN_MS) {
    return cachedToken;
  }

  const result = await http.get<HumeTokenResponse>(
    "/voice/hume-token",
    force ? { force_refresh: true } : undefined,
  );

  if (!result?.access_token) {
    throw new Error("Voice service returned no access token");
  }

  cachedToken = result.access_token;
  cachedExpiresAt = Date.now() + (result.expires_in ?? 0) * 1000;
  mustForceRefresh = false;
  return cachedToken;
}

/**
 * Mark the current token as untrustworthy after a socket was rejected.
 *
 * Deliberately does NOT reconnect. useHumeEVI ends the call when a socket drops
 * rather than auto-resuming (Hume would just drop it again 120s later), so this
 * only makes sure the user's next tap mints a fresh token instead of retrying
 * the dead one.
 */
export function invalidateHumeAccessToken(): void {
  cachedToken = null;
  cachedExpiresAt = 0;
  mustForceRefresh = true;
}

/** Drop the cached token — on logout, so the next user does not inherit it. */
export function clearHumeAccessToken(): void {
  cachedToken = null;
  cachedExpiresAt = 0;
  mustForceRefresh = false;
}
