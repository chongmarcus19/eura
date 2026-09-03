import { useEffect, useRef, useState } from "react";

export interface ProgressStage {
  afterMs: number;
  text: string | readonly string[];
}

interface SelectedProgressStage {
  afterMs: number;
  text: string;
}

/**
 * Keep the concrete claims modest: text chat has no server-side stage stream, and voice-image
 * turns only tell us that the photo was handed off and a response is still pending.
 *
 * The direction check now precedes the detail pass in both modes, so the sequence moves from
 * broad exploration toward synthesis instead of appearing to backtrack.
 */
export const CHAT_PROGRESS_STAGES: readonly ProgressStage[] = [
  {
    afterMs: 0,
    text: [
      "Eura is thinking...",
      "Thinking it through...",
      "Considering a few angles...",
      "Looking at the full picture...",
      "Let me work through this...",
    ],
  },
  {
    afterMs: 3_500,
    text: [
      "Checking a few directions...",
      "Exploring a couple approaches...",
      "Comparing the strongest options...",
      "Looking for the best fit...",
      "Turning over a few possibilities...",
    ],
  },
  {
    afterMs: 7_500,
    text: [
      "Working through the details...",
      "Refining the recommendation...",
      "Double-checking the details...",
      "Narrowing it down...",
      "Making sure this holds together...",
    ],
  },
  {
    afterMs: 12_000,
    text: [
      "Pulling it together...",
      "Bringing the pieces together...",
      "Finishing the thought...",
      "Shaping the final answer...",
      "Almost there...",
    ],
  },
  {
    afterMs: 18_000,
    text: [
      "Taking a little longer — still on it...",
      "This one needs another moment...",
      "Still working through it...",
      "Giving this a careful pass...",
      "A little more to untangle — still here...",
    ],
  },
];

export const VOICE_IMAGE_PROGRESS_STAGES: readonly ProgressStage[] = [
  {
    afterMs: 0,
    text: [
      "Eura's looking...",
      "Taking a closer look...",
      "Reading the details...",
      "Looking this over...",
    ],
  },
  ...CHAT_PROGRESS_STAGES.slice(1),
];

/** Resolve one phrase per phase so every request gets a coherent but less repetitive sequence. */
export function buildProgressSequence(
  stages: readonly ProgressStage[],
  random: () => number = Math.random,
  previous: readonly SelectedProgressStage[] = [],
): readonly SelectedProgressStage[] {
  return stages.map((stage, stageIndex) => {
    const choices = typeof stage.text === "string" ? [stage.text] : stage.text;
    if (choices.length === 0) return { afterMs: stage.afterMs, text: "" };
    const freshChoices = choices.filter((choice) => choice !== previous[stageIndex]?.text);
    const eligible = freshChoices.length > 0 ? freshChoices : choices;
    const index = Math.min(
      eligible.length - 1,
      Math.floor(Math.max(0, random()) * eligible.length),
    );
    return { afterMs: stage.afterMs, text: eligible[index] ?? eligible[0] ?? "" };
  });
}

export function useProgressText(stages: readonly ProgressStage[], active = true): string {
  const [stageIndex, setStageIndex] = useState(0);
  const [selectedStages, setSelectedStages] = useState(() => buildProgressSequence(stages));
  const wasActiveRef = useRef(active);

  useEffect(() => {
    if (!active) {
      setStageIndex(0);
      if (wasActiveRef.current) {
        setSelectedStages((previous) => buildProgressSequence(stages, Math.random, previous));
      }
      wasActiveRef.current = false;
      return;
    }

    wasActiveRef.current = true;

    const timers = selectedStages
      .slice(1)
      .map((stage, index) => setTimeout(() => setStageIndex(index + 1), stage.afterMs));

    return () => timers.forEach(clearTimeout);
  }, [active, selectedStages, stages]);

  return selectedStages[stageIndex]?.text ?? selectedStages[0]?.text ?? "";
}
