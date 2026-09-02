/**
 * useWeatherGlance — what it is like outside, for the ambient chip on the live
 * screen.
 *
 * THREE THINGS THIS HOOK IS CAREFUL ABOUT, all of them about not spending calls:
 *
 * 1. It writes through AsyncStorage, so a remount paints the last known glyph
 *    IMMEDIATELY and revalidates behind it. Without that the chip pops in a
 *    second late on every visit to the tab, which on a screen whose whole job is
 *    "tap Eura to talk" reads as a layout glitch.
 * 2. It refreshes on a TTL, not on mount. The live screen mounts on every tab
 *    switch; weather changes on the order of an hour.
 * 3. It refreshes when the app returns to the foreground, but only past the same
 *    TTL — a phone picked up and put down ten times is still one call.
 *
 * The server caches Tomorrow.io underneath all of this
 * (WEATHER_CACHE_TTL_SEC in services/research/research_service.py), so even a
 * client bug here cannot reach the upstream quota. Belt and braces, deliberately:
 * this chip is the first thing in the app that polls anything.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { AppState, type AppStateStatus } from "react-native";
import AsyncStorage from "@react-native-async-storage/async-storage";

import * as userService from "../services/api/user.service";
import type { WeatherGlance } from "../services/api/user.service";

/** Matches the server-side cache — asking more often only re-reads it. */
const REFRESH_TTL_MS = 15 * 60 * 1000;

/**
 * How stale a cached glance may be and still be PAINTED on mount.
 *
 * Separate from the refresh TTL on purpose. Showing yesterday's ☀️ while today's
 * ⛈️ loads is worse than showing nothing for a second, because the first frame
 * is the one the user actually reads. Six hours is roughly "since this morning".
 */
const CACHE_MAX_AGE_MS = 6 * 60 * 60 * 1000;

const STORAGE_KEY = "eura_weather_glance";

interface CachedGlance {
  data: WeatherGlance;
  fetchedAt: number;
}

/**
 * Mounted chips, so a location change can reach them immediately.
 *
 * WHY THIS EXISTS. The TTL above is what keeps the chip cheap, and it is also
 * what makes a changed location invisible: the user picks a new city in
 * settings, comes back to the live screen, and the chip serves the old city's
 * weather from cache for up to fifteen minutes. The cached value is not stale,
 * it is WRONG, and waiting out a timer is indistinguishable from the setting
 * being broken.
 *
 * This is the client twin of the check in controller/ambient_context.py, which
 * re-resolves the moment AMBIENT_LOCATION_KEY moves rather than waiting for
 * AMBIENT_REFRESH_SEC. Same reasoning, same fix, other side of the wire.
 */
const listeners = new Set<() => void>();

/**
 * Drop the cached glance and make every mounted chip refetch now.
 *
 * Called from the one place that can invalidate it — the weather-location
 * write in hooks/useCityPicker. Deliberately NOT called from the chip itself:
 * the chip cannot know the setting changed, which is the whole problem.
 */
export async function invalidateWeatherGlance(): Promise<void> {
  try {
    await AsyncStorage.removeItem(STORAGE_KEY);
  } catch {
    // A cache we cannot clear is not worth failing a settings save over — the
    // listeners below still force a refetch, which overwrites it anyway.
  }
  listeners.forEach((notify) => notify());
}

export function useWeatherGlance() {
  const [data, setData] = useState<WeatherGlance | null>(null);

  // Not state: nothing renders from it, and putting it in state would re-run the
  // effect that reads it.
  const fetchedAtRef = useRef(0);
  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  // Set when an invalidation lands while a fetch is already in flight. Without
  // it, saving a location during the chip's own startup fetch would be dropped
  // on the floor and the wrong city would stand until the TTL expired.
  const staleRef = useRef(false);

  const refresh = useCallback(async (force = false) => {
    if (inFlightRef.current) {
      if (force) staleRef.current = true;
      return;
    }
    if (!force && Date.now() - fetchedAtRef.current < REFRESH_TTL_MS) return;

    staleRef.current = false;
    inFlightRef.current = true;
    try {
      const fresh = await userService.getWeatherGlance();
      fetchedAtRef.current = Date.now();
      if (mountedRef.current) setData(fresh);
      // Written even if we unmounted mid-flight: the next mount gets the benefit.
      await AsyncStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ data: fresh, fetchedAt: fetchedAtRef.current } satisfies CachedGlance),
      );
    } catch {
      // Silent. A chip that cannot resolve the weather shows the last thing it
      // knew, or nothing — it never shows an error. Deliberately does NOT stamp
      // fetchedAtRef, so the next trigger retries rather than waiting out the TTL.
    } finally {
      inFlightRef.current = false;
    }

    // An invalidation arrived mid-flight: what we just stored is already known
    // to be wrong, so go again rather than serve it.
    if (staleRef.current && mountedRef.current) {
      staleRef.current = false;
      void refreshRef.current?.(true);
    }
  }, []);

  // Held in a ref so the re-entrant call above does not make `refresh` depend on
  // itself.
  const refreshRef = useRef<typeof refresh>(refresh);
  refreshRef.current = refresh;

  useEffect(() => {
    mountedRef.current = true;

    (async () => {
      try {
        const raw = await AsyncStorage.getItem(STORAGE_KEY);
        if (raw) {
          const cached = JSON.parse(raw) as CachedGlance;
          const age = Date.now() - cached.fetchedAt;
          if (age < CACHE_MAX_AGE_MS && mountedRef.current) {
            setData(cached.data);
            // Adopt the cache's age too, so a glance fetched four minutes ago in
            // a previous mount is not re-fetched now.
            fetchedAtRef.current = cached.fetchedAt;
          }
        }
      } catch {
        // Unreadable cache just means a cold paint.
      }
      // Runs regardless: the TTL check inside is what decides whether it costs
      // a request.
      void refresh();
    })();

    const sub = AppState.addEventListener("change", (next: AppStateStatus) => {
      if (next === "active") void refresh();
    });

    // A location change beats the TTL — see the note on `listeners` above.
    const onInvalidated = () => {
      fetchedAtRef.current = 0;
      void refresh(true);
    };
    listeners.add(onInvalidated);

    return () => {
      mountedRef.current = false;
      sub.remove();
      listeners.delete(onInvalidated);
    };
  }, [refresh]);

  return { data, refresh };
}
