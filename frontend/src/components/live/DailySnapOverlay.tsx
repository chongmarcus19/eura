import React from 'react';
import { DailySnapPill } from '../DailySnapPrompt';
import { DailySnapScreen } from '../../screens/DailySnapScreen';

export interface DailySnapOverlayProps {
  /** Whether the bridge is in progress (suppresses daily snap) */
  isBridgeInProgress: boolean;
  /** Whether daily snap is currently visible (full-screen capture) */
  dailySnapVisible: boolean;
  /** Set visibility of daily snap capture screen */
  setDailySnapVisible: (visible: boolean) => void;
  /** Current streak value */
  dailySnapStreak: number;
  /** Callback when pill status loads — provides canSnap and streak */
  onStatusLoaded: (canSnap: boolean, streak: number) => void;
}

export function DailySnapOverlay({
  isBridgeInProgress,
  dailySnapVisible,
  setDailySnapVisible,
  dailySnapStreak,
  onStatusLoaded,
}: DailySnapOverlayProps) {
  if (isBridgeInProgress) return null;

  return (
    <>
      <DailySnapPill
        onPress={() => setDailySnapVisible(true)}
        onStatusLoaded={onStatusLoaded}
      />
      <DailySnapScreen
        visible={dailySnapVisible}
        onClose={() => setDailySnapVisible(false)}
        streak={dailySnapStreak}
      />
    </>
  );
}
