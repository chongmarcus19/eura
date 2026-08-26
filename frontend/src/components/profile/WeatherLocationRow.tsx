import React, { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, TextInput, TouchableOpacity, View } from "react-native";
import { MapPin } from "lucide-react-native";

import { AppText as Text } from "../ui/AppText";
import * as userService from "../../services/api/user.service";
import { useTheme } from "../../theme/ThemeContext";

/**
 * Where Eura thinks you are, for weather.
 *
 * This is the whole location surface now. expo-location came out in audit F2: it
 * injected two boilerplate "Always" purpose strings into the Info.plist for a
 * permission the app never actually requested, which is exactly the shape App
 * Review reads as background tracking. And it was never wired anyway — the
 * coordinate cache the voice and chat paths read from had no writer, so Eura has
 * never once had real weather.
 *
 * A typed city or zip is strictly better here: no permission prompt, nothing to
 * deny, no 30-day staleness (a city does not move), and Tomorrow.io takes either
 * string directly so nothing downstream has to change.
 *
 * The value persists until the user edits it. Saving is explicit rather than
 * on-blur — a half-typed city silently becoming your weather setting is the kind
 * of thing that is annoying precisely because it is invisible.
 */
export function WeatherLocationRow() {
  const { colors } = useTheme();

  const [saved, setSaved] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const result = await userService.getWeatherLocation();
        if (cancelled) return;
        setSaved(result.location);
        setDraft(result.location ?? "");
      } catch {
        // Unreadable setting is not worth an error state on a settings screen —
        // the field simply starts empty and saving still works.
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const trimmed = draft.trim();
  const isDirty = trimmed !== (saved ?? "");

  const handleSave = useCallback(async () => {
    if (!isDirty || isSaving) return;
    setIsSaving(true);
    setError(null);
    try {
      const result = await userService.updateWeatherLocation(trimmed || null);
      setSaved(result.location);
      setDraft(result.location ?? "");
    } catch (err: any) {
      setError(err?.message || "Could not save. Try again.");
    } finally {
      setIsSaving(false);
    }
  }, [isDirty, isSaving, trimmed]);

  return (
    <View style={{ backgroundColor: colors.secondary }} className="p-4 rounded-xl gap-3">
      <View className="flex-row items-center gap-2">
        <MapPin size={18} color={colors.foreground} />
        <Text style={{ color: colors.foreground }} className="font-medium">
          Location
        </Text>
      </View>

      <Text style={{ color: colors.mutedForeground }} className="text-sm">
        Your city or zip, so Eura factors in the weather. She never asks your device for it.
      </Text>

      {isLoading ? (
        <ActivityIndicator color={colors.mutedForeground} />
      ) : (
        <View className="flex-row items-center gap-2">
          <TextInput
            value={draft}
            onChangeText={setDraft}
            placeholder="Brooklyn, or 11201"
            placeholderTextColor={colors.mutedForeground}
            autoCapitalize="words"
            autoCorrect={false}
            returnKeyType="done"
            onSubmitEditing={handleSave}
            editable={!isSaving}
            maxLength={120}
            accessibilityLabel="Weather location"
            accessibilityHint="Enter a city or zip code for weather"
            style={{
              backgroundColor: colors.background,
              color: colors.foreground,
              borderColor: colors.border,
            }}
            className="flex-1 border rounded-lg px-3 py-2"
          />
          <TouchableOpacity
            onPress={handleSave}
            disabled={!isDirty || isSaving}
            style={{
              backgroundColor: colors.primary,
              opacity: !isDirty || isSaving ? 0.4 : 1,
            }}
            className="px-4 py-2 rounded-lg"
            accessibilityRole="button"
            accessibilityLabel="Save location"
            accessibilityState={{ disabled: !isDirty || isSaving }}
          >
            <Text style={{ color: colors.primaryForeground }} className="font-medium">
              {isSaving ? "Saving" : "Save"}
            </Text>
          </TouchableOpacity>
        </View>
      )}

      {error && (
        <Text style={{ color: colors.destructive }} className="text-sm">
          {error}
        </Text>
      )}
    </View>
  );
}
