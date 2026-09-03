import { useEffect, useState } from "react";

export interface ProgressStage {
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
  { afterMs: 0, text: "Eura is thinking..." },
  { afterMs: 3_500, text: "Checking a few directions..." },
  { afterMs: 7_500, text: "Working through the details..." },
  { afterMs: 12_000, text: "Pulling it together..." },
  { afterMs: 18_000, text: "Taking a little longer — still on it..." },
];

export const VOICE_IMAGE_PROGRESS_STAGES: readonly ProgressStage[] = [
  { ...CHAT_PROGRESS_STAGES[0], text: "Eura's looking..." },
  ...CHAT_PROGRESS_STAGES.slice(1),
];

export function useProgressText(stages: readonly ProgressStage[], active = true): string {
  const [stageIndex, setStageIndex] = useState(0);

  useEffect(() => {
    if (!active) {
      setStageIndex(0);
      return;
    }

    const timers = stages
      .slice(1)
      .map((stage, index) => setTimeout(() => setStageIndex(index + 1), stage.afterMs));

    return () => timers.forEach(clearTimeout);
  }, [active, stages]);

  return stages[stageIndex]?.text ?? stages[0]?.text ?? "";
}
