/**
 * useEuraLocation — Eura's awareness of where the user is.
 *
 * Why location: weather is real-time factual data the LLM can't have. Eura uses
 * it silently to factor in temperature, precipitation and UV when she styles.
 * Without it, she's styling blind to conditions.
 *
 * WHAT THIS FILE IS NOW (audit F2, 2026-08-26):
 * A cache reader, and nothing else. The GPS half is gone — expo-location has
 * been removed from the project, along with the permission request that was
 * never wired to a call site. It shipped two boilerplate "Always" purpose
 * strings into the Info.plist for a permission the app never asked for, which
 * is exactly the kind of thing App Review reads as background tracking.
 *
 * The cache is deliberately left standing as the transport-supplied override.
 * The replacement shipped: the user picks a city in settings, and it is stored
 * server-side on users.weather_location as coordinates, resolved in
 * controller/ambient_context._resolve_location. That reaches BOTH transports
 * without either of them knowing, which is why nothing here had to change.
 *
 * NOTE for whoever builds that: the wire format is lat/lon on BOTH sides today.
 * readCachedLocation() returns {latitude, longitude}, useHumeEVI appends
 * &lat=&lon= to the CLM socket URL, useConversation sends "lat,lon" as
 * context.location, and hume.py parses "lat,lon" back out. A city string does
 * not slot into that — the format change has to land on the backend too.
 *
 * Until then this returns null, which every consumer already handles: useHumeEVI
 * simply builds its URL without the coords (board #775 — location permission
 * ships when weather coaching ships, not before).
 */

import AsyncStorage from "@react-native-async-storage/async-storage";

export interface EuraLocation {
  latitude: number;
  longitude: number;
  capturedAt: number; // Unix ms — for the 30-day freshness check
}

const STORAGE_KEY_LOCATION = "eura_location";
const REFRESH_INTERVAL_MS = 30 * 24 * 60 * 60 * 1000; // 30 days

/**
 * Imperative one-shot read of the cached location. Pure AsyncStorage — NEVER
 * prompts and never fetches coords. Returns null when there is no fresh fix
 * (absent, or stale beyond the refresh interval).
 *
 * Callers fire before any component state would have hydrated (voice connect,
 * conversation start), which is why this is a bare async function and not a
 * hook.
 */
export async function readCachedLocation(): Promise<EuraLocation | null> {
  try {
    const raw = await AsyncStorage.getItem(STORAGE_KEY_LOCATION);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as EuraLocation;
    if (Date.now() - parsed.capturedAt > REFRESH_INTERVAL_MS) {
      return null; // stale — treat as absent
    }
    return parsed;
  } catch {
    return null;
  }
}
