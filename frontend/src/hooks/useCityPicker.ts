/**
 * useCityPicker — debounced city search plus the save/clear writes.
 *
 * Extracted from WeatherLocationRow when onboarding gained a location beat, so
 * the two surfaces cannot drift. The parts worth sharing are not the layout —
 * a settings row and a full-screen beat look nothing alike — but the three
 * things that are easy to get subtly wrong and impossible to notice: the
 * debounce, the sequence guard, and the fact that a picked city is stored as
 * coordinates while only its label is ever displayed.
 *
 * The sequence guard drops results from a query the user has already typed
 * past. Without it a slow early request can land after a fast later one and
 * repopulate the list with stale matches.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import * as userService from "../services/api/user.service";
import { invalidateWeatherGlance } from "./useWeatherGlance";
import type { CitySearchResult } from "../services/api/user.service";

/** Long enough that a keystroke burst is one request, short enough to feel live. */
const SEARCH_DEBOUNCE_MS = 220;

/** Matches the server's floor; below this a query matches thousands of places. */
export const MIN_QUERY_LENGTH = 2;

interface Options {
  /** Read the stored location on mount. Onboarding has nothing to read yet. */
  loadExisting?: boolean;
  /** Called after a successful save or clear, with the new label. */
  onSaved?: (label: string | null) => void;
}

export function useCityPicker({ loadExisting = false, onSaved }: Options = {}) {
  const [label, setLabel] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(loadExisting);

  const [query, setQuery] = useState("");
  const [results, setResults] = useState<CitySearchResult[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const searchSeq = useRef(0);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Held in a ref so a caller can pass an inline callback without re-running
  // the save handlers' identity on every render.
  const onSavedRef = useRef(onSaved);
  onSavedRef.current = onSaved;

  useEffect(() => {
    if (!loadExisting) return;
    let cancelled = false;
    (async () => {
      try {
        const stored = await userService.getWeatherLocation();
        if (!cancelled) setLabel(stored.label);
      } catch {
        // Unreadable setting reads as "Not set" — picking still works.
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loadExisting]);

  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);

    const trimmed = query.trim();
    if (trimmed.length < MIN_QUERY_LENGTH) {
      setResults([]);
      setIsSearching(false);
      return;
    }

    setIsSearching(true);
    const seq = ++searchSeq.current;
    debounceRef.current = setTimeout(async () => {
      try {
        const found = await userService.searchWeatherLocations(trimmed);
        if (seq === searchSeq.current) setResults(found);
      } catch {
        if (seq === searchSeq.current) setResults([]);
      } finally {
        if (seq === searchSeq.current) setIsSearching(false);
      }
    }, SEARCH_DEBOUNCE_MS);

    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [query]);

  const reset = useCallback(() => {
    setQuery("");
    setResults([]);
    setError(null);
  }, []);

  const choose = useCallback(async (city: CitySearchResult) => {
    setIsSaving(true);
    setError(null);
    try {
      const saved = await userService.updateWeatherLocation(city.query, city.label);
      setLabel(saved.label);
      // The live screen's weather chip caches on a 15-minute TTL. Without this
      // it would keep showing the OLD city's weather until the timer expired,
      // which reads as the setting not having worked.
      void invalidateWeatherGlance();
      onSavedRef.current?.(saved.label);
      return true;
    } catch (err: any) {
      setError(err?.message || "Could not save. Try again.");
      return false;
    } finally {
      setIsSaving(false);
    }
  }, []);

  const clear = useCallback(async () => {
    setIsSaving(true);
    setError(null);
    try {
      await userService.updateWeatherLocation(null, null);
      setLabel(null);
      // Same reason as in `choose` — clearing must drop the chip back to the
      // seasonal fallback now, not in fifteen minutes.
      void invalidateWeatherGlance();
      onSavedRef.current?.(null);
      return true;
    } catch (err: any) {
      setError(err?.message || "Could not save. Try again.");
      return false;
    } finally {
      setIsSaving(false);
    }
  }, []);

  return {
    label,
    isLoading,
    query,
    setQuery,
    results,
    isSearching,
    isSaving,
    error,
    reset,
    choose,
    clear,
  };
}
