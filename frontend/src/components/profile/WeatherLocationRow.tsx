import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  Linking,
  Modal,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { ChevronRight, MapPin, X } from "lucide-react-native";

import { AppText as Text } from "../ui/AppText";
import * as userService from "../../services/api/user.service";
import type { CitySearchResult } from "../../services/api/user.service";
import { useTheme } from "../../theme/ThemeContext";

/**
 * Where Eura thinks you are, for weather. One row, edited by picking a city.
 *
 * expo-location came out in audit F2: it injected two boilerplate "Always"
 * purpose strings into the Info.plist for a permission the app never actually
 * requested — the shape App Review reads as background tracking — and it was
 * never wired anyway, so Eura had never once had real weather.
 *
 * WHY PICK RATHER THAN TYPE. A typed place name stays ambiguous forever: about
 * thirty US towns are called Springfield, and the weather API silently picks
 * one. Picking resolves it ONCE — the row stores the chosen city's coordinates
 * and only ever displays the name. Nothing downstream has to guess.
 *
 * WHY A ROW AND NOT A FIELD. The first cut put the input inline and was the
 * heaviest element on the screen, heavier than Delete Account, in a list that is
 * otherwise single-line rows. It also asked the user to fill in a blank, which
 * is the most form-like thing in an app whose principle is that Eura learns by
 * talking. "Location — Brooklyn" reads as knowledge she already holds, and makes
 * editing secondary. That is the right posture for when onboarding asks
 * conversationally and this becomes only where you correct her.
 */

/** Long enough that a keystroke burst is one request, short enough to feel live. */
const SEARCH_DEBOUNCE_MS = 220;

/** Matches the server's floor; below this a query matches thousands of places. */
const MIN_QUERY_LENGTH = 2;

export function WeatherLocationRow() {
  const { colors } = useTheme();

  const [label, setLabel] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<CitySearchResult[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const searchSeq = useRef(0);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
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
  }, []);

  // Debounced search. The sequence guard drops results from a query the user has
  // already typed past — without it, a slow early request can land after a fast
  // later one and repopulate the list with stale matches.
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

  const open = useCallback(() => {
    setQuery("");
    setResults([]);
    setError(null);
    setIsOpen(true);
  }, []);

  const choose = useCallback(async (city: CitySearchResult) => {
    setIsSaving(true);
    setError(null);
    try {
      const saved = await userService.updateWeatherLocation(city.query, city.label);
      setLabel(saved.label);
      setIsOpen(false);
    } catch (err: any) {
      setError(err?.message || "Could not save. Try again.");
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
      setIsOpen(false);
    } catch (err: any) {
      setError(err?.message || "Could not save. Try again.");
    } finally {
      setIsSaving(false);
    }
  }, []);

  return (
    <>
      <TouchableOpacity
        onPress={open}
        disabled={isLoading}
        style={{ backgroundColor: colors.secondary }}
        className="flex-row items-center justify-between p-4 rounded-xl"
        accessibilityRole="button"
        accessibilityLabel="Location"
        accessibilityHint="Choose the city Eura uses for weather"
      >
        <View className="flex-row items-center gap-2">
          <MapPin size={18} color={colors.foreground} />
          <Text style={{ color: colors.foreground }} className="font-medium">
            Location
          </Text>
        </View>
        <View className="flex-row items-center gap-1 flex-shrink ml-3">
          {isLoading ? (
            <ActivityIndicator size="small" color={colors.mutedForeground} />
          ) : (
            <Text
              style={{ color: colors.mutedForeground }}
              numberOfLines={1}
              className="flex-shrink text-right"
            >
              {label || "Not set"}
            </Text>
          )}
          <ChevronRight size={18} color={colors.mutedForeground} />
        </View>
      </TouchableOpacity>

      <Modal
        visible={isOpen}
        animationType="slide"
        presentationStyle="pageSheet"
        onRequestClose={() => setIsOpen(false)}
      >
        <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }} edges={["top"]}>
          <View className="flex-row items-center justify-between px-5 py-4">
            <TouchableOpacity
              onPress={() => setIsOpen(false)}
              accessibilityRole="button"
              accessibilityLabel="Close"
            >
              <X size={22} color={colors.mutedForeground} />
            </TouchableOpacity>
            <Text style={{ color: colors.foreground }} className="font-semibold">
              Your location
            </Text>
            {/* Spacer keeps the title centred without a second control. */}
            <View style={{ width: 22 }} />
          </View>

          <View className="px-5 gap-3">
            <TextInput
              value={query}
              onChangeText={setQuery}
              placeholder="Search for a city"
              placeholderTextColor={colors.mutedForeground}
              autoCapitalize="words"
              autoCorrect={false}
              autoFocus
              editable={!isSaving}
              accessibilityLabel="Search for a city"
              style={{
                backgroundColor: colors.secondary,
                color: colors.foreground,
                borderColor: colors.border,
              }}
              className="border rounded-xl px-4 py-3 text-base"
            />
            <Text style={{ color: colors.mutedForeground }} className="text-sm">
              Eura factors the weather into what she suggests. She never asks your device where you
              are — only what you choose here.
            </Text>
            {error && (
              <Text style={{ color: colors.destructive }} className="text-sm">
                {error}
              </Text>
            )}
          </View>

          <FlatList
            data={results}
            keyExtractor={(item) => item.query}
            keyboardShouldPersistTaps="handled"
            className="mt-2"
            contentContainerStyle={{ paddingHorizontal: 20, paddingBottom: 24 }}
            ListEmptyComponent={
              <View className="py-6 items-center">
                {isSearching ? (
                  <ActivityIndicator color={colors.mutedForeground} />
                ) : query.trim().length >= MIN_QUERY_LENGTH ? (
                  <Text style={{ color: colors.mutedForeground }} className="text-sm">
                    No cities match that.
                  </Text>
                ) : null}
              </View>
            }
            renderItem={({ item }) => (
              <TouchableOpacity
                onPress={() => choose(item)}
                disabled={isSaving}
                style={{ borderBottomColor: colors.border }}
                className="py-3 border-b"
                accessibilityRole="button"
                accessibilityLabel={item.label}
              >
                <Text style={{ color: colors.foreground }}>{item.label}</Text>
              </TouchableOpacity>
            )}
          />

          <View className="px-5 pb-6 gap-4">
            {label && (
              <TouchableOpacity
                onPress={clear}
                disabled={isSaving}
                accessibilityRole="button"
                accessibilityLabel="Remove location"
              >
                <Text style={{ color: colors.destructive }} className="text-sm">
                  Remove location
                </Text>
              </TouchableOpacity>
            )}

            {/*
              REQUIRED, not decorative. The city list is derived from GeoNames,
              which is licensed CC BY 4.0 — attribution is a condition of using
              the data, so this line is the difference between using it and
              breaching the licence. Do not remove it without removing the data.
            */}
            <TouchableOpacity
              onPress={() => Linking.openURL("https://creativecommons.org/licenses/by/4.0/")}
              accessibilityRole="link"
              accessibilityLabel="City data from GeoNames, licensed CC BY 4.0"
              accessibilityHint="Opens the licence in your browser"
            >
              <Text style={{ color: colors.mutedForeground }} className="text-xs">
                City data © GeoNames, CC BY 4.0
              </Text>
            </TouchableOpacity>
          </View>
        </SafeAreaView>
      </Modal>
    </>
  );
}
