import { AppText as Text } from "../ui/AppText";
/**
 * LocationStep — Beat 3.5 of onboarding: the city Eura styles you from.
 *
 * WHY THIS EXISTS IN ONBOARDING AT ALL. COPY.md has carried "no location ask —
 * cut at #775.2, location permission ships when weather coaching ships" since
 * the flow was written. That constraint was about a GPS PERMISSION PROMPT, and
 * it still holds: audit F2 removed expo-location outright and nothing here asks
 * the device anything. This is the same picked-city row that already ships in
 * settings — a search field over a static city index, no permission, no
 * prompt, no background anything. Asking here rather than only in settings is
 * what makes weather available from session one instead of from whenever
 * someone goes looking through Profile.
 *
 * WHY AFTER THE AESTHETIC PICKER. Beat 3 is where the user is already choosing
 * things about themselves, so a second choice reads as continuation. Before it,
 * a city question is the first thing Eura ever asks and lands as a form.
 *
 * SKIPPABLE, like Pinterest. Everything past here is identical either way —
 * she just coaches without weather, which is what she does today.
 */

import React, { useCallback, useEffect } from "react";
import {
  ActivityIndicator,
  FlatList,
  Linking,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import Animated, { FadeIn, FadeInUp } from "react-native-reanimated";

import { MIN_QUERY_LENGTH, useCityPicker } from "../../hooks/useCityPicker";
import { useTheme } from "../../theme/ThemeContext";

interface LocationStepProps {
  /** Picked a city — it is already stored by the time this fires. Advance. */
  onComplete: () => void;
  /** Skipped — advance identically, with no location stored. */
  onSkip: () => void;
}

export function LocationStep({ onComplete, onSkip }: LocationStepProps) {
  const { colors } = useTheme();

  // Nothing to load: a user reaching this beat has never had a location.
  const { query, setQuery, results, isSearching, isSaving, error, reset, choose } = useCityPicker();

  useEffect(() => {
    reset();
  }, [reset]);

  const pick = useCallback(
    async (city: Parameters<typeof choose>[0]) => {
      const saved = await choose(city);
      if (saved) onComplete();
    },
    [choose, onComplete],
  );

  return (
    <View className="flex-1">
      <View className="px-6 pt-4">
        <Animated.View entering={FadeIn.duration(500)}>
          {/*
            The heading repeats the spoken line verbatim so the caption and the
            screen agree — she asks, and the same words are what you read.

            The body says what the answer CHANGES, not what it is used for. The
            settings row can afford the abstract version ("Eura factors the
            weather into what she suggests") because someone reading it went
            looking for a location setting. Here nobody asked, so the sentence
            has to earn the question: layers and fabrics are the outfit decisions
            weather actually moves, and naming them is the difference between a
            reason and a rationale.

            The privacy line stays second and stays short. It answers the only
            objection this screen raises — "why does she want to know where I
            am" — and the answer is that she is not asking the phone, she is
            asking you.
          */}
          <Text className="font-display text-3xl mb-2" style={{ color: colors.foreground }}>
            Where are you based?
          </Text>
          <Text className="text-sm mb-5" style={{ color: colors.mutedForeground, opacity: 0.7 }}>
            Eura builds your outfits around your actual weather — what to layer, what fabrics work,
            what to leave at home. She never asks your device where you are, only what you pick
            here.
          </Text>
        </Animated.View>

        <Animated.View entering={FadeInUp.duration(400).delay(100)} className="gap-3">
          <TextInput
            value={query}
            onChangeText={setQuery}
            placeholder="Search for a city"
            placeholderTextColor={colors.mutedForeground}
            autoCapitalize="words"
            autoCorrect={false}
            editable={!isSaving}
            accessibilityLabel="Search for a city"
            style={{
              backgroundColor: colors.secondary,
              color: colors.foreground,
              borderColor: colors.border,
            }}
            className="border rounded-xl px-4 py-3 text-base"
          />

          {/*
            REQUIRED, not decorative: the city list is GeoNames data under
            CC BY 4.0, and attribution is a condition of using it. Above the
            list, not below — the software keyboard is up for the entire search,
            which is exactly when the data is in use, and it covers anything
            sitting at the bottom of the screen.
          */}
          <TouchableOpacity
            onPress={() => Linking.openURL("https://creativecommons.org/licenses/by/4.0/")}
            accessibilityRole="link"
            accessibilityLabel="City data from GeoNames, licensed CC BY 4.0"
            accessibilityHint="Opens the licence in your browser"
          >
            <Text className="text-xs" style={{ color: colors.mutedForeground }}>
              City data © GeoNames, CC BY 4.0
            </Text>
          </TouchableOpacity>

          {error && (
            <Text className="text-sm" style={{ color: colors.destructive }}>
              {error}
            </Text>
          )}
        </Animated.View>
      </View>

      <FlatList
        data={results}
        keyExtractor={(item) => item.query}
        // Tapping a result must not be swallowed by the keyboard dismissing first.
        keyboardShouldPersistTaps="handled"
        // The keyboard covers the last results outright on a smaller phone.
        automaticallyAdjustKeyboardInsets
        keyboardDismissMode="on-drag"
        className="mt-2"
        contentContainerStyle={{ paddingHorizontal: 24, paddingBottom: 24 }}
        ListEmptyComponent={
          <View className="py-6 items-center">
            {isSearching ? (
              <ActivityIndicator color={colors.mutedForeground} />
            ) : query.trim().length >= MIN_QUERY_LENGTH ? (
              <Text className="text-sm" style={{ color: colors.mutedForeground }}>
                No cities match that.
              </Text>
            ) : null}
          </View>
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

      <View className="px-6 pb-4 pt-3" style={{ borderTopWidth: 1, borderTopColor: colors.border }}>
        <TouchableOpacity
          onPress={onSkip}
          disabled={isSaving}
          className="w-full h-12 items-center justify-center"
          activeOpacity={0.7}
          accessibilityRole="button"
          accessibilityLabel="Skip location"
        >
          <Text className="text-base font-medium" style={{ color: colors.mutedForeground }}>
            Skip
          </Text>
        </TouchableOpacity>
      </View>
    </View>
  );
}
