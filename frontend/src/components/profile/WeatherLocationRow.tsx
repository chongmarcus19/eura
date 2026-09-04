import React, { useCallback, useState } from "react";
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
import Animated, { FadeIn, FadeOut, useReducedMotion } from "react-native-reanimated";

import { AppText as Text } from "../ui/AppText";
import type { CitySearchResult } from "../../services/api/user.service";
import { MIN_QUERY_LENGTH, useCityPicker } from "../../hooks/useCityPicker";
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

export function WeatherLocationRow() {
  const { colors } = useTheme();
  const reduceMotion = useReducedMotion();

  const [isOpen, setIsOpen] = useState(false);

  // Search, debounce, sequence guard and the save/clear writes are shared with
  // the onboarding location beat — see hooks/useCityPicker.
  const {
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
  } = useCityPicker({ loadExisting: true });

  const open = useCallback(() => {
    reset();
    setIsOpen(true);
  }, [reset]);

  const pick = useCallback(
    async (city: CitySearchResult) => {
      if (await choose(city)) setIsOpen(false);
    },
    [choose],
  );

  const remove = useCallback(async () => {
    if (await clear()) setIsOpen(false);
  }, [clear]);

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
          <Animated.View
            key={isLoading ? "loading" : label || "not-set"}
            entering={FadeIn.duration(reduceMotion ? 1 : 170)}
            exiting={FadeOut.duration(reduceMotion ? 1 : 110)}
            className="flex-shrink"
          >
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
          </Animated.View>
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
                height: 48,
                lineHeight: 20,
                paddingVertical: 0,
                textAlignVertical: "center",
              }}
              className="border rounded-xl px-4 text-base"
            />
            <Text style={{ color: colors.mutedForeground }} className="text-sm">
              Eura factors the weather into what she suggests. She never asks your device where you
              are — only what you choose here.
            </Text>

            {/*
              REQUIRED, not decorative: the city list is GeoNames data under
              CC BY 4.0, and attribution is a condition of using it.
              ABOVE the list on purpose. It used to sit at the bottom of the
              sheet, where the software keyboard covered it completely — and the
              keyboard is up the whole time anyone is searching, which is exactly
              when the data is in use. Do not move it back down.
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
            {error && (
              <Text style={{ color: colors.destructive }} className="text-sm">
                {error}
              </Text>
            )}
          </View>

          <FlatList
            data={results}
            keyExtractor={(item) => item.query}
            // Tapping a result must not be swallowed by the keyboard dismissing first.
            keyboardShouldPersistTaps="handled"
            // The keyboard is up for the entire search and covers the last results
            // outright on a smaller phone. This insets the list by the keyboard
            // height so every match stays reachable.
            automaticallyAdjustKeyboardInsets
            // Dragging the list puts the keyboard away — what iOS search lists do.
            keyboardDismissMode="on-drag"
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
            ListFooterComponent={
              label ? (
                <TouchableOpacity
                  onPress={remove}
                  disabled={isSaving}
                  className="pt-5"
                  accessibilityRole="button"
                  accessibilityLabel="Remove location"
                >
                  <Text style={{ color: colors.destructive }} className="text-sm">
                    Remove location
                  </Text>
                </TouchableOpacity>
              ) : null
            }
            renderItem={({ item }) => (
              <TouchableOpacity
                onPress={() => pick(item)}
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
        </SafeAreaView>
      </Modal>
    </>
  );
}
