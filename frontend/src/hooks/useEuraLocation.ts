/**
 * useEuraLocation — manages Eura's awareness of the user's location.
 *
 * Why location: weather is real-time factual data the LLM can't have.
 * Eura uses it silently to factor in temperature, precipitation, UV when
 * generating outfits. Without it, she's styling blind to conditions.
 *
 * iOS permission reality:
 *   - System prompt only fires ONCE per app install. After user decides,
 *     we can only deep-link to Settings — NOT re-prompt.
 *   - Uses `requestForegroundPermissionsAsync` (not background). Less
 *     scary prompt. We only need location during active sessions.
 *
 * Cadence (see project_location_permission_flow memory):
 *   - If granted: silently refresh cached coords every ~30 days.
 *   - If denied: Eura may soft-mention value max once per ~30 days in
 *     conversation. Never re-prompt via system alert.
 *
 * expo-location is required lazily to avoid crashing if the native
 * module isn't initialized yet (SDK 55 bridgeless pattern, same as
 * useBridgeTTS).
 */

import { useCallback, useEffect, useState } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";

export type PermissionStatus = "unknown" | "granted" | "denied" | "undetermined";

export interface EuraLocation {
  latitude: number;
  longitude: number;
  capturedAt: number; // Unix ms — for 30-day refresh check
}

const STORAGE_KEY_LOCATION = "eura_location";
const STORAGE_KEY_PERMISSION = "eura_location_permission";
const REFRESH_INTERVAL_MS = 30 * 24 * 60 * 60 * 1000; // 30 days

/**
 * Load cached location from AsyncStorage. Returns null if none stored
 * or if the cache is older than the refresh interval.
 */
async function loadCachedLocation(): Promise<EuraLocation | null> {
  try {
    const raw = await AsyncStorage.getItem(STORAGE_KEY_LOCATION);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as EuraLocation;
    if (Date.now() - parsed.capturedAt > REFRESH_INTERVAL_MS) {
      return null; // stale — treat as absent, caller can refresh
    }
    return parsed;
  } catch {
    return null;
  }
}

/**
 * Imperative one-shot read of the cached location, bypassing the hook's async
 * state hydration. Pure AsyncStorage read — NEVER prompts and never fetches new
 * coords. For call sites (voice connect, conversation start) that fire before a
 * component-level `useEuraLocation()` would have hydrated, so they can't rely on
 * the hook's `location` state being populated yet. Returns null when there's no
 * fresh cached fix (absent, stale >30d, or permission never granted).
 */
export async function readCachedLocation(): Promise<EuraLocation | null> {
  return loadCachedLocation();
}

async function saveCachedLocation(loc: EuraLocation): Promise<void> {
  try {
    await AsyncStorage.setItem(STORAGE_KEY_LOCATION, JSON.stringify(loc));
  } catch {
    // Best-effort cache — never crash on storage error.
  }
}

async function loadPermissionStatus(): Promise<PermissionStatus> {
  try {
    const raw = await AsyncStorage.getItem(STORAGE_KEY_PERMISSION);
    if (raw === "granted" || raw === "denied") return raw;
  } catch {
    // fall through
  }
  return "unknown";
}

async function savePermissionStatus(status: PermissionStatus): Promise<void> {
  try {
    await AsyncStorage.setItem(STORAGE_KEY_PERMISSION, status);
  } catch {
    // Best-effort.
  }
}

export function useEuraLocation() {
  const [location, setLocation] = useState<EuraLocation | null>(null);
  const [permissionStatus, setPermissionStatus] = useState<PermissionStatus>("unknown");

  // On mount, hydrate from cache.
  useEffect(() => {
    (async () => {
      const [cached, storedStatus] = await Promise.all([
        loadCachedLocation(),
        loadPermissionStatus(),
      ]);
      if (cached) setLocation(cached);
      if (storedStatus !== "unknown") setPermissionStatus(storedStatus);
    })();
  }, []);

  /**
   * Request iOS permission and fetch coords if granted.
   * Idempotent: on subsequent calls after a decision was made, just returns
   * the current state — iOS won't re-prompt anyway.
   *
   * Returns the resolved location (if granted + fetched) or null (denied/unavailable).
   */
  const requestAndFetch = useCallback(async (): Promise<EuraLocation | null> => {
    try {
      const Location = require("expo-location");

      const { status } = await Location.requestForegroundPermissionsAsync();
      const mapped: PermissionStatus = status === "granted" ? "granted" : "denied";
      setPermissionStatus(mapped);
      await savePermissionStatus(mapped);

      if (mapped !== "granted") return null;

      const pos = await Location.getCurrentPositionAsync({
        accuracy: Location.Accuracy.Balanced,
      });
      const loc: EuraLocation = {
        latitude: pos.coords.latitude,
        longitude: pos.coords.longitude,
        capturedAt: Date.now(),
      };
      setLocation(loc);
      await saveCachedLocation(loc);
      return loc;
    } catch (error) {
      console.warn("[EuraLocation] request failed:", error);
      return null;
    }
  }, []);

  /**
   * Format location as "lat,lng" for Tomorrow.io weather API.
   * Matches backend's expected input format for get_weather().
   */
  const asBackendString = useCallback(
    (loc: EuraLocation | null = location): string | null => {
      if (!loc) return null;
      return `${loc.latitude.toFixed(4)},${loc.longitude.toFixed(4)}`;
    },
    [location],
  );

  return {
    location,
    permissionStatus,
    requestAndFetch,
    asBackendString,
  };
}
