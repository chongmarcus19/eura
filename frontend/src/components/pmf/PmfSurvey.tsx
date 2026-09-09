/**
 * The Sean Ellis product-market-fit question, asked once per user.
 *
 * WHY THIS INTERRUPTS AT ALL, given FeedbackRow argues the opposite. Board #223 ruled
 * feedback should be "findable, not solicited", and cut an in-session control. This
 * reverses that ruling knowingly and narrowly: the Sean Ellis number is only readable
 * against a response RATE, and a passive row in Settings at TestFlight cohort size
 * returns approximately nothing — a prompt nobody answers measures the same as no prompt.
 *
 * The concession to #223 is WHEN. Never mid-conversation: this is mounted app-wide but
 * only presented after an intentional hang-up, and exactly once for the life of an
 * account. It is not a channel; it is one question, one time.
 *
 * TWO SCREENS, ONE SUBMIT. Skip on the second screen submits with a null rather than
 * abandoning the response — the three-way answer is the metric and must land either way.
 * See pmf.service.ts for why a second call would have been silently discarded.
 */

import React, { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, Keyboard, TextInput, TouchableOpacity, View } from "react-native";

import { AppText as Text } from "../ui/AppText";
import { Dialog } from "../ui/Dialog";
import { useTheme } from "../../theme/ThemeContext";
import { selectionHaptic } from "../../utils/haptics";
import {
  PMF_MAX_ALTERNATIVE_CHARS,
  submitPmfSurvey,
  type DisappointmentLevel,
} from "../../services/api/pmf.service";

const OPTIONS: ReadonlyArray<{ level: DisappointmentLevel; label: string }> = [
  { level: "very", label: "Very disappointed" },
  { level: "somewhat", label: "Somewhat disappointed" },
  { level: "not", label: "Not disappointed" },
] as const;

interface PmfSurveyProps {
  visible: boolean;
  /** Called once the response has landed, or the viewer dismissed it. */
  onDone: () => void;
}

export function PmfSurvey({ visible, onDone }: PmfSurveyProps) {
  const { colors } = useTheme();
  const [level, setLevel] = useState<DisappointmentLevel | null>(null);
  const [alternative, setAlternative] = useState("");
  const [isSending, setIsSending] = useState(false);

  // Reset between presentations. It should never be shown twice, but a component that
  // remembers a previous answer would show it if that ever stopped being true.
  useEffect(() => {
    if (!visible) {
      setLevel(null);
      setAlternative("");
      setIsSending(false);
    }
  }, [visible]);

  const send = useCallback(
    async (chosen: DisappointmentLevel, text: string | null) => {
      if (isSending) return;
      setIsSending(true);
      Keyboard.dismiss();
      try {
        await submitPmfSurvey({ level: chosen, alternative: text });
      } catch {
        // SWALLOWED, AND THE SURVEY STILL CLOSES. This is our question, not the
        // viewer's errand: an alert about a failed analytics write asks them to care
        // about our instrumentation, and a retry affordance would be a second
        // interruption on top of the one we already imposed. The server has a UNIQUE
        // constraint, so a lost response costs one data point and nothing else.
      } finally {
        setIsSending(false);
        onDone();
      }
    },
    [isSending, onDone],
  );

  const choose = useCallback((chosen: DisappointmentLevel) => {
    selectionHaptic();
    setLevel(chosen);
  }, []);

  const trimmed = alternative.trim();

  return (
    <Dialog
      visible={visible}
      // Dismissing without answering is itself an answer to "may I ask you something",
      // and it is final ON THIS DEVICE: usePmfSurvey marks the survey seen at
      // PRESENTATION time, not on submit, so closing does not buy another ask at the
      // next hang-up. That is deliberate — the alternative is re-prompting someone who
      // just declined, which is the behaviour #223 objected to in the first place. It
      // costs a response; pestering costs more.
      onClose={isSending ? () => {} : onDone}
      title={level === null ? "One quick question" : "What would you use instead?"}
      showCloseButton={!isSending}
    >
      {level === null ? (
        <View>
          <Text style={{ color: colors.mutedForeground }} className="text-base mb-5">
            How would you feel if you could no longer use Eura?
          </Text>
          {OPTIONS.map((option) => (
            <TouchableOpacity
              key={option.level}
              onPress={() => choose(option.level)}
              accessibilityRole="button"
              accessibilityLabel={option.label}
              className="p-4 rounded-2xl mb-3"
              style={{
                backgroundColor: colors.secondary,
                borderWidth: 1,
                borderColor: colors.border,
              }}
            >
              <Text style={{ color: colors.foreground }} className="text-base">
                {option.label}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
      ) : (
        <View>
          <Text style={{ color: colors.mutedForeground }} className="text-base mb-4">
            Optional — it helps more than the answer above.
          </Text>
          <TextInput
            value={alternative}
            onChangeText={setAlternative}
            editable={!isSending}
            multiline
            maxLength={PMF_MAX_ALTERNATIVE_CHARS}
            placeholder="Anything else you'd turn to…"
            placeholderTextColor={colors.mutedForeground}
            accessibilityLabel="What would you use instead"
            className="rounded-2xl p-4 text-base"
            style={{
              backgroundColor: colors.secondary,
              color: colors.foreground,
              borderWidth: 1,
              borderColor: colors.border,
              minHeight: 96,
              textAlignVertical: "top",
            }}
          />
          <View className="flex-row items-center justify-end mt-5">
            <TouchableOpacity
              onPress={() => send(level, null)}
              disabled={isSending}
              accessibilityRole="button"
              accessibilityLabel="Skip"
              accessibilityState={{ disabled: isSending }}
              className="px-5 py-3 mr-2"
              style={{ opacity: isSending ? 0.5 : 1 }}
            >
              <Text style={{ color: colors.mutedForeground }} className="text-base">
                Skip
              </Text>
            </TouchableOpacity>
            <TouchableOpacity
              onPress={() => send(level, trimmed)}
              disabled={isSending}
              accessibilityRole="button"
              accessibilityLabel="Send"
              accessibilityState={{ disabled: isSending }}
              className="px-6 py-3 rounded-full"
              style={{ backgroundColor: colors.primary, opacity: isSending ? 0.5 : 1 }}
            >
              {isSending ? (
                <ActivityIndicator size="small" color={colors.primaryForeground} />
              ) : (
                <Text style={{ color: colors.primaryForeground }} className="text-base">
                  Send
                </Text>
              )}
            </TouchableOpacity>
          </View>
        </View>
      )}
    </Dialog>
  );
}
