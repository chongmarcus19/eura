import React, { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, Modal, TextInput, TouchableOpacity, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { ChevronRight, MapPin } from "lucide-react-native";

import { AppText as Text } from "../ui/AppText";
import * as userService from "../../services/api/user.service";
import { useTheme } from "../../theme/ThemeContext";

/**
 * Where Eura thinks you are, for weather. One row, editable in a sheet.
 *
 * expo-location came out in audit F2: it injected two boilerplate "Always"
 * purpose strings into the Info.plist for a permission the app never actually
 * requested — the shape App Review reads as background tracking — and it was
 * never wired anyway, so Eura has never once had real weather.
 *
 * A stated city beats a coordinate here: no permission prompt, nothing to deny,
 * no staleness (a city does not move), and Tomorrow.io takes the string directly.
 *
 * WHY A ROW AND NOT A FIELD. The first cut was a card with the input inline, and
 * it was the heaviest element on the screen — heavier than Delete Account — in a
 * list that is otherwise single-line rows. It also asked the user to fill in a
 * blank, which is the most form-like thing in an app whose whole principle is
 * that Eura learns by talking. Showing "Location — Brooklyn" instead reads as
 * knowledge she already holds, and makes editing the secondary act. That is the
 * right posture for when onboarding asks conversationally and this becomes only
 * the place you correct her.
 */
export function WeatherLocationRow() {
  const { colors } = useTheme();

  const [saved, setSaved] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isOpen, setIsOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const result = await userService.getWeatherLocation();
        if (!cancelled) setSaved(result.location);
      } catch {
        // Unreadable setting reads as "Not set" — saving still works.
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const open = useCallback(() => {
    setDraft(saved ?? "");
    setError(null);
    setIsOpen(true);
  }, [saved]);

  const handleSave = useCallback(async () => {
    const trimmed = draft.trim();
    setIsSaving(true);
    setError(null);
    try {
      const result = await userService.updateWeatherLocation(trimmed || null);
      setSaved(result.location);
      setIsOpen(false);
    } catch (err: any) {
      setError(err?.message || "Could not save. Try again.");
    } finally {
      setIsSaving(false);
    }
  }, [draft]);

  return (
    <>
      <TouchableOpacity
        onPress={open}
        disabled={isLoading}
        style={{ backgroundColor: colors.secondary }}
        className="flex-row items-center justify-between p-4 rounded-xl"
        accessibilityRole="button"
        accessibilityLabel="Location"
        accessibilityHint="Set the city or zip Eura uses for weather"
      >
        <View className="flex-row items-center gap-2">
          <MapPin size={18} color={colors.foreground} />
          <Text style={{ color: colors.foreground }} className="font-medium">
            Location
          </Text>
        </View>
        <View className="flex-row items-center gap-1">
          {isLoading ? (
            <ActivityIndicator size="small" color={colors.mutedForeground} />
          ) : (
            <Text style={{ color: colors.mutedForeground }}>{saved || "Not set"}</Text>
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
            <TouchableOpacity onPress={() => setIsOpen(false)} accessibilityRole="button">
              <Text style={{ color: colors.mutedForeground }}>Cancel</Text>
            </TouchableOpacity>
            <Text style={{ color: colors.foreground }} className="font-semibold">
              Location
            </Text>
            <TouchableOpacity
              onPress={handleSave}
              disabled={isSaving}
              accessibilityRole="button"
              accessibilityLabel="Save location"
            >
              <Text
                style={{ color: colors.primary, opacity: isSaving ? 0.4 : 1 }}
                className="font-semibold"
              >
                {isSaving ? "Saving" : "Save"}
              </Text>
            </TouchableOpacity>
          </View>

          <View className="px-5 gap-3">
            <TextInput
              value={draft}
              onChangeText={setDraft}
              placeholder="Brooklyn, or 11201"
              placeholderTextColor={colors.mutedForeground}
              autoCapitalize="words"
              autoCorrect={false}
              autoFocus
              returnKeyType="done"
              onSubmitEditing={handleSave}
              editable={!isSaving}
              maxLength={120}
              style={{
                backgroundColor: colors.secondary,
                color: colors.foreground,
                borderColor: colors.border,
              }}
              className="border rounded-xl px-4 py-3 text-base"
            />
            <Text style={{ color: colors.mutedForeground }} className="text-sm">
              Eura factors the weather into what she suggests. She never asks your device for your
              location — only what you type here.
            </Text>
            {error && (
              <Text style={{ color: colors.destructive }} className="text-sm">
                {error}
              </Text>
            )}
          </View>
        </SafeAreaView>
      </Modal>
    </>
  );
}
