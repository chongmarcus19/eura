import React, { useState, useRef, useCallback } from "react";
import { Alert } from "react-native";
import { format } from "date-fns";
import { outfitService } from "../../services/api/outfit.service";

export interface ScheduleState {
  saveState: "idle" | "saved" | "scheduled";
  savedOutfitId: string | null;
  scheduledDate: string | null;
  scheduleEntryId: string | null;
  showDatePicker: boolean;
  datePickerMonth: Date;
  isScheduling: boolean;
  outcomeRecorded: string | null;
}

export interface PerOutfitSaveState {
  saveState: "idle" | "saved" | "scheduled";
  savedOutfitId: string | null;
  visualizedImage: string | null;
  scheduledDate: string | null;
  scheduleEntryId: string | null;
  outcomeRecorded: string | null;
}

const DEFAULT_PER_OUTFIT_STATE: PerOutfitSaveState = {
  saveState: "idle",
  savedOutfitId: null,
  visualizedImage: null,
  scheduledDate: null,
  scheduleEntryId: null,
  outcomeRecorded: null,
};

/**
 * Custom hook encapsulating all scheduling/save state and handlers.
 * Used by LiveScreen to manage outfit save → schedule → outcome flow.
 */
export function useScheduleState(deps: {
  isMultiOutfit: boolean;
  activeOutfitIndex: number;
  dismissDisplayedOutfit: () => void;
}) {
  const { isMultiOutfit, activeOutfitIndex, dismissDisplayedOutfit } = deps;

  // Shared single-outfit state
  const [saveState, setSaveState] = useState<"idle" | "saved" | "scheduled">("idle");
  const [savedOutfitId, setSavedOutfitId] = useState<string | null>(null);
  const [showDatePicker, setShowDatePicker] = useState(false);
  const [scheduledDate, setScheduledDate] = useState<string | null>(null);
  const [scheduleEntryId, setScheduleEntryId] = useState<string | null>(null);
  const [datePickerMonth, setDatePickerMonth] = useState<Date>(new Date());
  const [isScheduling, setIsScheduling] = useState(false);
  const [outcomeRecorded, setOutcomeRecorded] = useState<string | null>(null);
  const autoDismissTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Per-outfit save state for multi-outfit mode
  const [perOutfitState, setPerOutfitState] = useState<Map<number, PerOutfitSaveState>>(new Map());

  // Per-outfit state helpers
  const activePerOutfitState = isMultiOutfit
    ? (perOutfitState.get(activeOutfitIndex) ?? DEFAULT_PER_OUTFIT_STATE)
    : null;

  const effectiveSaveState = isMultiOutfit
    ? (activePerOutfitState?.saveState ?? "idle")
    : saveState;
  const effectiveSavedOutfitId = isMultiOutfit
    ? (activePerOutfitState?.savedOutfitId ?? null)
    : savedOutfitId;
  const effectiveVisualizedImage = isMultiOutfit
    ? (activePerOutfitState?.visualizedImage ?? null)
    : null;
  const effectiveScheduledDate = isMultiOutfit
    ? (activePerOutfitState?.scheduledDate ?? null)
    : scheduledDate;
  const effectiveOutcomeRecorded = isMultiOutfit
    ? (activePerOutfitState?.outcomeRecorded ?? null)
    : outcomeRecorded;

  const updatePerOutfitState = useCallback((index: number, update: Partial<PerOutfitSaveState>) => {
    setPerOutfitState((prev) => {
      const next = new Map(prev);
      const current = next.get(index) ?? { ...DEFAULT_PER_OUTFIT_STATE };
      next.set(index, { ...current, ...update });
      return next;
    });
  }, []);

  const resetSaveState = useCallback(() => {
    if (autoDismissTimer.current) {
      clearTimeout(autoDismissTimer.current);
      autoDismissTimer.current = null;
    }
    setSaveState("idle");
    setSavedOutfitId(null);
    setScheduledDate(null);
    setScheduleEntryId(null);
    setShowDatePicker(false);
    setDatePickerMonth(new Date());
    setIsScheduling(false);
    setOutcomeRecorded(null);
  }, []);

  const clearAutoDismissTimer = useCallback(() => {
    if (autoDismissTimer.current) {
      clearTimeout(autoDismissTimer.current);
      autoDismissTimer.current = null;
    }
  }, []);

  const handleScheduleToday = useCallback(async () => {
    const outfitId = isMultiOutfit ? effectiveSavedOutfitId : savedOutfitId;
    if (!outfitId || isScheduling) return;
    setIsScheduling(true);
    const today = format(new Date(), "yyyy-MM-dd");
    try {
      const scheduled = await outfitService.scheduleOutfit(outfitId, today);
      if (isMultiOutfit) {
        updatePerOutfitState(activeOutfitIndex, {
          saveState: "scheduled",
          scheduledDate: today,
          scheduleEntryId: scheduled.id,
        });
      } else {
        setScheduledDate(today);
        setScheduleEntryId(scheduled.id);
        setSaveState("scheduled");
        autoDismissTimer.current = setTimeout(() => {
          dismissDisplayedOutfit();
        }, 5000);
      }
    } catch (err: any) {
      if (err?.statusCode === 409) {
        Alert.alert("Already Scheduled", "This outfit is already scheduled for today.");
      } else {
        Alert.alert("Error", "Failed to schedule outfit");
      }
    } finally {
      setIsScheduling(false);
    }
  }, [
    isMultiOutfit,
    effectiveSavedOutfitId,
    savedOutfitId,
    isScheduling,
    activeOutfitIndex,
    updatePerOutfitState,
    dismissDisplayedOutfit,
  ]);

  const handleScheduleDate = useCallback(
    async (date: Date) => {
      const outfitId = isMultiOutfit ? effectiveSavedOutfitId : savedOutfitId;
      if (!outfitId || isScheduling) return;
      setIsScheduling(true);
      const dateKey = format(date, "yyyy-MM-dd");
      const previousEntryId = isMultiOutfit
        ? (activePerOutfitState?.scheduleEntryId ?? null)
        : scheduleEntryId;
      try {
        const scheduled = await outfitService.scheduleOutfit(outfitId, dateKey);
        if (isMultiOutfit) {
          updatePerOutfitState(activeOutfitIndex, {
            saveState: "scheduled",
            scheduledDate: dateKey,
            scheduleEntryId: scheduled.id,
          });
        } else {
          setScheduledDate(dateKey);
          setScheduleEntryId(scheduled.id);
          setSaveState("scheduled");
          autoDismissTimer.current = setTimeout(() => {
            dismissDisplayedOutfit();
          }, 5000);
        }
        setShowDatePicker(false);
        if (previousEntryId) {
          outfitService.removeScheduledOutfit(previousEntryId).catch(() => {});
        }
      } catch (err: any) {
        if (err?.statusCode === 409) {
          Alert.alert("Already Scheduled", "This outfit is already scheduled for this date.");
        } else {
          Alert.alert("Error", "Failed to schedule outfit");
        }
      } finally {
        setIsScheduling(false);
      }
    },
    [
      isMultiOutfit,
      effectiveSavedOutfitId,
      savedOutfitId,
      isScheduling,
      activePerOutfitState,
      scheduleEntryId,
      activeOutfitIndex,
      updatePerOutfitState,
      dismissDisplayedOutfit,
    ],
  );

  const handleOutcome = useCallback(
    async (outcome: "wore" | "tweaked" | "rejected") => {
      const outfitId = isMultiOutfit ? effectiveSavedOutfitId : savedOutfitId;
      const alreadyRecorded = isMultiOutfit ? effectiveOutcomeRecorded : outcomeRecorded;
      if (!outfitId || alreadyRecorded) return;
      try {
        await outfitService.recordOutcome(outfitId, outcome);
        if (isMultiOutfit) {
          updatePerOutfitState(activeOutfitIndex, { outcomeRecorded: outcome });
        } else {
          setOutcomeRecorded(outcome);
        }
      } catch (e) {
        console.error("Outcome logging failed:", e);
        Alert.alert("Couldn\u2019t save", "Tap again to retry.");
      }
    },
    [
      isMultiOutfit,
      effectiveSavedOutfitId,
      savedOutfitId,
      effectiveOutcomeRecorded,
      outcomeRecorded,
      activeOutfitIndex,
      updatePerOutfitState,
    ],
  );

  return {
    // State
    saveState,
    setSaveState,
    savedOutfitId,
    setSavedOutfitId,
    showDatePicker,
    setShowDatePicker,
    scheduledDate,
    datePickerMonth,
    setDatePickerMonth,
    isScheduling,
    outcomeRecorded,
    autoDismissTimer,
    perOutfitState,
    setPerOutfitState,

    // Computed
    effectiveSaveState,
    effectiveSavedOutfitId,
    effectiveVisualizedImage,
    effectiveScheduledDate,
    effectiveOutcomeRecorded,

    // Helpers
    updatePerOutfitState,
    resetSaveState,
    clearAutoDismissTimer,

    // Handlers
    handleScheduleToday,
    handleScheduleDate,
    handleOutcome,
  };
}
