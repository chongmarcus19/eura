import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Keyboard,
  type KeyboardEvent,
  Modal,
  Platform,
  ScrollView,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";
import { ChevronRight, MessageSquare, X } from "lucide-react-native";

import { AppText as Text } from "../ui/AppText";
import {
  FEEDBACK_CATEGORIES,
  FEEDBACK_MAX_CHARS,
  submitFeedback,
  type FeedbackCategory,
} from "../../services/api/feedback.service";
import { useTheme } from "../../theme/ThemeContext";

/**
 * Tell us something — one free-text box, and the only way a tester can point us
 * at a bad session.
 *
 * WHY THIS EXISTS. Founder transcript review is the TestFlight readiness gate,
 * but until now a tester had no way to tell us WHICH transcript to read. The
 * high-leverage part is invisible from here: the backend attaches the user's
 * recent session ids to every submission, so "the shopping stuff felt off"
 * arrives pointing at three transcripts instead of zero. The client sends no
 * identity at all — it cannot, since the phone knows Hume's chatId while the
 * transcripts key on the controller's own session UUID.
 *
 * WHY NO RATING, NO STARS, NO NPS. At TestFlight cohort size a quantitative
 * score is noise — an average of eleven people tells us nothing we could act on,
 * and asking for one costs the same tap that a sentence would have cost.
 *
 * WHY SETTINGS AND NOT THE COACHING SCREEN. An in-session "that wasn't right"
 * control was designed and cut: the getting-ready moment is the product, and
 * putting complaint UI in the middle of it is a bad trade regardless of how
 * cheap the code is. The category chip is the compensation — it recovers most of
 * what routing-by-surface would have given us, without touching Live.
 *
 * WHY THE ROW IS QUIET. Feedback should be findable, not solicited. It sits with
 * the other settings rows rather than announcing itself, because an app that
 * asks how it is doing is an app that interrupts.
 */
export function FeedbackRow() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();

  const [isOpen, setIsOpen] = useState(false);
  const [body, setBody] = useState("");
  const [category, setCategory] = useState<FeedbackCategory | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [keyboardClearance, setKeyboardClearance] = useState(0);

  useEffect(() => {
    if (!isOpen) {
      setKeyboardClearance(0);
      return;
    }

    const applyKeyboardFrame = (event: KeyboardEvent) => {
      // A page-sheet modal lives in its own native window. measureInWindow can
      // therefore report the already keyboard-adjusted frame and yield zero
      // even while the keyboard covers the footer. The keyboard's height is
      // the reliable value here; SafeAreaView already owns the home-indicator
      // inset, so subtract it once rather than lifting the button twice.
      const clearance =
        Platform.OS === "ios" ? Math.max(0, event.endCoordinates.height - insets.bottom) : 0;
      setKeyboardClearance(clearance);
    };
    const clearKeyboardFrame = () => setKeyboardClearance(0);
    const subscriptions = [
      Keyboard.addListener("keyboardWillShow", applyKeyboardFrame),
      Keyboard.addListener("keyboardWillChangeFrame", applyKeyboardFrame),
      Keyboard.addListener("keyboardDidShow", applyKeyboardFrame),
      Keyboard.addListener("keyboardWillHide", clearKeyboardFrame),
      Keyboard.addListener("keyboardDidHide", clearKeyboardFrame),
    ];

    return () => subscriptions.forEach((subscription) => subscription.remove());
  }, [insets.bottom, isOpen]);

  const open = useCallback(() => {
    setBody("");
    setCategory(null);
    setIsOpen(true);
  }, []);

  const close = useCallback(() => {
    if (isSending) return;
    setIsOpen(false);
  }, [isSending]);

  const trimmed = body.trim();
  const canSend = trimmed.length > 0 && !isSending;

  const send = useCallback(async () => {
    if (!canSend) return;
    setIsSending(true);
    try {
      await submitFeedback({ body: trimmed, category });
      setIsOpen(false);
      // Confirm, then get out of the way. Nothing to review, no thread to follow —
      // but say that it goes somewhere, because a report into silence stops being
      // worth writing the second time.
      Alert.alert("Thank you", "Stay tuned for future updates.");
    } catch (error: any) {
      // The message stays in the box — a failed send must never eat what someone
      // took the trouble to write.
      Alert.alert("Couldn't send that", error?.message || "Please try again.");
    } finally {
      setIsSending(false);
    }
  }, [canSend, trimmed, category]);

  return (
    <>
      <TouchableOpacity
        onPress={open}
        style={{ backgroundColor: colors.secondary }}
        className="flex-row items-center justify-between p-4 rounded-xl"
        accessibilityRole="button"
        accessibilityLabel="Send feedback"
        accessibilityHint="Tell the Eura team what went wrong or what could be better"
      >
        <View className="flex-row items-center gap-2">
          <MessageSquare size={18} color={colors.foreground} />
          <Text style={{ color: colors.foreground }} className="font-medium">
            Send Feedback
          </Text>
        </View>
        <ChevronRight size={18} color={colors.mutedForeground} />
      </TouchableOpacity>

      <Modal
        visible={isOpen}
        animationType="slide"
        presentationStyle="pageSheet"
        onRequestClose={close}
      >
        <SafeAreaView
          style={{ flex: 1, backgroundColor: colors.background }}
          edges={["top", "bottom"]}
        >
          <View className="flex-row items-center justify-between px-5 py-4">
            <TouchableOpacity onPress={close} accessibilityRole="button" accessibilityLabel="Close">
              <X size={22} color={colors.mutedForeground} />
            </TouchableOpacity>
            <Text style={{ color: colors.foreground }} className="font-semibold">
              Send feedback
            </Text>
            {/* Spacer keeps the title centred without a second control. */}
            <View style={{ width: 22 }} />
          </View>

          <View style={{ flex: 1, paddingBottom: keyboardClearance }}>
            <ScrollView
              className="flex-1 px-5"
              keyboardShouldPersistTaps="handled"
              keyboardDismissMode="interactive"
              showsVerticalScrollIndicator={false}
              contentContainerStyle={{ paddingBottom: 16 }}
            >
              <Text style={{ color: colors.mutedForeground }} className="text-sm mb-4">
                What happened? Anything that felt off is worth telling us.
              </Text>

              <TextInput
                value={body}
                onChangeText={setBody}
                editable={!isSending}
                multiline
                autoFocus
                maxLength={FEEDBACK_MAX_CHARS}
                textAlignVertical="top"
                placeholder="She kept suggesting things I said I don't wear…"
                placeholderTextColor={colors.mutedForeground}
                style={{
                  backgroundColor: colors.secondary,
                  color: colors.foreground,
                  minHeight: 160,
                }}
                className="rounded-xl p-4"
                accessibilityLabel="Your feedback"
              />

              <Text style={{ color: colors.mutedForeground }} className="text-xs mt-2 text-right">
                {trimmed.length}/{FEEDBACK_MAX_CHARS}
              </Text>

              <Text style={{ color: colors.foreground }} className="font-medium mt-6 mb-3">
                What&apos;s it about?{" "}
                <Text style={{ color: colors.mutedForeground }}>(optional)</Text>
              </Text>
              <View className="flex-row flex-wrap gap-2">
                {FEEDBACK_CATEGORIES.map((c) => {
                  const selected = category === c;
                  return (
                    <TouchableOpacity
                      key={c}
                      onPress={() => setCategory(selected ? null : c)}
                      disabled={isSending}
                      style={{
                        backgroundColor: selected ? colors.primary : colors.secondary,
                        opacity: isSending ? 0.5 : 1,
                      }}
                      className="px-4 py-2 rounded-full"
                      accessibilityRole="button"
                      accessibilityState={{ selected }}
                      accessibilityLabel={c}
                    >
                      <Text
                        style={{ color: selected ? colors.primaryForeground : colors.foreground }}
                        className="text-sm capitalize"
                      >
                        {c}
                      </Text>
                    </TouchableOpacity>
                  );
                })}
              </View>
            </ScrollView>

            <View className="px-5 pb-3 pt-3">
              <TouchableOpacity
                onPress={send}
                disabled={!canSend}
                style={{
                  backgroundColor: colors.primary,
                  opacity: canSend ? 1 : 0.5,
                }}
                className="w-full rounded-full h-12 items-center justify-center flex-row gap-2"
                accessibilityRole="button"
                accessibilityLabel="Send"
                accessibilityState={{ disabled: !canSend }}
              >
                {isSending ? (
                  <ActivityIndicator size="small" color={colors.primaryForeground} />
                ) : (
                  <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                    Send
                  </Text>
                )}
              </TouchableOpacity>
            </View>
          </View>
        </SafeAreaView>
      </Modal>
    </>
  );
}
