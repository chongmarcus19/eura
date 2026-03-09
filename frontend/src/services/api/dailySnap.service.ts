/**
 * Daily Snap Service
 * Handles "What are you wearing today?" daily prompt and streak tracking.
 * Uses 24-hour cooldown from last snap.
 */

import { http } from './client';

export interface DailySnapStatus {
  canSnap: boolean;
  streak: number;
  lastSnapAt: string | null;
}

export interface DailySnapResult {
  snapId: string;
  itemsAdded: number;
  streak: number;
}

/**
 * Check if 24h have passed since last snap and get streak
 */
export async function getDailySnapStatus(): Promise<DailySnapStatus> {
  return http.get<DailySnapStatus>('/daily-snaps/status');
}

/**
 * Log a daily snap (call after user submits their photo)
 */
export async function logDailySnap(): Promise<DailySnapResult> {
  return http.post<DailySnapResult>('/daily-snaps');
}
