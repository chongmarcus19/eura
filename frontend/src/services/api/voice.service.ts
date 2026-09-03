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

import AsyncStorage from "@react-native-async-storage/async-storage";
import { http } from "./client";
import { ONBOARDING_KEYS } from "./config";

interface HumeTokenResponse {
  access_token: string;
  expires_in: number;
  voice_ticket?: string;
  voice_ticket_expires_in?: number;
}

/**
 * Re-fetch this far ahead of expiry. Comfortably larger than a socket handshake,
 * so a token handed out here does not die mid-connect.
 */
const REFRESH_MARGIN_MS = 60_000;

let cachedToken: string | null = null;
let cachedExpiresAt = 0;
let tokenPromise: Promise<string> | null = null;

let cachedVoiceTicket: string | null = null;

const LAST_VOICE_USED_KEY = "eura_last_voice_used_at";
const PREPARE_LOOKBACK_MS = 7 * 24 * 60 * 60 * 1000;

interface VoicePrepareResponse {
  outcome: "started" | "joined" | "cached";
  expires_in: number;
  instance_id: string;
}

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

  if (!force && tokenPromise) return tokenPromise;

  const fetchToken = async (): Promise<string> => {
    const result = await http.get<HumeTokenResponse>(
      "/voice/hume-token",
      force ? { force_refresh: true } : undefined,
    );

    if (!result?.access_token) {
      throw new Error("Voice service returned no access token");
    }

    cachedToken = result.access_token;
    cachedExpiresAt = Date.now() + (result.expires_in ?? 0) * 1000;
    cachedVoiceTicket = result.voice_ticket ?? null;
    mustForceRefresh = false;
    return cachedToken;
  };

  const pending = fetchToken();
  if (!force) tokenPromise = pending;
  try {
    return await pending;
  } finally {
    if (tokenPromise === pending) tokenPromise = null;
  }
}

export async function prepareVoice(): Promise<VoicePrepareResponse> {
  return http.post<VoicePrepareResponse>("/voice/prepare", undefined, true, false);
}

export function logVoiceFunnel(event: string, fields: Record<string, unknown> = {}): void {
  const payload = { event, occurred_at_ms: Date.now(), fields };
  console.log(`[VOICE_FUNNEL] ${JSON.stringify(payload)}`);
  // Production builds strip console.log. Persist the same privacy-safe event on the backend so
  // audible cutoffs can be reconstructed without attaching Xcode to a user's phone.
  http.post("/tracking/voice/event", payload, true, false).catch(() => {});
}

export async function markVoiceSessionUsed(): Promise<void> {
  try {
    await AsyncStorage.setItem(LAST_VOICE_USED_KEY, String(Date.now()));
  } catch {
    // Preparation policy is an optimization, never a session dependency.
  }
}

async function shouldPrepareVoice(): Promise<boolean> {
  try {
    if ((await AsyncStorage.getItem(ONBOARDING_KEYS.BEATS_PENDING)) === "true") return false;
  } catch {
    return false;
  }
  // Defaults to app_open: preparation is what removes the per-user cold cost from
  // the first turn, and it opens no Hume session and no microphone.
  const policy = process.env.EXPO_PUBLIC_VOICE_PREPARE_POLICY ?? "app_open";
  if (policy === "app_open") return true;
  if (policy !== "recent_voice") return false;
  try {
    const raw = await AsyncStorage.getItem(LAST_VOICE_USED_KEY);
    const last = raw ? Number(raw) : 0;
    return Number.isFinite(last) && Date.now() - last <= PREPARE_LOOKBACK_MS;
  } catch {
    return false;
  }
}

export async function prefetchVoiceStartup(): Promise<void> {
  const started = Date.now();
  logVoiceFunnel("app_open");
  const prepare = await shouldPrepareVoice();
  const work: Promise<unknown>[] = [getHumeAccessToken()];
  if (prepare) work.push(prepareVoice());
  const results = await Promise.allSettled(work);
  logVoiceFunnel("startup_prefetch_complete", {
    prepare,
    tokenOutcome: results[0]?.status,
    prepareOutcome: prepare ? results[1]?.status : "not_eligible",
    latencyMs: Date.now() - started,
  });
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
  cachedVoiceTicket = null;
  mustForceRefresh = true;
}

/** Drop the cached token — on logout, so the next user does not inherit it. */
export function clearHumeAccessToken(): void {
  cachedToken = null;
  cachedExpiresAt = 0;
  cachedVoiceTicket = null;
  mustForceRefresh = false;
  tokenPromise = null;
}

/** The voice ticket from the last /voice/hume-token fetch, or null. */
export function getVoiceTicket(): string | null {
  return cachedVoiceTicket;
}
