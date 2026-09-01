/**
 * Mart Analytics Service
 * Batches analytics events client-side and flushes periodically or on app background.
 * Fire-and-forget: analytics errors are silently swallowed.
 */

import { AppState, AppStateStatus } from "react-native";
import { http } from "./client";

// ---- Types ----

export type MartEventType =
  | "impression"
  | "card_click"
  | "modal_open"
  | "like"
  | "unlike"
  | "buy_click";

interface MartAnalyticsEvent {
  event_type: MartEventType;
  product_id: string;
  drop_id?: string;
  gap_id?: string;
  session_id?: string;
  metadata?: Record<string, any>;
}

// ---- Configuration ----

const FLUSH_INTERVAL_MS = 5_000;
const MAX_BUFFER_SIZE = 20;

// ---- State ----

const buffer: MartAnalyticsEvent[] = [];
let flushTimer: ReturnType<typeof setInterval> | null = null;
let appStateSubscription: ReturnType<typeof AppState.addEventListener> | null = null;
let currentSessionId: string | null = null;
let activeDropId: string | null = null;

export function setActiveMartDropId(dropId?: string | null): void {
  activeDropId = dropId || null;
}

function generateSessionId(): string {
  return `mart_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`;
}

// ---- Internal ----

async function flush(): Promise<void> {
  if (buffer.length === 0) return;
  const batch = buffer.splice(0);
  try {
    await http.post("/tracking/mart/events/batch", { events: batch });
  } catch {
    // Fire-and-forget: events are lost if the request fails.
  }
}

function onAppStateChange(state: AppStateStatus): void {
  if (state === "background" || state === "inactive") {
    flush();
  }
}

// ---- Public API ----

/**
 * Start the periodic flush timer and AppState listener.
 * Call once when MartScreen mounts.
 */
export function startAnalytics(): void {
  if (flushTimer) return;
  currentSessionId = generateSessionId();
  flushTimer = setInterval(flush, FLUSH_INTERVAL_MS);
  appStateSubscription = AppState.addEventListener("change", onAppStateChange);
}

/**
 * Stop the flush timer, flush remaining events, clean up.
 * Call when MartScreen unmounts.
 */
export function stopAnalytics(): void {
  if (flushTimer) {
    clearInterval(flushTimer);
    flushTimer = null;
  }
  appStateSubscription?.remove();
  appStateSubscription = null;
  flush();
  currentSessionId = null;
}

/**
 * Queue a single analytics event. Never throws.
 */
export function trackEvent(
  eventType: MartEventType,
  productId: string,
  gapId?: string,
  metadata?: Record<string, any>,
  displayedDropId?: string | null,
): void {
  buffer.push({
    event_type: eventType,
    product_id: productId,
    drop_id: displayedDropId || activeDropId || undefined,
    gap_id: gapId,
    session_id: currentSessionId ?? undefined,
    metadata,
  });
  if (buffer.length >= MAX_BUFFER_SIZE) {
    flush();
  }
}
